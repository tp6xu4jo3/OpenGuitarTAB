"""Local piano audio transcription and notation."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory

_session = TemporaryDirectory(prefix='PianoNotes-')
SESSION_ROOT = Path(_session.name)
_cache = SESSION_ROOT / 'cache'
for _name, _folder in [('MPLCONFIGDIR', 'matplotlib'), ('NUMBA_CACHE_DIR', 'numba')]:
    _path = _cache / _folder
    _path.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault(_name, str(_path))


def cleanup_session():
    """Remove audio, results and caches belonging to this application run."""
    _session.cleanup()
