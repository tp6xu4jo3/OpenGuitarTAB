import math
import numpy as np
from .beatgrid import build_map, to_beats, to_seconds, sequence_starts, clusters


def estimate(audio, sr, notes, update=None):
    """Quarter-note pulse only; the score starts at zero with a default 4/4 meter."""
    import librosa
    envelope = librosa.onset.onset_strength(y=audio, sr=sr, hop_length=256)
    tempo, frames = librosa.beat.beat_track(onset_envelope=envelope, sr=sr,
                                          hop_length=256, trim=False)
    beats = librosa.frames_to_time(frames, sr=sr, hop_length=256)
    bpm = float(np.asarray(tempo).reshape(-1)[0])
    warnings = []
    from .neural_beats import detect
    neural = detect(audio, sr, update)
    if neural and 'beats' in neural:
        neural_beats = np.asarray(neural['beats'])
        neural_bpm = 60/float(np.median(np.diff(neural_beats)))
        # Neural trackers also have half/double ambiguity. Keep the existing
        # pulse interpretation when the neural evidence is its integer multiple.
        multiplier=min((.5,1,2),key=lambda x:abs(neural_bpm*x-bpm))
        if abs(neural_bpm*multiplier-bpm)/max(1,bpm)>.15:multiplier=1
        ratios=np.diff(neural_beats)*neural_bpm/60
        density=len(neural_beats)/max(1,(neural_beats[-1]-neural_beats[0])*neural_bpm/60)
        usable=float(np.mean((ratios>.65)&(ratios<1.5)))>=.9 and .8<density<1.2
        if usable:
            if multiplier==2:
                beats=np.sort(np.r_[neural_beats,(neural_beats[:-1]+neural_beats[1:])/2])
            elif multiplier==.5:beats=neural_beats[::2]
            else:beats=neural_beats
            bpm = neural_bpm*multiplier
        else:
            warnings.append('神經拍點存在漏拍或倍拍，保留起音拍格。')
    elif neural and 'error' in neural:
        warnings.append('神經節拍辨識無法使用，已改用起音節拍追蹤。')
    if len(beats) < 4 or not math.isfinite(bpm) or bpm <= 0:
        bpm = 120.0
        warnings.append('節拍證據不足，暫用 120 BPM，請手動設定。')
        beats = np.arange(0, len(audio) / sr, .5)
    period = 60 / bpm
    if len(beats) >= 4 and np.std(np.diff(beats)) / period < .08:
        fitted_period, _ = np.polyfit(np.arange(len(beats)), beats, 1)
        if fitted_period > 0:
            period = float(fitted_period)
            bpm = 60 / period
    estimated_bpm = bpm
    bpm = max(30, min(300, int(round(bpm))))
    period = 60 / bpm
    # Use detected pulse positions, then fit a fixed grid to the median phase.
    phase = float(np.median(beats - np.arange(len(beats)) * period)) if len(beats) else 0.0
    # Align the pulse phase to note attacks to reduce onset-envelope latency.
    residuals = []
    for n in notes:
        difference = (n['onset'] - phase + period / 2) % period - period / 2
        if abs(difference) < period * .2:
            residuals.append(difference)
    if residuals:
        phase += float(np.median(residuals))
    variability = float(np.std(np.diff(beats)) / period) if len(beats) > 2 else 0.0
    if variability > .08:
        warnings.append('偵測到拍距變化，局部拍點將經起音證據校正。')
    warnings.append('初始拍號為 4/4，請依原曲手動設定。')
    settings = {'bpm': bpm, 'estimated_bpm': estimated_bpm, 'meter': '4/4', 'anchor': round(phase % period, 4),
            'grid': 16, 'tolerance_ms': 65, 'beat_times': beats.tolist(),
            'tempo_candidates': [round(bpm / 2, 2), round(bpm, 2), round(bpm * 2, 2)],
            'warnings': warnings, 'meter_confidence': 'low', 'variable_tempo': variability > .08}
    settings['rhythm_version'] = 7
    if neural and 'beats' in neural:
        settings['beat_tracker'] = neural['method'] if usable else 'librosa'
    settings['beat_map'] = build_map(settings, notes)
    if settings['beat_map'] is None and neural and 'beats' in neural:
        settings['beat_times'] = librosa.frames_to_time(frames, sr=sr, hop_length=256).tolist()
        settings['beat_map'] = build_map(settings, notes)
        settings['beat_tracker'] = 'librosa'
        warnings.append('神經拍點間隔不連續，拍格採原起音追蹤。')
    if settings['beat_map']:
        settings['variable_tempo'] = settings['beat_map']['fixed_grid_drift_seconds'] > period*.3
        if settings['beat_map']['tracker_fallback']:
            warnings.append('節拍追蹤累積漂移較大，採有界起音校正格線；請檢查未確認段落。')
    return settings


def _exception_grids(attacks, period):
    """Require runs of at least three equally spaced attacks, ignoring chord duplicates."""
    supported = {}
    for name, step in [('32nd', .125), ('triplet16', 1 / 6),
                       ('triplet8', 1 / 3), ('triplet4', 2 / 3)]:
        epsilon = min(step * .2, .035, .020 / period)
        slots = sorted({round(t / step) for t in attacks
                        if abs(t - round(t / step) * step) <= epsilon})
        runs, run = [], []
        for slot in slots:
            if run and slot != run[-1] + 1:
                runs.append(run)
                run = []
            run.append(slot)
        runs.append(run)
        accepted = set()
        for run in runs:
            # Ordinary sixteenths also fit a finer grid; require off-grid attacks.
            off_grid = sum(abs(slot * step - round(slot * step / .25) * .25) > .04 for slot in run)
            if len(run) >= 3 and off_grid >= (1 if name == '32nd' else 2):
                accepted.update(run)
        supported[name] = (step, epsilon, accepted)
    return supported


def prepare(notes, settings, edits=None):
    bpm = float(settings['bpm'])
    numerator, denominator = map(int, settings['meter'].split('/'))
    bar = numerator * 4 / denominator
    period = 60 / bpm
    step = 4 / int(settings['grid'])
    anchor = float(settings['anchor'])
    tolerance = float(settings['tolerance_ms']) / 1000
    enabled = [n for n in notes if n.get('enabled', True)]
    attacks = to_beats([n['onset'] for n in enabled], settings).tolist()
    exceptions = _exception_grids(attacks, period) if int(settings['grid']) == 16 else {}
    protected = {n['id'] for n,start in zip(enabled, attacks)
                 if any(round(start / fine_step) in supported
                        for fine_step, _, supported in exceptions.values())
                 or (n['offset']-n['onset']) < period*.16}
    phrase_starts = sequence_starts(enabled, settings, protected) if settings.get('rhythm_version', 1) >= 2 else {}
    result = []
    for n,start in zip(enabled, attacks):
        end = float(to_beats(n['offset'], settings))
        qstart = phrase_starts.get(n['id'], round(start / step) * step)
        qend = round(end / step) * step
        rhythm, reason, selected_step = 'regular', 'base_grid', step
        base_cost = abs(qstart - start) + abs(qend - end)
        best_cost = base_cost
        for name, (fine_step, epsilon, supported) in exceptions.items():
            fine_start = round(start / fine_step) * fine_step
            fine_end = round(end / fine_step) * fine_step
            pattern = round(start / fine_step) in supported
            # An isolated 32nd needs both edges and a clear 32nd duration.
            short = name == '32nd' and abs(end - start - fine_step) <= fine_step * .15
            if not (pattern or short) or abs(fine_start - start) > epsilon:
                continue
            if fine_end <= fine_start:
                continue
            cost = abs(fine_start - start) + abs(fine_end - end)
            if cost + .03 < best_cost:
                qstart, qend, best_cost = fine_start, fine_end, cost
                rhythm, reason, selected_step = name, 'attack_pattern' if pattern else 'short_duration', fine_step
        simplified_triplet = rhythm.startswith('triplet')
        if simplified_triplet:
            selected_step = .125
            qstart, qend = round(start / .125) * .125, round(end / .125) * .125
            rhythm, reason = '32nd', 'triplet_simplified'
        shift_seconds = float(to_seconds(qstart, settings)) - n['onset']
        review = abs(shift_seconds) > tolerance or abs(float(to_seconds(qend, settings))-n['offset']) > tolerance
        review = review or simplified_triplet
        pulse_uncertain = any(w['start_seconds'] <= n['onset'] <= w['end_seconds']
                              for w in (settings.get('beat_map') or {}).get('uncertain_windows', []))
        review = review or pulse_uncertain
        if qend <= qstart:
            qend = qstart + selected_step
            review = True
        result.append({**n, 'score_start': qstart, 'score_end': qend,
                       'rhythm': rhythm, 'quantization_reason': reason,
                       'review': review, 'shift_ms': round(shift_seconds * 1000, 1)})
        if pulse_uncertain:
            result[-1]['review_reason'] = '局部拍點追蹤不穩，請確認此區間'
    if settings.get('rhythm_version', 1) >= 2:
        by_id = {n['id']: n for n in result}
        for group in clusters(enabled):
            members = [by_id[n['id']] for n in group]
            choices = {n['score_start'] for n in members}
            if len(choices) < 2:
                continue
            raw = to_beats([n['onset'] for n in group], settings)
            onset = min(choices, key=lambda q: float(np.sum(abs(raw-q))))
            for n in members:
                n['score_start'] = onset
                n['score_end'] = max(n['score_end'], onset+.125)
                n['shift_ms'] = round((float(to_seconds(onset, settings))-n['onset'])*1000, 1)
                n['review'] = n['review'] or abs(n['shift_ms']) > tolerance*1000
                n['quantization_reason'] = 'chord_attack_consensus'
    # Preserve the established audio-to-score origin.
    origin = math.floor(min((n['score_start'] for n in result), default=0) / bar) * bar
    # Reanalysis must not change the coordinate system of stored manual edits.
    origin = settings.get('locked_score_origin', origin)
    for n in result:
        # Keep pickup origin stable when applying manual score corrections.
        n['score_start'] -= origin
        n['score_end'] -= origin
        if 'locked_score_origin' in settings and n['score_start'] < 0:
            n['score_start'] = 0
            n['score_end'] = max(.125, n['score_end'])
            n['review'] = True
            n['review_reason'] = '重新分析超出既有譜面起點，請確認弱起'
        correction = (edits or {}).get(n['id'])
        if correction:
            n['deleted'] = correction.get('deleted', False)
            n['score_start'] = correction['start_beat']
            n['score_end'] = correction['end_beat']
            n['review'] = False
            n.pop('review_reason', None)
            n['quantization_reason'] = 'manual_correction'
            n['rhythm'] = 'regular' if all(abs(t * 4 - round(t * 4)) < 1e-6
                                          for t in (n['score_start'], n['score_end'])) else '32nd'
    return sorted((n for n in result if not n.get('deleted')), key=lambda n: (n['score_start'], n['pitch'])), origin
