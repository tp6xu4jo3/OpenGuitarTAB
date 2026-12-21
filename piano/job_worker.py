"""Isolated transcription process so cancellation stops CPU inference immediately."""
import json
import os
import sys
import time
from pathlib import Path
from .transcribe import run
from .export import export_all


def read_state(folder, filename='worker-status.json'):
    """Retry a short Windows sharing lock while opening an atomic status file.

    Replacement retries on the writer do not protect a reader's CreateFile.
    Persistent permission failures still propagate instead of hiding an error.
    """
    path = folder / filename
    for attempt in range(6):
        try:
            return json.loads(path.read_text(encoding='utf-8'))
        except PermissionError as error:
            if error.errno != 13 and getattr(error, 'winerror', None) not in (5, 32, 33):
                raise
            if attempt == 5:
                raise
            time.sleep(.01 * 2 ** attempt)


def write_state(folder, state, filename='worker-status.json'):
    path = folder / filename
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(state, ensure_ascii=False), encoding='utf-8')
    # Windows readers or a scanner can briefly hold the destination open.
    # Keep the complete previous state until the atomic replacement succeeds.
    for attempt in range(6):
        try:
            temporary.replace(path)
            return
        except PermissionError as error:
            if os.name != 'nt' or error.winerror not in (5, 32, 33) or attempt == 5:
                raise
            time.sleep(.025 * 2 ** attempt)


def main(source, folder, title):
    def progress(message, percent):
        write_state(folder, dict(status='running', message=message, progress=percent))
    try:
        document = run(source, folder, lambda message: None, report=progress)
        document['title'] = title
        progress('量化節奏、整理聲部與匯出 MIDI', 95)
        export_all(folder, document)
        write_state(folder, dict(status='done', message='轉譜完成', progress=100))
    except Exception as error:
        write_state(folder, dict(status='error', message=str(error), progress=0))
        raise


if __name__ == '__main__':
    main(Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3])
