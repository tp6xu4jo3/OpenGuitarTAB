# PyInstaller 設定：OpenGuitarTAB 視窗版（64 位元，資料夾形式）
# 建置：python packaging\build.py
# 只放程式需要的檔案（白名單）；使用者曲庫、測試資料、金鑰與 AI 模型都不會進來。
from pathlib import Path
from PyInstaller.utils.hooks import collect_submodules

ROOT = Path(SPECPATH).parent

SKIP_STATIC = set()


def tree(folder, target, suffixes=None, skip=()):
    items = []
    for path in (ROOT / folder).rglob('*'):
        if not path.is_file() or '__pycache__' in path.parts or path.name in skip:
            continue
        if suffixes and path.suffix.lower() not in suffixes:
            continue
        items.append((str(path), str(Path(target) / path.parent.relative_to(ROOT / folder))))
    return items


datas = [
    *tree('static', 'static', skip=SKIP_STATIC),
    *tree('web/src', 'web/src'),
    *tree('web/styles', 'web/styles'),
    *tree('web/assets', 'web/assets'),
    (str(ROOT / 'web/index.html'), 'web'),
    (str(ROOT / 'web/privacy.html'), 'web'),
    # AI 執行環境（第二波下載的 Python）直接執行這些原始碼
    *tree('piano', 'piano', suffixes={'.py', '.json'}),
    (str(ROOT / 'appenv.py'), '.'),
    (str(ROOT / 'requirements-ai.txt'), '.'),
    (str(ROOT / 'OpenGuitarTABicon.ico'), '.'),
    (str(ROOT / 'OpenGuitarTABAI.ico'), '.'),
    # 第三方授權（「關於 → 授權」也會顯示）
    (str(ROOT / 'THIRD_PARTY_LICENSES.md'), '.'),
    (str(ROOT / 'LICENSE'), '.'),
    *tree('licenses', 'licenses', suffixes={'.txt'}),
]

a = Analysis(
    [str(ROOT / 'desktop.py')],
    pathex=[str(ROOT)],
    datas=datas,
    hiddenimports=[*collect_submodules('uvicorn'), *collect_submodules('piano'), 'app', 'webview.platforms.edgechromium'],
    # AI 套件在第二波下載的環境裡執行，主程式不需要
    excludes=['torch', 'torchaudio', 'torchvision', 'librosa', 'numba', 'llvmlite', 'beat_this',
              'piano_transcription_inference', 'torchlibrosa', 'matplotlib', 'tkinter', 'IPython',
              'pytest', 'sklearn', 'pandas'],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='OpenGuitarTAB',
    console=False,
    icon=str(ROOT / 'OpenGuitarTABicon.ico'),
    version=str(ROOT / 'packaging/version_info.txt'),
    target_arch='x86_64',
    upx=False,
)
coll = COLLECT(exe, a.binaries, a.datas, name='OpenGuitarTAB', upx=False)
