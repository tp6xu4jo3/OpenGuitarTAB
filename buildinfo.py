"""伺服器程式的版本指紋：讓啟動器分辨正在執行的伺服器是不是目前這份程式碼。

靜態檔（static/）每次請求都重新讀取，不需重啟；只有 Python 程式改了才要換新的伺服器。
"""
from pathlib import Path
import hashlib

ROOT = Path(__file__).resolve().parent


def fingerprint():
    digest = hashlib.sha1()
    for path in sorted([ROOT / 'app.py', ROOT / 'buildinfo.py', *ROOT.glob('piano/*.py')]):
        stat = path.stat()
        digest.update(f'{path.relative_to(ROOT).as_posix()}:{stat.st_size}:{stat.st_mtime_ns}\n'.encode())
    return digest.hexdigest()[:12]
