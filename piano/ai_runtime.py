"""AI 執行環境（第二波下載）。

主程式只含介面、曲庫與編譜功能；Python、PyTorch、轉譜套件、模型與 FFmpeg
在使用者按「下載AI模組」時才取得，放在 appenv.RUNTIME，不包進 EXE。

流程：
1. plan()：列出每一項要下載什麼、本機已經有什麼、能不能直接套用。
2. install(choices)：依使用者的選擇逐項下載或套用，每一項回報進度（status()）。

- 有 NVIDIA 顯示卡就預設 GPU 版 PyTorch，否則 CPU 版；GPU 版裝不起來時改用 CPU 版。
- 下載可續傳，並以官方公布的 sha256 檢查檔案。
- 「套用本機」：本機已有相容的 Python 3.13、PyTorch、轉譜套件或模型時，直接複製使用，不重新下載。
"""
from importlib.util import find_spec
from pathlib import Path
from threading import Lock, Thread
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request
import zipfile

import appenv

ROOT = appenv.RESOURCES
ENV = appenv.AI_ENV
FROZEN = appenv.FROZEN
MARKER = ENV / '.ready'
DEVICE_FILE = ENV / 'device.json'
LOG = ENV / 'install.log'
SITE = ENV / 'Lib' / 'site-packages'
NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
USER_AGENT = f'{appenv.APP_NAME}/{appenv.VERSION}'

TORCH_VERSION = '2.14.1'
TORCH_MINIMUM = (2, 6)                 # requirements-ai.txt 的下限
PYTHON_MINOR = (3, 13)                 # AI 環境固定 Python 3.13（套件須相同版本才能沿用）
PYTHON_VERSION = '3.13.9'
PYTHON_URL = f'https://www.python.org/ftp/python/{PYTHON_VERSION}/python-{PYTHON_VERSION}-embed-amd64.zip'
GET_PIP_URL = 'https://bootstrap.pypa.io/get-pip.py'
FFMPEG_URL = 'https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip'
TORCH_INDEX = 'https://download.pytorch.org/whl/{build}/torch/'
AI_PACKAGES = ('librosa', 'piano_transcription_inference', 'beat_this', 'soundfile', 'mido', 'scipy', 'audioread')
AI_PACKAGES_SIZE = 160 * 1024 * 1024   # 估計值（librosa、numba、scikit-learn 等）
# (項目代號, 檔名, 網址, 大小, sha256)
MODEL_FILES = [
    ('model-piano', 'piano.pth', 'https://zenodo.org/api/records/4034264/files/CRNN_note_F1=0.9677_pedal_F1=0.9186.pth/content',
     171966578, 'c3fa9730725bf4a762f1c14bc80cd5986eacda01b026f5a4a2525cd607876141'),
    ('model-beat', 'beat-this-final0.ckpt', 'https://cloud.cp.jku.at/public.php/dav/files/7ik4RrBKTS273gp/final0.ckpt',
     81058141, '8c328b45f59d8dd3dff219253ff6a8d6482be57d0133a29140e2febbf8eb8331'),
]
# 依驅動程式支援的 CUDA 版本選 PyTorch 版本（由新到舊）
CUDA_BUILDS = [((13, 2), 'cu132'), ((13, 0), 'cu130'), ((12, 6), 'cu126')]

_lock = Lock()
_stage = 'idle'
_items = {}        # 項目代號 → {'state', 'done', 'total', 'detail'}
_error = ''
_process = None    # 目前執行中的 pip 等子程序（關閉程式時中止）
_plan_cache = None


# ---------- 已安裝環境 ----------

def python_path():
    for candidate in (ENV / 'Scripts' / 'python.exe', ENV / 'python.exe'):
        if candidate.is_file():
            return candidate
    return ENV / 'python.exe'


def interpreter():
    return str(python_path()) if MARKER.is_file() and python_path().is_file() else sys.executable


def _models_ready():
    return all(_file_ok(appenv.MODELS / name, size) for _, name, _, size, _ in MODEL_FILES)


def _file_ok(path, size):
    return path.is_file() and path.stat().st_size == size


def ready():
    if not _models_ready():
        return False
    if MARKER.is_file() and python_path().is_file():
        return True
    # 開發環境若本身已裝好 AI 套件，直接沿用
    return not FROZEN and all(find_spec(name) for name in ('torch', 'piano_transcription_inference', 'librosa'))


def state():
    return _stage


def progress():
    running = next((item for item in _items.values() if item['state'] == 'running'), None)
    if running and running['total']:
        return f"{running['done'] * 100 // running['total']}%"
    return ''


def status():
    return {'stage': _stage, 'items': _items, 'error': _error}


def installing():
    return _stage not in ('idle', 'done', 'failed')


def device():
    """已安裝環境實際使用的運算裝置，例如 {'kind': 'cuda', 'name': 'RTX 4070'}。"""
    try:
        return json.loads(DEVICE_FILE.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {'kind': 'cpu', 'name': 'CPU'}


def worker_command(*args):
    """在 AI 環境中執行 piano.job_worker；免安裝 Python 不讀 PYTHONPATH，所以由指令加入。"""
    bootstrap = f'import sys,runpy; sys.path.insert(0, {str(ROOT)!r}); runpy.run_module("piano.job_worker", run_name="__main__")'
    return [interpreter(), '-c', bootstrap, *args]


def worker_env():
    env = dict(os.environ, OGT_MODELS=str(appenv.MODELS), PYTHONIOENCODING='utf-8')
    executable = appenv.ffmpeg()
    if executable:
        env['OGT_FFMPEG'] = executable
    return env


# ---------- 偵測 ----------

def gpu():
    """回傳 (顯示卡名稱, PyTorch CUDA 版本代號)；沒有 NVIDIA 顯示卡則為 (None, None)。"""
    smi = shutil.which('nvidia-smi') or r'C:\Windows\System32\nvidia-smi.exe'
    try:
        output = subprocess.run([smi], capture_output=True, text=True, timeout=20, creationflags=NO_WINDOW).stdout
        name = subprocess.run([smi, '--query-gpu=name', '--format=csv,noheader'], capture_output=True, text=True,
                              timeout=20, creationflags=NO_WINDOW).stdout.strip().splitlines()
    except (OSError, subprocess.TimeoutExpired):
        return None, None
    # 舊版驅動顯示「CUDA Version: 12.8」，新版顯示「CUDA UMD Version: 13.4」
    match = re.search(r'CUDA[^:\n]*Version:\s*(\d+)\.(\d+)', output)
    if not match:
        return (name[0] if name else None), None
    version = (int(match.group(1)), int(match.group(2)))
    return (name[0] if name else 'NVIDIA GPU'), next((tag for minimum, tag in CUDA_BUILDS if version >= minimum), None)


def cuda_build():
    return gpu()[1]


_gpu_cache = None


def gpu_upgrade():
    """已安裝但用 CPU 版，而這台電腦可以用 GPU 加速時為 True（顯示卡偵測結果只查一次）。"""
    global _gpu_cache
    if not (MARKER.is_file() and device().get('kind') != 'cuda'):
        return False
    if _gpu_cache is None:
        _gpu_cache = gpu()
    return bool(_gpu_cache[1])


PROBE = r'''
import json, sys, importlib.util as u
info = {"python": list(sys.version_info[:3]), "executable": sys.executable, "venv": sys.prefix != sys.base_prefix,
        "site": [p for p in sys.path if p.endswith("site-packages")]}
try:
    from importlib import metadata
    info["torch"] = metadata.version("torch")
    import torch
    info["cuda"] = torch.version.cuda
except Exception:
    pass
info["packages"] = all(u.find_spec(n) for n in %r)
print(json.dumps(info))
''' % (AI_PACKAGES,)


def _python_candidates():
    """本機可能可用的 Python：py 啟動器列出的、PATH 上的，以及程式資料夾附近的 .venv。"""
    found = []
    try:
        listing = subprocess.run(['py', '-0p'], capture_output=True, text=True, timeout=15, creationflags=NO_WINDOW).stdout
        found += re.findall(r'([A-Za-z]:\\[^\r\n]*?python\.exe)', listing)
    except (OSError, subprocess.TimeoutExpired):
        pass
    for name in ('python3.13', 'python'):
        path = shutil.which(name)
        if path and 'WindowsApps' not in path:
            found.append(path)
    folder = appenv.APP_DIR
    for _ in range(4):
        for venv in ('.venv', 'venv', '.ai-runtime'):
            found.append(str(folder / venv / 'Scripts' / 'python.exe'))
        folder = folder.parent
    unique = []
    for path in found:
        resolved = str(Path(path).resolve()) if Path(path).is_file() else None
        if resolved and resolved.lower() not in {u.lower() for u in unique} and \
                not resolved.lower().startswith(str(ENV.resolve()).lower()):
            unique.append(resolved)
    return unique


def _probe(python):
    try:
        result = subprocess.run([python, '-I', '-c', PROBE], capture_output=True, text=True, timeout=90, creationflags=NO_WINDOW)
        return json.loads(result.stdout.strip().splitlines()[-1]) if result.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired, ValueError, IndexError):
        return None


def _model_candidates(name, size):
    folder = appenv.APP_DIR
    for _ in range(4):
        path = folder / 'models' / name
        if _file_ok(path, size) and path.resolve() != (appenv.MODELS / name).resolve():
            return path
        folder = folder.parent
    return None


def _wheel(build):
    """PyTorch 官方索引中對應的 wheel：(網址, sha256, 大小)。"""
    tag = f'cp{PYTHON_MINOR[0]}{PYTHON_MINOR[1]}'
    filename = f'torch-{TORCH_VERSION}%2B{build}-{tag}-{tag}-win_amd64.whl'
    request = urllib.request.Request(TORCH_INDEX.format(build=build), headers={'User-Agent': USER_AGENT})
    with urllib.request.urlopen(request, timeout=30) as response:
        page = response.read().decode('utf-8', 'ignore')
    match = re.search(r'href="([^"]*' + re.escape(filename) + r')#sha256=([0-9a-f]{64})"', page)
    if not match:
        raise RuntimeError(f'PyTorch 官方索引中找不到 {filename}')
    url = match.group(1) if match.group(1).startswith('http') else 'https://download.pytorch.org' + match.group(1)
    return url, match.group(2), _remote_size(url)


def _remote_size(url):
    try:
        request = urllib.request.Request(url, method='HEAD', headers={'User-Agent': USER_AGENT})
        with urllib.request.urlopen(request, timeout=20) as response:
            return int(response.headers.get('Content-Length') or 0)
    except (OSError, ValueError):
        return 0


def _version(text):
    return tuple(int(n) for n in re.findall(r'\d+', text.split('+')[0])[:2])


def plan(refresh=False):
    """每一項的狀態與可選做法，供安裝視窗顯示。"""
    global _plan_cache
    if _plan_cache and not refresh:
        return _plan_cache
    gpu_name, build = gpu()
    env_ready = MARKER.is_file() and python_path().is_file()
    pythons = [] if env_ready else [p for p in map(_probe, _python_candidates()) if p]
    same = [p for p in pythons if tuple(p['python'][:2]) == PYTHON_MINOR]
    items = []

    # Python 與 pip
    base = next((p for p in same if not p['venv']), None) or next(iter(same), None)
    python_item = {'id': 'python', 'label': f'Python {PYTHON_MINOR[0]}.{PYTHON_MINOR[1]} 執行環境（含 pip）',
                   'options': [], 'status': 'installed' if env_ready else 'missing'}
    if not env_ready:
        python_item['options'].append({'value': 'download', 'label': f'下載官方免安裝版 {PYTHON_VERSION}',
                                       'size': _remote_size(PYTHON_URL) or 11 * 1024 * 1024})
        # 系統安裝的 Python 排在專案虛擬環境前面（虛擬環境可能隨專案被刪除）
        for p in sorted(same, key=lambda p: not p['venv']):
            python_item['options'].insert(0, {'value': 'reuse:' + p['executable'], 'size': 0,
                                              'label': f"套用本機 Python {'.'.join(map(str, p['python']))}（{p['executable']}）"})
    items.append(python_item)
    other = sorted({'.'.join(map(str, p['python'][:2])) for p in pythons} - {f'{PYTHON_MINOR[0]}.{PYTHON_MINOR[1]}'})
    if not env_ready and other:
        python_item['note'] = f"本機另有 Python {'、'.join(other)}，版本不同無法沿用其套件"

    # PyTorch
    torch_item = {'id': 'torch', 'label': 'PyTorch 運算引擎', 'options': [], 'notes': [],
                  'status': 'installed' if env_ready else 'missing'}
    if not env_ready:
        for kind, tag in ((('gpu', build),) if build else ()) + (('cpu', 'cpu'),):
            try:
                _, _, size = _wheel(tag)
            except (OSError, RuntimeError):
                size = 0
            label = f'下載 GPU 加速版 {TORCH_VERSION}（{tag}，{gpu_name}）' if kind == 'gpu' else f'下載 CPU 版 {TORCH_VERSION}'
            torch_item['options'].append({'value': f'download:{tag}', 'label': label, 'size': size})
        for p in pythons:
            if 'torch' not in p:
                continue
            where = p['executable']
            kind = f"CUDA {p['cuda']}" if p.get('cuda') else 'CPU 版'
            if tuple(p['python'][:2]) != PYTHON_MINOR:
                torch_item['notes'].append(f"{where}：PyTorch {p['torch']}（{kind}），Python 版本不同，無法套用")
            elif _version(p['torch']) < TORCH_MINIMUM:
                torch_item['notes'].append(f"{where}：PyTorch {p['torch']}（{kind}），版本低於 2.6，無法套用")
            else:
                torch_item['options'].insert(0, {'value': 'reuse:' + where, 'size': 0,
                                              'label': f"套用本機 PyTorch {p['torch']}（{kind}，{where}）"})
        if not build:
            torch_item['notes'].append('未偵測到 NVIDIA 顯示卡，使用 CPU 運算' if not gpu_name
                                       else f'{gpu_name} 的驅動程式太舊，無法使用 GPU 加速，請更新驅動程式')
    elif build and device().get('kind') != 'cuda':
        # 已裝好但用的是 CPU 版：提供升級成 GPU 加速版
        try:
            _, _, size = _wheel(build)
        except (OSError, RuntimeError):
            size = 0
        torch_item['status'] = 'upgradable'
        torch_item['note'] = f'目前使用 CPU 版 PyTorch；{gpu_name} 可改用 GPU 加速'
        torch_item['options'] = [{'value': 'keep', 'label': '維持 CPU 版（不下載）', 'size': 0},
                                 {'value': f'download:{build}', 'label': f'升級成 GPU 加速版 {TORCH_VERSION}（{build}，{gpu_name}）', 'size': size}]
    items.append(torch_item)

    # 轉譜套件
    packages_item = {'id': 'packages', 'label': '轉譜套件（librosa、piano-transcription、beat-this 等）', 'options': [],
                     'status': 'installed' if env_ready else 'missing'}
    if not env_ready:
        packages_item['options'].append({'value': 'download', 'label': '從 PyPI 下載', 'size': AI_PACKAGES_SIZE})
        for p in same:
            if p.get('packages'):
                packages_item['options'].insert(0, {'value': 'reuse:' + p['executable'], 'size': 0,
                                                    'label': f"套用本機已安裝的套件（{p['executable']}）"})
    items.append(packages_item)

    # 模型
    for item_id, name, url, size, _ in MODEL_FILES:
        label = '鋼琴轉譜模型（piano.pth）' if item_id == 'model-piano' else '節拍模型（Beat This final0）'
        model = {'id': item_id, 'label': label, 'options': [], 'status': 'installed' if _file_ok(appenv.MODELS / name, size) else 'missing'}
        if model['status'] == 'missing':
            model['options'].append({'value': 'download', 'label': '下載（完成後檢查 sha256）', 'size': size})
            local = _model_candidates(name, size)
            if local:
                model['options'].insert(0, {'value': 'reuse:' + str(local), 'size': 0, 'label': f'套用本機檔案（{local}，複製前檢查 sha256）'})
        items.append(model)

    # FFmpeg
    executable = appenv.ffmpeg()
    ffmpeg_item = {'id': 'ffmpeg', 'label': 'FFmpeg 音訊解碼', 'options': [],
                   'status': 'installed' if executable else 'missing'}
    if executable:
        ffmpeg_item['note'] = f'使用本機的 {executable}'
    else:
        ffmpeg_item['options'].append({'value': 'download', 'label': '下載 FFmpeg essentials（gyan.dev）',
                                       'size': _remote_size(FFMPEG_URL) or 100 * 1024 * 1024})
    items.append(ffmpeg_item)

    _plan_cache = {'gpu': gpu_name, 'cuda_build': build, 'env_ready': env_ready, 'items': items}
    return _plan_cache


# ---------- 安裝 ----------

def _set(item, **values):
    _items.setdefault(item, {'state': 'pending', 'done': 0, 'total': 0, 'detail': ''}).update(values)


def _log(log, text):
    log.write((text.rstrip('\n') + '\n').encode('utf-8', 'replace'))
    log.flush()


def _sha256(path, item=None):
    digest = hashlib.sha256()
    total = path.stat().st_size
    done = 0
    with path.open('rb') as handle:
        while chunk := handle.read(4 * 1024 * 1024):
            digest.update(chunk)
            done += len(chunk)
            if item:
                _set(item, detail=f'檢查檔案 {done * 100 // max(total, 1)}%')
    return digest.hexdigest()


def _download(url, target, log, item, size=None, sha256=None):
    """可續傳的下載；60 秒沒有收到資料就視為中斷（再按一次會從斷點繼續）。"""
    if target.is_file() and (size is None or target.stat().st_size == size) and (sha256 is None or _sha256(target, item) == sha256):
        return target
    partial = target.with_name(target.name + '.part')
    request = urllib.request.Request(url, headers={'User-Agent': USER_AGENT})
    done = partial.stat().st_size if partial.is_file() else 0
    if done:
        request.add_header('Range', f'bytes={done}-')
    _set(item, detail='連線中', done=done, total=size or 0)
    with urllib.request.urlopen(request, timeout=60) as response:
        if done and response.status != 206:
            done = 0
        total = size or (done + int(response.headers.get('Content-Length') or 0))
        _set(item, total=total, detail='下載中')
        started, start_bytes = time.monotonic(), done
        with partial.open('ab' if done else 'wb') as out:
            while chunk := response.read(1024 * 1024):
                out.write(chunk)
                done += len(chunk)
                elapsed = max(time.monotonic() - started, .1)
                _set(item, done=done, detail=f'{(done - start_bytes) / elapsed / 1048576:.1f} MB/s')
    if size is not None and partial.stat().st_size != size:
        raise RuntimeError(f'{target.name} 下載不完整（{partial.stat().st_size}/{size}），請再按一次繼續下載')
    if sha256 is not None and _sha256(partial, item) != sha256:
        partial.unlink(missing_ok=True)
        raise RuntimeError(f'{target.name} 檢查碼不符，已刪除，請重新下載')
    partial.replace(target)
    _log(log, f'downloaded {target.name} from {url}')
    return target


def _run(log, item, *cmd, parse_pip=False):
    """執行子程序，輸出寫進記錄；pip 以 --progress-bar raw 回報下載進度。"""
    global _process
    _log(log, '> ' + ' '.join(map(str, cmd)))
    _process = subprocess.Popen(cmd, cwd=ENV, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                creationflags=NO_WINDOW, text=True, encoding='utf-8', errors='replace', bufsize=1)
    tail = []
    try:
        for line in _process.stdout:
            progress_line = re.match(r'Progress (\d+) of (\d+)', line)
            if parse_pip and progress_line:
                _set(item, done=int(progress_line.group(1)), total=int(progress_line.group(2)))
                continue
            _log(log, line)
            if line.strip():
                tail = (tail + [line.strip()])[-3:]
            if parse_pip:
                package = re.match(r'(?:Collecting|Downloading|Using cached) ([\w.\-]+)', line)
                if package:
                    _set(item, detail=package.group(1).split('-')[0], done=0, total=0)
                elif line.startswith('Installing collected packages'):
                    _set(item, detail='安裝中', done=0, total=0)
        if _process.wait():
            reason = next((t for t in reversed(tail) if 'error' in t.lower()), tail[-1] if tail else '')
            raise RuntimeError(f'{Path(str(cmd[0])).name} 執行失敗（{_process.returncode}）：{reason[:200]}')
    finally:
        _process = None


def _copy_distributions(source_python, names, log, item):
    """依 RECORD 把另一個環境已安裝的套件（及其相依套件）複製到 AI 環境。"""
    script = r'''
import json, sys
from importlib import metadata
wanted = set(n.lower().replace("_", "-") for n in sys.argv[1:])
seen, files = set(), []
def visit(name):
    key = name.lower().replace("_", "-")
    if key in seen: return
    try: dist = metadata.distribution(name)
    except metadata.PackageNotFoundError: return
    seen.add(key)
    base = str(dist.locate_file(""))
    files.extend([base, str(f)] for f in (dist.files or []) if not str(f).startswith(".."))
    for req in dist.requires or []:
        if "extra ==" in req: continue
        visit(req.split(";")[0].split("[")[0].split("(")[0].replace(" ", "").split(">")[0].split("<")[0].split("=")[0].split("!")[0].split("~")[0])
for n in sys.argv[1:]: visit(n)
print(json.dumps(files))
'''
    result = subprocess.run([source_python, '-I', '-c', script, *names], capture_output=True, text=True,
                            timeout=120, creationflags=NO_WINDOW)
    if result.returncode:
        raise RuntimeError('無法讀取本機套件清單：' + result.stderr.strip()[-200:])
    files = [(Path(base), rel) for base, rel in json.loads(result.stdout)]
    total = sum((base / rel).stat().st_size for base, rel in files if (base / rel).is_file())
    done = 0
    _set(item, total=total, done=0, detail='複製中')
    SITE.mkdir(parents=True, exist_ok=True)
    for base, rel in files:
        source = base / rel
        if not source.is_file() or '__pycache__' in Path(rel).parts:
            continue
        target = SITE / rel
        if not (target.is_file() and target.stat().st_size == source.stat().st_size):
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
        done += source.stat().st_size
        _set(item, done=done)
    _log(log, f'copied {len(files)} files ({total} bytes) of {names} from {source_python}')


def _install_python(choice, log):
    if choice.startswith('reuse:'):
        _set('python', state='running', detail='建立虛擬環境', total=0)
        _run(log, 'python', choice[6:], '-m', 'venv', ENV)
        return
    _set('python', state='running')
    archive = _download(PYTHON_URL, ENV / 'python.zip', log, 'python')
    _set('python', detail='解壓縮')
    with zipfile.ZipFile(archive) as bundle:
        bundle.extractall(ENV)
    archive.unlink()
    # 啟用 site-packages，pip 安裝的套件才能被載入
    for pth in ENV.glob('python3*._pth'):
        lines = [line for line in pth.read_text(encoding='ascii').splitlines() if line.strip() != '#import site']
        pth.write_text('\n'.join(lines + ['Lib\\site-packages', 'import site', '']), encoding='ascii')
    get_pip = _download(GET_PIP_URL, ENV / 'get-pip.py', log, 'python')
    _set('python', detail='安裝 pip', done=0, total=0)
    _run(log, 'python', python_path(), get_pip, '--no-warn-script-location')
    get_pip.unlink()


PIP_FLAGS = ['--no-warn-script-location', '--disable-pip-version-check', '--progress-bar', 'raw', '--timeout', '60', '--retries', '10']


def _install_torch(choice, log):
    _set('torch', state='running')
    if choice.startswith('reuse:'):
        _copy_distributions(choice[6:], ['torch'], log, 'torch')
        return
    build = choice.split(':', 1)[1]
    try:
        url, digest, size = _wheel(build)
        wheel = ENV / url.rsplit('/', 1)[1].replace('%2B', '+')
        _download(url, wheel, log, 'torch', size or None, digest)
        _set('torch', detail='安裝中', done=0, total=0)
        _run(log, 'torch', python_path(), '-m', 'pip', 'install', *PIP_FLAGS, wheel, parse_pip=True)
        wheel.unlink(missing_ok=True)
    except Exception as error:
        if build == 'cpu':
            raise
        _log(log, f'GPU build failed ({error!r}), falling back to CPU')
        _set('torch', detail='GPU 版安裝失敗，改用 CPU 版', done=0, total=0)
        _install_torch('download:cpu', log)


def _install_packages(choice, log):
    _set('packages', state='running')
    if choice.startswith('reuse:'):
        _copy_distributions(choice[6:], ['librosa', 'piano-transcription-inference', 'beat-this', 'soundfile',
                                         'mido', 'scipy', 'audioread', 'numpy'], log, 'packages')
    # 補齊缺少的套件（已有的會略過）
    _set('packages', detail='檢查相依套件', done=0, total=0)
    _run(log, 'packages', python_path(), '-m', 'pip', 'install', *PIP_FLAGS, '-r', ROOT / 'requirements-ai.txt', parse_pip=True)


def _probe_device(log):
    """確認 CUDA 真的能用（驅動太舊或顯示卡不支援時改用 CPU）。"""
    _set('device', state='running', detail='檢查 GPU')
    script = ('import json,torch\n'
              'ok=torch.cuda.is_available()\n'
              'if ok:\n'
              '  try: torch.zeros(1,device="cuda").sum().item()\n'
              '  except Exception: ok=False\n'
              'print(json.dumps({"kind":"cuda","name":torch.cuda.get_device_name(0)} if ok else {"kind":"cpu","name":"CPU"}))')
    result = subprocess.run([python_path(), '-c', script, ], capture_output=True, text=True, timeout=300, cwd=ENV, creationflags=NO_WINDOW)
    _log(log, result.stdout + result.stderr)
    if result.returncode:
        raise RuntimeError('PyTorch 無法載入，詳見 install.log')
    info = json.loads(result.stdout.strip().splitlines()[-1])
    DEVICE_FILE.write_text(json.dumps(info, ensure_ascii=False), encoding='utf-8')
    _set('device', state='done', detail=f"使用 {info['name']}")


def _install_model(item_id, name, url, size, digest, choice, log):
    target = appenv.MODELS / name
    if _file_ok(target, size):
        _set(item_id, state='skipped', detail='已安裝')
        return
    _set(item_id, state='running')
    if choice.startswith('reuse:'):
        source = Path(choice[6:])
        if _sha256(source, item_id) != digest:
            raise RuntimeError(f'本機的 {name} 檢查碼不符，請改用下載')
        _set(item_id, detail='複製中', total=size, done=0)
        shutil.copy2(source, target)
        _set(item_id, done=size)
        return
    _download(url, target, log, item_id, size, digest)


def _install_ffmpeg(log):
    if appenv.ffmpeg():
        _set('ffmpeg', state='skipped', detail='使用本機 FFmpeg')
        return
    _set('ffmpeg', state='running')
    appenv.FFMPEG_DIR.mkdir(parents=True, exist_ok=True)
    archive = _download(FFMPEG_URL, appenv.FFMPEG_DIR / 'ffmpeg.zip', log, 'ffmpeg')
    _set('ffmpeg', detail='解壓縮')
    with zipfile.ZipFile(archive) as bundle:
        member = next(name for name in bundle.namelist() if name.endswith('/bin/ffmpeg.exe'))
        with bundle.open(member) as source, (appenv.FFMPEG_DIR / 'ffmpeg.exe').open('wb') as target:
            shutil.copyfileobj(source, target)
    archive.unlink()


def _setup(choices):
    global _stage, _error, _plan_cache
    current = None
    try:
        ENV.mkdir(parents=True, exist_ok=True)
        appenv.MODELS.mkdir(parents=True, exist_ok=True)
        with LOG.open('ab') as log:
            _log(log, f'=== install {time.strftime("%Y-%m-%d %H:%M:%S")} choices={choices}')
            env_ready = MARKER.is_file() and python_path().is_file()
            steps = []
            if not env_ready:
                MARKER.unlink(missing_ok=True)
                # 清掉上次未完成的環境；保留記錄檔與下載到一半的檔案（續傳）
                for leftover in ENV.iterdir():
                    if leftover.name == LOG.name or leftover.suffix in ('.part', '.whl'):
                        continue
                    shutil.rmtree(leftover, ignore_errors=True) if leftover.is_dir() else leftover.unlink(missing_ok=True)
                steps += [('python', lambda: _install_python(choices.get('python', 'download'), log)),
                          ('torch', lambda: _install_torch(choices.get('torch') or f"download:{cuda_build() or 'cpu'}", log)),
                          ('packages', lambda: _install_packages(choices.get('packages', 'download'), log)),
                          ('device', lambda: _probe_device(log))]
            elif choices.get('torch', 'keep').startswith('download:'):
                # 升級 PyTorch（例如 CPU 版 → GPU 版）
                steps += [('torch', lambda: _install_torch(choices['torch'], log)), ('device', lambda: _probe_device(log))]
            for item_id, name, url, size, digest in MODEL_FILES:
                steps.append((item_id, lambda a=(item_id, name, url, size, digest): _install_model(*a, choices.get(a[0], 'download'), log)))
            steps.append(('ffmpeg', lambda: _install_ffmpeg(log)))
            for item_id, step in steps:
                current = item_id
                _stage = item_id
                step()
                if _items.get(item_id, {}).get('state') == 'running':
                    _set(item_id, state='done', detail='完成')
            MARKER.touch()
        _stage = 'done'
    except Exception as error:
        _error = str(error) or type(error).__name__
        if current:
            _set(current, state='failed', detail=_error[:160])
        try:
            with LOG.open('ab') as log:
                _log(log, f'FAILED at {current}: {error!r}')
        except OSError:
            pass
        _stage = 'failed'
    finally:
        _plan_cache = None


def install(choices=None, *, wait=False):
    global _stage, _error
    with _lock:
        upgrade = (choices or {}).get('torch', '').startswith('download:')
        if (upgrade or not (ready() and appenv.ffmpeg())) and not installing():
            _error = ''
            _items.clear()
            env_ready = MARKER.is_file() and python_path().is_file()
            for item in (['python', 'torch', 'packages', 'device'] if not env_ready else ['torch', 'device'] if upgrade else []) + \
                    [m[0] for m in MODEL_FILES] + ['ffmpeg']:
                _set(item)
            _stage = 'environment'
            worker = Thread(target=_setup, args=(dict(choices or {}),), daemon=True)
            worker.start()
            if wait:
                worker.join()
        return status()


def cancel():
    """關閉程式時中止進行中的安裝（下載的部分檔案保留，下次可續傳）。"""
    process = _process
    if process and process.poll() is None:
        subprocess.run(['taskkill', '/PID', str(process.pid), '/T', '/F'], capture_output=True, creationflags=NO_WINDOW)
