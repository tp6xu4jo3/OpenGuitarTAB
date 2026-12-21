"""打包 OpenGuitarTAB 視窗版。

用法：.venv\\Scripts\\python.exe packaging\\build.py
輸出：dist\\OpenGuitarTAB\\OpenGuitarTAB.exe（整個資料夾一起發佈或壓縮）

- 版本號取自 appenv.VERSION，寫進 EXE 的版本資訊。
- 打包後檢查輸出，若混入使用者曲庫、測試資料、金鑰、AI 模型或 PyTorch 就中止。
- 重新打包時保留 dist 裡的 runtime\\（已下載的 AI 環境）與 settings.json。
"""
from pathlib import Path
import re
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import appenv  # noqa: E402

PACKAGING = ROOT / 'packaging'
STAGE = ROOT / 'build' / 'pyi-dist'
WORK = ROOT / 'build' / 'pyi-work'
OUTPUT = ROOT / 'dist' / appenv.APP_NAME
KEEP = {'runtime', 'settings.json', 'Library'}  # 重新打包時不動已下載的 AI、設定與曲譜

# 任何一個路徑片段符合就代表不該被打包
FORBIDDEN_PARTS = {'Library', '曲譜庫', '音源', 'models', 'test-data', 'tests', '.ai-runtime', 'torch', 'librosa', 'numba'}
FORBIDDEN_FILES = re.compile(r'(^\.env(\..*)?$|\.ogtab$|\.pianoproject$|\.pth$|\.ckpt$|^settings\.json$|^launcher\.log$)', re.I)
FORBIDDEN_TEXT = re.compile(rb'GOCSPX-|ya29\.[0-9A-Za-z_-]{20}|1//0[0-9A-Za-z_-]{20}')


def write_version_info():
    numbers = [int(n) for n in appenv.VERSION.split('.')] + [0]
    text = (PACKAGING / 'version_info.txt').read_text(encoding='utf-8')
    text = re.sub(r'filevers=\([^)]*\)', f'filevers={tuple(numbers[:4])}', text)
    text = re.sub(r'prodvers=\([^)]*\)', f'prodvers={tuple(numbers[:4])}', text)
    text = re.sub(r"'(FileVersion|ProductVersion)', '[^']*'", rf"'\1', '{appenv.VERSION}'", text)
    (PACKAGING / 'version_info.txt').write_text(text, encoding='utf-8')


def audit(folder):
    problems = []
    for path in folder.rglob('*'):
        relative = path.relative_to(folder)
        if FORBIDDEN_PARTS & set(relative.parts[:-1] if path.is_file() else relative.parts):
            problems.append(str(relative))
        elif path.is_file():
            if FORBIDDEN_FILES.search(path.name):
                problems.append(str(relative))
            elif path.suffix.lower() in {'.js', '.json', '.html', '.py', '.txt', '.mjs', '.css'} and \
                    FORBIDDEN_TEXT.search(path.read_bytes()):
                problems.append(f'{relative}（疑似金鑰）')
    if problems:
        raise SystemExit('打包內容含有不該發佈的檔案：\n  ' + '\n  '.join(problems[:40]))


def sync(source):
    OUTPUT.mkdir(parents=True, exist_ok=True)
    for item in OUTPUT.iterdir():
        if item.name not in KEEP:
            shutil.rmtree(item) if item.is_dir() else item.unlink()
    for item in source.iterdir():
        target = OUTPUT / item.name
        shutil.copytree(item, target) if item.is_dir() else shutil.copy2(item, target)


def main():
    write_version_info()
    # 更新授權全文與「關於」頁資料
    subprocess.run([sys.executable, str(PACKAGING / 'licenses.py')], cwd=ROOT, check=True)
    subprocess.run([sys.executable, '-m', 'PyInstaller', '--noconfirm', '--clean',
                    '--distpath', str(STAGE), '--workpath', str(WORK),
                    str(PACKAGING / 'OpenGuitarTAB-AI.spec')], cwd=ROOT, check=True)
    built = STAGE / appenv.APP_NAME
    audit(built)
    sync(built)
    shutil.copy2(PACKAGING / '使用說明.txt', OUTPUT / '使用說明.txt')
    # 授權檔也放在 EXE 旁，方便使用者直接查看
    shutil.copy2(ROOT / 'THIRD_PARTY_LICENSES.md', OUTPUT / 'THIRD_PARTY_LICENSES.md')
    shutil.copy2(ROOT / 'LICENSE', OUTPUT / 'LICENSE.txt')
    shutil.copytree(ROOT / 'licenses', OUTPUT / 'licenses', dirs_exist_ok=True)
    size = sum(p.stat().st_size for p in OUTPUT.rglob('*') if p.is_file() and 'runtime' not in p.relative_to(OUTPUT).parts)
    print(f'完成：{OUTPUT / "OpenGuitarTAB.exe"}  （{size / 1024 / 1024:.0f} MB，不含 runtime）')


if __name__ == '__main__':
    main()
