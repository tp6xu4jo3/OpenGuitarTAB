from pathlib import Path
import shutil
import subprocess
import numpy as np
from .rhythm import estimate

import appenv

CHECKPOINT = appenv.MODELS / 'piano.pth'
_model = None
_device = None


def preferred_device():
    """有可用的 NVIDIA GPU 就用 CUDA，否則用 CPU。"""
    import torch
    try:
        if torch.cuda.is_available():
            torch.zeros(1, device='cuda').sum().item()
            return 'cuda'
    except Exception:
        pass
    return 'cpu'


def load_model(device):
    global _model, _device
    from piano_transcription_inference import PianoTranscription
    if _model is None or _device != device:
        _model = PianoTranscription(device=device, checkpoint_path=str(CHECKPOINT))
        _device = device
    return _model


def decode(source, target):
    executable = appenv.ffmpeg()
    if not executable:
        raise RuntimeError('找不到 FFmpeg，請安裝並加入 PATH。')
    completed = subprocess.run([executable, '-nostdin', '-hide_banner', '-loglevel', 'error',
                                '-y', '-i', str(source), '-vn', '-ac', '1', '-ar', '16000',
                                '-t', '601', str(target)], capture_output=True, timeout=120)
    if completed.returncode:
        raise RuntimeError('音訊解碼失敗，請確認檔案格式。')
    import soundfile as sf
    audio, sr = sf.read(target, dtype='float32')
    if len(audio) / sr > 600:
        raise RuntimeError('第一版最多接受 10 分鐘音訊。')
    if len(audio) / sr < .25 or np.max(np.abs(audio)) < 1e-6:
        raise RuntimeError('音訊過短或沒有可辨識聲音。')
    return audio, sr


def run(source, folder, progress, report=None):
    global _model
    def update(message, percent):
        progress(message)
        if report:
            report(message, percent)
    update('解碼音訊', 5)
    audio, sr = decode(source, folder / 'audio.wav')
    if not CHECKPOINT.exists() or CHECKPOINT.stat().st_size < 160_000_000:
        raise RuntimeError('尚未安裝鋼琴模型，請執行安裝程式。')
    update('載入鋼琴模型', 12)
    import torch
    torch.set_num_threads(min(4, torch.get_num_threads()))
    device = preferred_device()
    try:
        result = _transcribe(audio, load_model(device), update)
    except (RuntimeError, MemoryError) as error:
        if device != 'cuda':
            raise
        # 顯示卡記憶體不足或 CUDA 錯誤：改用 CPU 重新辨識
        update(f'GPU 無法使用（{type(error).__name__}），改用 CPU', 20)
        torch.cuda.empty_cache()
        device = 'cpu'
        result = _transcribe(audio, load_model(device), update)
    update('整理音符與踏板', 85)
    duration = len(audio) / sr
    notes = []
    for i, n in enumerate(result['est_note_events']):
        onset = max(0.0, float(n['onset_time']))
        offset = min(duration, float(n['offset_time']))
        if offset <= onset:
            continue
        notes.append({'id': str(i), 'pitch': int(n['midi_note']), 'onset': onset,
                      'offset': offset, 'velocity': max(1, min(127, int(n['velocity']))), 'enabled': True})
    if not notes:
        raise RuntimeError('未辨識出音符；請改用清楚的純鋼琴音訊。')
    pedals = [{k: float(v) for k, v in p.items()} for p in result['est_pedal_events']]
    update('推估 BPM 與拍點', 90)
    settings = estimate(audio, sr, notes, update)
    engine = 'ByteDance piano / ' + ('GPU' if device == 'cuda' else 'CPU')
    return {'title': source.stem, 'duration': duration, 'engine': engine,
            'settings': settings, 'notes': notes, 'raw_notes': [dict(n) for n in notes], 'pedals': pedals}


def _transcribe(audio, model, update):
    update('辨識音符與踏板', 20)
    total = max(1, int(np.ceil(len(audio) / model.segment_samples)) * 2 - 1)
    completed = 0
    def segment_finished(module, inputs, output):
        nonlocal completed
        completed += 1
        update(f'辨識音訊區段 {completed} / {total}', 20 + 60 * min(1, completed / total))
    hook = model.model.register_forward_hook(segment_finished)
    try:
        return model.transcribe(audio, None)
    finally:
        hook.remove()
