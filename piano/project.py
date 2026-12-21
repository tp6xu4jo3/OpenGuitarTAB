"""Portable project archives: full editor document, original audio and view settings."""
import json
import shutil
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED
from .song_metadata import ensure as ensure_song_metadata

FORMAT = 'openguitartab-piano-project'
MAX_UPLOAD = 128 * 1024 * 1024
MAX_CONTENT = 160 * 1024 * 1024
MEMBERS = {'manifest.json', 'document.json', 'audio.wav'}


def pack(folder, destination, view):
    folder = Path(folder)
    document = json.loads((folder / 'debug.json').read_text(encoding='utf-8'))
    ensure_song_metadata(document)
    with ZipFile(destination, 'w', ZIP_DEFLATED, compresslevel=3) as archive:
        archive.writestr('manifest.json', json.dumps(
            {'format': FORMAT, 'version': 1, 'view': view}, ensure_ascii=False))
        archive.writestr('document.json', json.dumps(document, ensure_ascii=False))
        archive.write(folder / 'audio.wav', 'audio.wav')
    return document


def unpack(source, folder):
    # Never extract archive paths. Only these three literal file names are copied.
    with ZipFile(source) as archive:
        entries = archive.infolist()
        if len(entries) != 3 or {e.filename for e in entries} != MEMBERS:
            raise ValueError('不是有效的鋼琴專案檔')
        if sum(e.file_size for e in entries) > MAX_CONTENT:
            raise ValueError('專案內容過大')
        if archive.getinfo('manifest.json').file_size > 8192 or archive.getinfo('document.json').file_size > 64 * 1024 * 1024:
            raise ValueError('專案資料過大')
        def invalid_constant(value):
            raise ValueError('專案含無效數值')
        manifest = json.loads(archive.read('manifest.json'), parse_constant=invalid_constant)
        if manifest.get('format') != FORMAT or manifest.get('version') != 1:
            raise ValueError('不支援此專案版本')
        document = json.loads(archive.read('document.json'), parse_constant=invalid_constant)
        with archive.open('audio.wav') as reader, (Path(folder) / 'audio.wav').open('wb') as writer:
            shutil.copyfileobj(reader, writer, length=1024 * 1024)
    return document, manifest.get('view', {})
