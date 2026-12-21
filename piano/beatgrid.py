"""Continuous audio-time to musical-beat mapping, independent of display BPM."""
import numpy as np
from scipy.signal import savgol_filter


def clusters(notes, width=.03):
    groups = []
    for n in sorted(notes, key=lambda n: n['onset']):
        if not groups or n['onset'] - groups[-1][0]['onset'] > width:
            groups.append([])
        groups[-1].append(n)
    return groups


def interpolate(values, xs, ys):
    values = np.asarray(values, dtype=float)
    result = np.interp(values, xs, ys)
    result = np.where(values < xs[0], ys[0] + (values-xs[0])*(ys[1]-ys[0])/(xs[1]-xs[0]), result)
    return np.where(values > xs[-1], ys[-1] + (values-xs[-1])*(ys[-1]-ys[-2])/(xs[-1]-xs[-2]), result)


def to_beats(times, settings):
    mapping = settings.get('beat_map')
    if mapping:
        return interpolate(times, mapping['times'], mapping['positions'])
    return (np.asarray(times)-settings['anchor']) / (60/settings['bpm'])


def to_seconds(beats, settings):
    mapping = settings.get('beat_map')
    if mapping:
        return interpolate(beats, mapping['positions'], mapping['times'])
    return np.asarray(beats)*60/settings['bpm'] + settings['anchor']


def repair_pulses(times):
    """Repair isolated count errors against nearby pulses; retain real rubato."""
    repaired = list(map(float, times))
    repairs = []
    index = 0
    while index < len(repaired)-1:
        intervals = np.diff(repaired)
        neighbors = np.concatenate((intervals[max(0,index-6):index],
                                    intervals[index+2:index+8]))
        if len(neighbors) < 4:
            index += 1
            continue
        local = float(np.median(neighbors))
        stable = np.mean(abs(neighbors/local-1) < .15) >= .8
        span = repaired[index+1]-repaired[index]
        # A single extra detection splits a otherwise regular pulse in two.
        if (stable and index+2 < len(repaired)
                and min(span,repaired[index+2]-repaired[index+1]) < .55*local
                and abs((repaired[index+2]-repaired[index])/local-1) < .12):
            removed = repaired.pop(index+1)
            repairs.append(dict(kind='extra_pulse', seconds=removed))
            continue
        multiple = int(round(span/local))
        # Do not turn a sustained slowing ending into fabricated missing beats.
        if (stable and 2 <= multiple <= 3 and index < len(repaired)-8
                and abs(span/local-multiple) < .12):
            added = [repaired[index]+span*k/multiple for k in range(1,multiple)]
            repaired[index+1:index+1] = added
            repairs.append(dict(kind='missing_pulse', seconds=added))
            index += multiple
        else:
            index += 1
    return np.asarray(repaired), repairs


def anchor_map(mapping, notes, edits, origin):
    """Use several confirmed attacks as local timing references, not file zero."""
    if not mapping or not edits:
        return mapping
    anchors=[]
    for group in clusters(notes):
        selected=[n for n in group if n['id'] in edits
                  and edits[n['id']].get('confirmed') and not edits[n['id']].get('deleted')]
        if not selected:continue
        beats=[edits[n['id']]['start_beat']+origin for n in selected]
        if max(beats)-min(beats)>.125+1e-8:continue
        time=float(np.median([n['onset'] for n in selected]))
        beat=float(np.median(beats))
        if anchors and beat<=anchors[-1][1]+1e-8:continue
        anchors.append((time,beat))
    if len(anchors)<8 or anchors[-1][1]-anchors[0][1]<4:
        return mapping
    xs=np.asarray([a[0] for a in anchors]);ys=np.asarray([a[1] for a in anchors])
    old=np.asarray(mapping['times']);positions=np.asarray(mapping['positions'])
    union=np.unique(np.concatenate((old,xs)))
    original=interpolate(union,old,positions)
    correction=ys-interpolate(xs,old,positions)
    fitted=original+np.interp(union,xs,correction)
    if np.any(np.diff(fitted)<=0):return mapping
    return {**mapping,'times':union.tolist(),'positions':fitted.tolist(),
            'manual_anchors':len(anchors),'method':mapping['method']+'_confirmed_anchors'}


def build_map(settings, notes):
    times = np.asarray(settings.get('beat_times', []), dtype=float)
    if len(times) < 4 or not np.all(np.isfinite(times)) or np.any(np.diff(times) <= 0):
        return None
    period = float(np.median(np.diff(times)))
    source_times = times.copy()
    drift = times-(times[0]+np.arange(len(times))*60/settings['bpm'])
    times, pulse_repairs = repair_pulses(times)
    # Drift against integer display BPM alone is not a pulse-count error.
    local_ratios=np.diff(times)/period
    stable_pulses=bool(np.all((local_ratios>=.75)&(local_ratios<=1.3)))
    # Preserve reliable local timing even if another passage is unstable.
    # Rounded display BPM must never replace the entire measured pulse track.
    fallback = False
    intervals = np.diff(times)
    uncertain = [dict(start_seconds=float(times[i]), end_seconds=float(times[i+1]))
                 for i, value in enumerate(intervals)
                 if value < .55*period or value > 1.6*period]
    window = min(9, len(times) if len(times) % 2 else len(times)-1)
    smooth = savgol_filter(times, window, min(2, window-1))
    if np.any(np.diff(smooth) <= 0):
        smooth = times.copy()
    groups = clusters([n for n in notes if n.get('enabled', True)])
    attack_times = np.array([np.median([n['onset'] for n in g]) for g in groups])
    attacks = interpolate(attack_times, smooth, np.arange(len(smooth)))
    # One chord is one observation. Soft short notes have less phase influence.
    weights = np.array([max(n['velocity'] for n in g)/127 *
                        (1.25 if min(n['pitch'] for n in g) < 55 else 1) for g in groups])
    centers = np.arange(0, len(times)+8, 8)
    offsets = np.arange(-.225, .226, .025)
    costs = np.zeros((len(centers), len(offsets)))
    for i, center in enumerate(centers):
        mask = abs(attacks-center) <= 8
        if mask.sum() < 4:
            continue
        phase = attacks[mask, None] + offsets[None, :]
        eighth = abs(phase-np.round(phase*2)/2)
        sixteenth = abs(phase-np.round(phase*4)/4)
        # Mixture permits genuine sixteenths rather than forcing all notes to eighths.
        evidence = np.minimum(eighth**2, sixteenth**2+.014)
        costs[i] = np.average(evidence, axis=0, weights=weights[mask])
    costs += .015*offsets**2
    dp = costs[0].copy(); paths = []
    transition = .8*(offsets[:, None]-offsets[None, :])**2
    for row in costs[1:]:
        candidates = dp[:, None]+transition
        back = candidates.argmin(axis=0)
        paths.append(back); dp = candidates[back, np.arange(len(offsets))]+row
    state = int(dp.argmin()); chosen = [state]
    for back in reversed(paths):
        state = int(back[state]); chosen.append(state)
    phase_offsets = offsets[list(reversed(chosen))]
    positions = np.arange(len(times), dtype=float)+np.interp(np.arange(len(times)), centers, phase_offsets)
    first_index = round((smooth[0]-settings['anchor'])/(60/settings['bpm']))
    positions += first_index
    local_sources = ['audio'] * len(centers)
    if not stable_pulses and float(np.ptp(drift)) > .75*period:
        # Compare against a clock locally. A small residual improvement is not
        # evidence for accepting a tracker count/phase slip of a whole beat.
        clock_period = 60/settings['bpm']
        clock_attacks = (attack_times-source_times[0])/clock_period
        clock_costs = np.zeros_like(costs)
        for i,center in enumerate(centers):
            mask = abs(attacks-center) <= 8
            if mask.sum() < 4:
                continue
            phase = clock_attacks[mask,None]+offsets[None,:]
            eighth = abs(phase-np.round(phase*2)/2)
            sixteenth = abs(phase-np.round(phase*4)/4)
            clock_costs[i] = np.average(np.minimum(eighth**2,sixteenth**2+.014),
                                       axis=0,weights=weights[mask])
        raw_best=costs.min(axis=1)
        clock_best=clock_costs.min(axis=1)
        supported=(clock_best-raw_best>.002)&(raw_best<clock_best*.7)
        # Switching a whole-beat count back and forth creates artificial tempo.
        # Keep a consistent count hypothesis unless attack evidence is decisive.
        audio_supported=(float(np.mean(clock_best-raw_best))>.002
                         and float(np.mean(raw_best))<float(np.mean(clock_best))*.7)
        # Phase offsets remain bounded within each count hypothesis.
        if audio_supported:
            candidate=positions
            supported[:]=True
        else:
            clock_settings={**settings,'beat_times':(
                source_times[0]+np.arange(len(times))*clock_period).tolist()}
            clock_map=build_map(clock_settings,notes)
            candidate=interpolate(smooth,clock_map['times'],clock_map['positions'])
            supported[:]=False
        if np.all(np.diff(candidate)>0):
            positions=candidate
            local_sources=['audio' if s else 'clock' for s in supported]
            fallback=not bool(np.any(supported))
        else:
            # A phase transition must not reverse musical time.
            uncertain.append(dict(start_seconds=float(times[0]),end_seconds=float(times[-1])))
    return dict(version=2, times=smooth.tolist(), positions=positions.tolist(),
                phase_offsets=phase_offsets.tolist(), phase_centers=centers.tolist(),
                fixed_grid_drift_seconds=float(np.ptp(drift)),
                tracker_times=source_times.tolist(), tracker_fallback=fallback,
                stable_pulses=stable_pulses,
                pulse_repairs=pulse_repairs, uncertain_windows=uncertain,
                local_sources=local_sources,
                method='local_pulse_repair_chord_balanced_phase')


def sequence_starts(notes, settings, protected=None):
    """Viterbi over chord attacks; timing fidelity and phrase rhythm jointly scored."""
    groups = clusters(notes); protected = protected or set()
    if not groups:
        return {}
    starts = to_beats([np.median([n['onset'] for n in g]) for g in groups], settings)
    choices = []; costs = []
    for start, group in zip(starts, groups):
        fine = round(float(start)*4)/4
        eighth = round(float(start)*2)/2
        options = sorted({fine, eighth} if abs(eighth-start) <= .20 else {fine})
        if any(n['id'] in protected for n in group):
            options = [float(start)]
        choices.append(options)
        # Clearly articulated offbeat sixteenths get no complexity penalty.
        genuine = abs(start-fine) < .035 and abs(start-eighth) > .18
        costs.append([(q-start)**2/.012 + (0 if genuine or abs(q*2-round(q*2)) < 1e-6 else .55)
                      for q in options])
    dp = np.asarray(costs[0]); paths=[]
    for i in range(1, len(groups)):
        interval = starts[i]-starts[i-1]
        matrix = np.full((len(choices[i-1]), len(choices[i])), np.inf)
        for a, prev in enumerate(choices[i-1]):
            for b, curr in enumerate(choices[i]):
                delta = curr-prev
                if delta <= 0:
                    continue
                transition = .35*(delta-interval)**2/.012
                # Reset continuity across phrase rests.
                matrix[a,b] = dp[a] + (transition if interval < 2 else 0)
        back = matrix.argmin(axis=0)
        new = matrix[back, np.arange(len(choices[i]))]+costs[i]
        if not np.isfinite(new).any():
            new = np.asarray(costs[i]); back = np.full(len(new), int(dp.argmin()))
        paths.append(back); dp=new
    state=int(dp.argmin()); chosen=[state]
    for back in reversed(paths):
        state=int(back[state]); chosen.append(state)
    selected=[choices[i][j] for i,j in enumerate(reversed(chosen))]
    return {n['id']: q for group,q in zip(groups,selected)
            if not any(n['id'] in protected for n in group) for n in group}
