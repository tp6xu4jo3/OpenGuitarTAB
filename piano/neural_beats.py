"""Local Beat This inference; never download weights during transcription."""
from pathlib import Path
from functools import lru_cache
import numpy as np

import appenv

MODEL = appenv.MODELS / 'beat-this-final0.ckpt'


@lru_cache(maxsize=1)
def tracker():
    from beat_this.inference import Audio2Beats
    from .transcribe import preferred_device
    device = preferred_device()
    try:
        return Audio2Beats(checkpoint_path=str(MODEL), device=device, dbn=False)
    except RuntimeError:
        if device == 'cpu':
            raise
        return Audio2Beats(checkpoint_path=str(MODEL), device='cpu', dbn=False)


def detect(audio, sr, update=None):
    if not MODEL.exists():
        return None
    try:
        engine=tracker();hook=None
        if update:
            hook=engine.model.register_forward_pre_hook(lambda *_:update('辨識拍點',91))
        try:
            beats, _ = engine(np.asarray(audio, dtype=np.float32), sr)
        finally:
            if hook:hook.remove()
        beats=np.asarray(beats,dtype=float)
        if len(beats)<8 or np.any(np.diff(beats)<=0):return None
        return dict(beats=beats.tolist(),method='beat_this_final0')
    except (ImportError, OSError, ValueError, RuntimeError) as error:
        return dict(error=type(error).__name__)
