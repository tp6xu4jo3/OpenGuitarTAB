"""本機樂譜庫：把資料夾裡的 OpenGuitarTAB JSON 當成曲庫讀寫。

階層：Library/<歌手>/<曲名>/<譜名>.json（同資料夾也可放 .ogtab、.mid 等，只讀 .json）。
每份檔案以相對路徑的雜湊當 fileId，前端的 arrangementId／id 都由它衍生，
因此檔案內容的 id 重複也不會互相干擾。刪除時移到 Windows 資源回收筒，可以從那裡還原。
"""
from pathlib import Path
from threading import Lock
import hashlib
import json
import os
import re
import time

LIBRARY_DIRNAME = 'Library'
UNKNOWN_ARTIST = '未知歌手'
DIFFICULTY_SCALE = 10
PROJECT_SUFFIXES = ('.ogtab', '.pianoproject')
META_FIELDS = ('name', 'arrangementName', 'artist', 'album', 'source', 'author', 'playStyle', 'difficulty',
               'tempo', 'capo', 'beatsPerMeasure', 'createdAt', 'updatedAt', 'difficultyScale')
# 這些欄位由樂譜庫依檔案路徑產生，不寫回檔案。
TRANSIENT_FIELDS = ('_driveFileId', '_driveFileName', '_driveModifiedTime', '_opentab', '_previousDriveFileId', 'arrangementId', 'workId',
                    'cover', 'artistImage')


def send_to_recycle_bin(path):
    """把檔案或資料夾移到 Windows 資源回收筒（可還原），不跳出確認視窗。"""
    import ctypes
    from ctypes import wintypes

    class SHFILEOPSTRUCTW(ctypes.Structure):
        _fields_ = [('hwnd', wintypes.HWND), ('wFunc', wintypes.UINT), ('pFrom', wintypes.LPCWSTR),
                    ('pTo', wintypes.LPCWSTR), ('fFlags', ctypes.c_ushort), ('fAnyOperationsAborted', wintypes.BOOL),
                    ('hNameMappings', ctypes.c_void_p), ('lpszProgressTitle', wintypes.LPCWSTR)]
    FO_DELETE, FOF_SILENT, FOF_NOCONFIRMATION, FOF_ALLOWUNDO, FOF_NOERRORUI = 3, 0x4, 0x10, 0x40, 0x400
    # pFrom 需以兩個 \0 結尾：字串尾端的 \0 加上 ctypes 自動補的一個
    operation = SHFILEOPSTRUCTW(None, FO_DELETE, str(Path(path).resolve()) + '\0', None,
                                FOF_SILENT | FOF_NOCONFIRMATION | FOF_ALLOWUNDO | FOF_NOERRORUI, False, None, None)
    result = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(operation))
    if result or operation.fAnyOperationsAborted or Path(path).exists():
        raise OSError(f'無法移到資源回收筒（代碼 {result}）')


class LibraryError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def safe_part(value, fallback):
    """Windows 檔名安全的單一路徑段。"""
    text = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', str(value or '')).strip().rstrip('. ')
    return text[:80] or fallback


def file_id(relative):
    return hashlib.sha1(relative.encode('utf-8')).hexdigest()[:16]


class ScoreLibrary:
    def __init__(self, root):
        self.root = Path(root)
        self.lock = Lock()
        self.cache = {}  # relative path -> (mtime_ns, size, meta)

    def ensure_root(self):
        self.root.mkdir(parents=True, exist_ok=True)

    def files(self):
        self.ensure_root()
        for path in sorted(self.root.rglob('*.json')):
            relative = path.relative_to(self.root).as_posix()
            if any(part.startswith('.') for part in relative.split('/')):
                continue
            yield relative, path

    def visible(self, relative):
        return not any(part.startswith('.') for part in relative.split('/'))

    def projects_in(self, folder):
        """與曲譜同資料夾的 AI 編譜專案（.ogtab）。"""
        found = []
        for path in sorted(folder.iterdir()) if folder.is_dir() else []:
            if path.is_file() and path.suffix.lower() in PROJECT_SUFFIXES:
                relative = path.relative_to(self.root).as_posix()
                found.append({'id': file_id(relative), 'name': path.stem, 'file': relative})
        return found

    def project_path(self, pid):
        self.ensure_root()
        for path in self.root.rglob('*'):
            if path.is_file() and path.suffix.lower() in PROJECT_SUFFIXES:
                relative = path.relative_to(self.root).as_posix()
                if self.visible(relative) and file_id(relative) == pid:
                    return path
        raise LibraryError(404, '找不到專案')

    def path_for(self, fid):
        for relative, path in self.files():
            if file_id(relative) == fid:
                return relative, path
        raise LibraryError(404, '找不到曲譜')

    def decorate(self, song, relative, path):
        fid = file_id(relative)
        song['id'] = f'song-{fid}'
        song['arrangementId'] = f'arr-{fid}'
        song['_driveFileId'] = fid
        song['_driveFileName'] = relative
        song['_driveModifiedTime'] = time.strftime('%Y-%m-%dT%H:%M:%S', time.localtime(path.stat().st_mtime))
        song['_opentab'] = {'owner': 'local', 'uploadedBy': 'local', 'updatedBy': 'local', 'public': True}
        song['name'] = str(song.get('name') or song.get('title') or path.parent.name or path.stem).strip()
        if not song.get('arrangementName'):
            song['arrangementName'] = path.stem.strip()
        for key in ('cover', 'artistImage'):  # 離線：不載入網路圖片
            song.pop(key, None)
        # 難度改為 1–10 級：舊檔（1–5 級，沒有 difficultyScale）讀入時乘以 2
        if song.get('difficultyScale') != DIFFICULTY_SCALE:
            try:
                if song.get('difficulty') not in (None, ''):
                    song['difficulty'] = max(1, min(DIFFICULTY_SCALE, round(float(song['difficulty']) * 2)))
            except (TypeError, ValueError):
                song.pop('difficulty', None)
            song['difficultyScale'] = DIFFICULTY_SCALE
        return song

    def read(self, relative, path):
        try:
            song = json.loads(path.read_text(encoding='utf-8-sig'))
        except (OSError, ValueError) as error:
            raise LibraryError(422, f'{relative} 不是有效的 JSON：{error}')
        if not isinstance(song, dict):
            raise LibraryError(422, f'{relative} 不是曲譜 JSON')
        return self.decorate(song, relative, path)

    def list(self):
        songs = []
        with self.lock:
            seen = set()
            for relative, path in self.files():
                seen.add(relative)
                stat = path.stat()
                cached = self.cache.get(relative)
                if cached and cached[0] == stat.st_mtime_ns and cached[1] == stat.st_size:
                    songs.append(dict(cached[2]))
                    continue
                try:
                    song = self.read(relative, path)
                except LibraryError:
                    continue
                if not (song.get('document') or song.get('rows') or song.get('notes')):
                    continue
                meta = {key: song[key] for key in META_FIELDS if key in song}
                meta.update({key: song[key] for key in ('id', 'arrangementId', '_driveFileId', '_driveFileName',
                                                        '_driveModifiedTime', '_opentab')})
                self.cache[relative] = (stat.st_mtime_ns, stat.st_size, meta)
                songs.append(dict(meta))
            for stale in set(self.cache) - seen:
                del self.cache[stale]
        # 專案不進快取：在檔案總管新增 .ogtab 後重新整理就看得到。
        folders = {}
        for song in songs:
            folder = (self.root / song['_driveFileName']).parent
            if folder not in folders:
                folders[folder] = self.projects_in(folder)
            song['_projects'] = folders[folder]
        songs.sort(key=lambda s: s.get('_driveModifiedTime', ''), reverse=True)
        return songs

    def load(self, fid):
        relative, path = self.path_for(fid)
        return self.read(relative, path)

    def write(self, path, song, original_id=None):
        clean = {key: value for key, value in song.items() if key not in TRANSIENT_FIELDS}
        # id 由樂譜庫依路徑產生；寫回時保留檔案原本的 id。
        clean.pop('id', None)
        if clean.get('difficulty') not in (None, ''):
            clean['difficultyScale'] = DIFFICULTY_SCALE
        if original_id:
            clean = {'id': original_id, **clean}
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(path.name + '.tmp')
        temporary.write_text(json.dumps(clean, ensure_ascii=False, indent=2), encoding='utf-8')
        os.replace(temporary, path)

    def target_path(self, song):
        artist = safe_part(song.get('artist'), UNKNOWN_ARTIST)
        name = safe_part(song.get('name') or song.get('title'), '未命名曲目')
        arrangement = safe_part(song.get('arrangementName') or song.get('name'), '未命名曲譜')
        return self.root / artist / name / f'{arrangement}.json'

    def unique_path(self, path, current=None):
        """同名檔案已存在（且不是目前這份）時改用「譜名 (2).json」。"""
        base, counter = path, 2
        while path.exists() and (current is None or path.resolve() != current.resolve()):
            path = base.with_name(f'{base.stem} ({counter}).json')
            counter += 1
        return path

    def relocate(self, path, song):
        """歌手／曲名／譜名改變時，把檔案搬到新的「歌手\\曲名\\譜名.json」。"""
        target = self.target_path(song)
        if target.parent == path.parent and target.stem == path.stem.split(' (')[0]:
            return path  # 名稱沒變（含原本的「(2)」編號）
        target = self.unique_path(target, path)
        if target.resolve() == path.resolve():
            return path
        old_folder = path.parent
        target.parent.mkdir(parents=True, exist_ok=True)
        os.replace(path, target)
        # 舊資料夾已沒有其他曲譜：同資料夾的 AI 專案一起搬過去
        if old_folder.is_dir() and not any(old_folder.glob('*.json')):
            for item in list(old_folder.iterdir()):
                if item.is_file() and item.suffix.lower() in PROJECT_SUFFIXES:
                    destination = target.parent / item.name
                    if not destination.exists():
                        os.replace(item, destination)
        # 清掉變空的資料夾（不超出樂譜庫根目錄）
        folder = old_folder
        while folder != self.root and folder.is_dir() and not any(folder.iterdir()):
            folder.rmdir()
            folder = folder.parent
        return target

    def save(self, fid, song):
        if not isinstance(song, dict):
            raise LibraryError(422, '曲譜必須是物件')
        with self.lock:
            relative, path = self.path_for(fid)
            try:
                original_id = json.loads(path.read_text(encoding='utf-8-sig')).get('id')
            except (OSError, ValueError, AttributeError):
                original_id = None
            self.write(path, song, original_id)
            path = self.relocate(path, song)
            relative = path.relative_to(self.root).as_posix()
        saved = self.read(relative, path)
        if saved['_driveFileId'] != fid:
            saved['_previousDriveFileId'] = fid  # 檔案搬了位置：讓編輯器換掉原本的紀錄
        return saved

    def create(self, song, overwrite=False):
        """新增曲譜；overwrite 時同歌手／曲名／譜名的檔案直接覆蓋（轉譜頁重複存入時使用）。"""
        if not isinstance(song, dict):
            raise LibraryError(422, '曲譜必須是物件')
        if not (song.get('document') or song.get('rows') or song.get('notes')):
            raise LibraryError(422, '不是 OpenGuitarTAB 曲譜 JSON')
        with self.lock:
            self.ensure_root()
            path = self.target_path(song)
            if not overwrite:
                path = self.unique_path(path)
            if song.get('difficultyScale') != DIFFICULTY_SCALE and song.get('difficulty') not in (None, ''):
                # 匯入舊格式（1–5 級）的曲譜：換算成 1–10 級
                try:
                    song = {**song, 'difficulty': max(1, min(DIFFICULTY_SCALE, round(float(song['difficulty']) * 2)))}
                except (TypeError, ValueError):
                    song = {key: value for key, value in song.items() if key != 'difficulty'}
            incoming_id = str(song.get('id') or '')
            self.write(path, song, None if re.fullmatch(r'song-[0-9a-f]{16}', incoming_id) else incoming_id)
            relative = path.relative_to(self.root).as_posix()
        return self.read(relative, path)

    def delete(self, fid):
        with self.lock:
            relative, path = self.path_for(fid)
            try:
                send_to_recycle_bin(path)
            except OSError as error:
                raise LibraryError(500, str(error))
            self.cache.pop(relative, None)
            # 清掉變空的資料夾（不超出樂譜庫根目錄）
            folder = path.parent
            while folder != self.root and folder.is_dir() and not any(folder.iterdir()):
                folder.rmdir()
                folder = folder.parent
        return {'ok': True}
