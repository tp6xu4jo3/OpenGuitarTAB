"""程式與資料的位置。

開發時（python desktop.py）一切都在專案資料夾；
打包成 EXE 後，程式檔在 _internal（唯讀），使用者資料與第二波下載的
AI 環境、模型、FFmpeg 放在程式外，更新或重裝程式不會動到它們。
"""
from pathlib import Path
import json
import os
import shutil
import sys

APP_NAME = 'OpenGuitarTAB'
VERSION = '1.0.0'
WEBSITE_URL = os.getenv('OGT_WEBSITE_URL', 'https://openguitartab.vercel.app').rstrip('/')
FROZEN = bool(getattr(sys, 'frozen', False))

# 程式自帶的檔案（static、web、piano 原始碼）
RESOURCES = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parent))
# EXE 所在資料夾；開發時是專案資料夾
APP_DIR = Path(sys.executable).resolve().parent if FROZEN else RESOURCES


def _writable(folder):
    try:
        folder.mkdir(parents=True, exist_ok=True)
        probe = folder / '.write-test'
        probe.write_bytes(b'')
        probe.unlink()
        return True
    except OSError:
        return False


def _runtime_dir():
    if not FROZEN:
        return APP_DIR
    portable = APP_DIR / 'runtime'
    if _writable(portable):
        return portable
    return Path(os.environ.get('LOCALAPPDATA', Path.home())) / APP_NAME


# 第二波下載（AI 執行環境、模型、FFmpeg）與 WebView 設定
RUNTIME = _runtime_dir()
MODELS = Path(os.environ['OGT_MODELS']) if os.getenv('OGT_MODELS') else RUNTIME / 'models'
AI_ENV = RUNTIME / ('ai-python' if FROZEN else '.ai-runtime')
FFMPEG_DIR = RUNTIME / 'ffmpeg'
SETTINGS_FILE = APP_DIR / 'settings.json'


def settings():
    try:
        return json.loads(SETTINGS_FILE.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}


def _documents():
    # 使用者的「文件」資料夾（可能被移到其他磁碟）
    try:
        import ctypes
        from ctypes import wintypes
        buffer = ctypes.create_unicode_buffer(wintypes.MAX_PATH)
        if ctypes.windll.shell32.SHGetFolderPathW(None, 5, None, 0, buffer) == 0 and buffer.value:
            return Path(buffer.value)
    except (AttributeError, OSError):
        pass
    return Path.home() / 'Documents'


def library_dir():
    configured = settings().get('library')
    if configured:
        return Path(os.path.expandvars(configured)).expanduser()
    # 預設放在程式資料夾裡（例如 C:\\OpenGuitarTAB\\Library）；不能寫入時改用「文件\\OpenGuitarTAB\\Library」
    portable = APP_DIR / 'Library'
    if not FROZEN or _writable(portable):
        return portable
    return _documents() / APP_NAME / 'Library'


def ffmpeg():
    if os.getenv('OGT_FFMPEG'):
        return os.environ['OGT_FFMPEG']
    bundled = FFMPEG_DIR / 'ffmpeg.exe'
    return str(bundled) if bundled.is_file() else shutil.which('ffmpeg')
