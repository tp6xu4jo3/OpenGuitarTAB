"""整理授權檔，並產生「關於 → 授權」頁使用的 static/licenses-data.js。

用法：.venv\\Scripts\\python.exe packaging\\licenses.py
1. 從目前的虛擬環境把 EXE 內含 Python 套件的授權全文合併成 licenses/Python-packages.txt。
2. 複製 Python 執行環境的授權（含其內附的 OpenSSL、libffi、bzip2 等）到 licenses/Python.txt。
3. 讀 THIRD_PARTY_LICENSES.md 的表格與 licenses/ 下所有 .txt，寫成 static/licenses-data.js，
   讓程式不必在執行時讀檔就能顯示授權全文。
packaging/build.py 打包前會自動執行這個檔案。
"""
from importlib import metadata
from pathlib import Path
import json
import re
import sys

ROOT = Path(__file__).resolve().parent.parent
LICENSES = ROOT / 'licenses'
PACKAGES = LICENSES / 'Python-packages.txt'
DOC = ROOT / 'THIRD_PARTY_LICENSES.md'
OUT = ROOT / 'static' / 'licenses-data.js'

# EXE 內含的 Python 套件（以 PyInstaller 分析結果為準；新增相依套件時更新此清單與文件表格）
BUNDLED = ['annotated-doc', 'annotated-types', 'anyio', 'bottle', 'cffi', 'charset-normalizer', 'click', 'clr_loader',
           'fastapi', 'h11', 'idna', 'Jinja2', 'MarkupSafe', 'mido', 'more-itertools', 'numpy', 'opentelemetry-api',
           'packaging', 'proxy_tools', 'pycparser', 'pydantic', 'pydantic_core', 'python-multipart', 'pythonnet',
           'pywebview', 'scipy', 'setuptools', 'soundfile', 'starlette', 'threadpoolctl', 'typing-inspection',
           'typing_extensions', 'uvicorn']
# 套件沒有附授權檔時的補充說明
MISSING_TEXT = {
    'proxy_tools': 'proxy_tools 0.1.0 — MIT License\nCopyright (c) Jonathan Tushman\n'
                   '套件發佈檔未附授權全文，MIT 授權全文見 MIT.txt。\nhttps://github.com/jtushman/proxy_tools\n',
}
LICENSE_FILE = re.compile(r'(LICEN[CS]E|COPYING|NOTICE|AUTHORS)', re.I)


def collect_packages():
    sections = []
    for name in sorted(BUNDLED, key=str.lower):
        dist = metadata.distribution(name)
        files = [f for f in dist.files or [] if LICENSE_FILE.search(f.name) and f.suffix not in ('.py', '.pyc')
                 and '_vendor' not in f.parts and 'tests' not in f.parts]
        parts = []
        for f in files:
            path = Path(dist.locate_file(f))
            if path.is_file():
                parts.append(f'===== {f.as_posix()} =====\n{path.read_text(encoding="utf-8", errors="replace").strip()}\n')
        text = '\n'.join(parts) or MISSING_TEXT.get(name)
        if not text:
            raise SystemExit(f'{name} 沒有授權檔，請在 MISSING_TEXT 補充')
        sections.append(f'{"#" * 72}\n# {dist.metadata["Name"]} {dist.version}\n{"#" * 72}\n\n{text}')
    names = '、'.join(f'{metadata.distribution(n).metadata["Name"]} {metadata.version(n)}' for n in sorted(BUNDLED, key=str.lower))
    PACKAGES.write_text(f'OpenGuitarTAB 內含的 Python 套件授權全文（{len(BUNDLED)} 個）\n{names}\n\n' + '\n\n'.join(sections), encoding='utf-8')


def collect_python():
    source = Path(sys.base_prefix) / 'LICENSE.txt'
    if source.is_file():
        (LICENSES / 'Python.txt').write_text(source.read_text(encoding='utf-8', errors='replace'), encoding='utf-8')


def build_data():
    doc = DOC.read_text(encoding='utf-8')
    link = re.compile(r'\[([^\]]+)\]\(([^)]+)\)')

    def plain(cell):
        return link.sub(r'\1', cell).replace('`', '').strip()

    sections, current = [], None
    for line in doc.splitlines():
        heading = re.match(r'###\s+(.+)', line)
        if heading:
            current = {'title': heading.group(1).strip(), 'items': []}
            sections.append(current)
            continue
        if line.startswith('## '):
            current = None
        if not current or not line.startswith('|') or set(line) <= set('|- '):
            continue
        cells = [c.strip() for c in line.strip().strip('|').split('|')]
        if cells[0] == '元件' or len(cells) != 5:
            continue
        name, version, way, licence, texts = cells
        files = [p.split('/', 1)[1] for _, p in link.findall(texts) if p.startswith('licenses/')]
        links = [{'label': label, 'url': p} for label, p in link.findall(texts + ' ' + name) if p.startswith('https://')]
        current['items'].append({'name': plain(name), 'version': plain(version), 'way': plain(way),
                                 'licence': plain(licence), 'files': files, 'links': links})
    texts = {}
    for path in sorted(LICENSES.rglob('*.txt')):
        texts[path.relative_to(LICENSES).as_posix()] = path.read_text(encoding='utf-8', errors='replace')
    own = ROOT / 'LICENSE'
    if own.is_file():
        texts['LICENSE'] = own.read_text(encoding='utf-8')
    missing = {f for s in sections for item in s['items'] for f in item['files']} - set(texts)
    if missing:
        raise SystemExit('licenses/ 缺少：' + '、'.join(sorted(missing)))
    intro = doc.split('\n## ', 1)[0].split('\n', 1)[1].strip()
    notes = '## ' + doc.split('\n## ', 1)[1].split('\n## ', 1)[1] if doc.count('\n## ') > 1 else ''
    data = {'intro': plain(intro), 'sections': [s for s in sections if s['items']], 'notes': notes, 'texts': texts}
    OUT.write_text("'use strict';\n// 由 packaging/licenses.py 依 THIRD_PARTY_LICENSES.md 與 licenses/ 產生，請勿手動修改。\n"
                   'window.OGT_LICENSES = ' + json.dumps(data, ensure_ascii=False, indent=1) + ';\n', encoding='utf-8')
    return data


if __name__ == '__main__':
    collect_packages()
    collect_python()
    data = build_data()
    print(f'{sum(len(s["items"]) for s in data["sections"])} 個元件、{len(data["texts"])} 份授權全文 → {OUT.relative_to(ROOT)}')
