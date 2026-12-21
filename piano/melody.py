"""One upper/lower voice per attack and conservative synchronization."""

ROLE_VERSION = 9


def highest_voice_ids(notes):
    """Automatic candidates: highest pitch in each fixed-32nd attack cell."""
    return {n['id'] for group in attack_groups(notes)
            for n in group if n['pitch'] == max(x['pitch'] for x in group)}


def track_melody(groups, overrides, highest_ids=None):
    """Beam search through a continuous upper voice, including silent states.

    The register is local, so a low solo phrase is valid. Negative role edits
    provide accompaniment-pattern evidence, rather than a permanent pitch ban.
    """
    from collections import defaultdict
    from bisect import bisect_left, bisect_right
    hints = defaultdict(list)
    for g in groups:
        for n in g:
            if overrides.get(n['id']) == 'accompaniment':
                hints[n['pitch']].append(n['score_start'])
    highest_ids = highest_ids if highest_ids is not None else highest_voice_ids([n for g in groups for n in g])
    states = [(0., None, None)]
    for index, group in enumerate(groups):
        at = group[0]['score_start']
        nearby = [max(n['pitch'] for n in g) for g in groups[max(0,index-12):index+13]
                  if abs(g[0]['score_start']-at) <= 4]
        register = sorted(nearby)[int((len(nearby)-1)*.65)]
        explicit = [n for n in group if overrides.get(n['id']) == 'melody']
        choices = explicit or [n for n in sorted(group,key=lambda n:n['pitch'],reverse=True)[:4]
                              if n['id'] not in overrides and n['id'] in highest_ids]
        candidates = []
        for score, previous, path in states:
            if not explicit:
                candidates.append((score-.18,previous,(path,None)))
            for n in choices:
                pitch=n['pitch']; duration=.125
                # A phrase can descend or change register without becoming an
                # accompaniment. Keep the highest-attack candidate eligible.
                gain=.75-.06*max(0,register-pitch)+.12*min(2,duration)
                gain-=.08*(max(x['pitch'] for x in group)-pitch)
                same=hints[pitch]
                if bisect_right(same,at+2)>bisect_left(same,at-2):gain-=1.4
                if previous and at-previous['score_start']<=4:
                    jump=abs(pitch-previous['pitch'])
                    gain-=.055*min(18,jump)
                candidates.append((score+gain,n,(path,n['id'])))
        # Carrying the same last voice has the same future, keep its best path.
        best={}
        for state in candidates:
            key=state[1]['id'] if state[1] else None
            if key not in best or state[0]>best[key][0]:best[key]=state
        states=sorted(best.values(),key=lambda s:s[0],reverse=True)[:24]
    selected=set();path=max(states,key=lambda s:s[0])[2] if states else None
    while path:
        path,identity=path
        if identity is not None:selected.add(identity)
    return selected


def attack_groups(notes):
    import math
    cells = {}
    for n in sorted((n for n in notes if n.get('enabled', True) and not n.get('deleted')),
                    key=lambda n: (n['score_start'], n['pitch'], str(n['id']))):
        # Same half-up rule as the editor; never change the saved timing.
        cell = math.floor(n['score_start']*8 + .5 + 1e-8)
        cells.setdefault(cell, []).append(n)
    return list(cells.values())


def track_bass(groups, melody_ids, overrides):
    """Follow a low voice with silent states instead of labeling every minimum."""
    states = [(0., None, None)]
    for index, group in enumerate(groups):
        at = group[0]['score_start']
        ordered = sorted(group, key=lambda n: (n['pitch'], str(n['id'])))
        explicit = [n for n in ordered if overrides.get(n['id']) == 'bass']
        neighbors = [min(n['pitch'] for n in g) for g in groups[max(0,index-12):index+13]
                     if abs(g[0]['score_start']-at) <= 4]
        low_support = sum(p < 55 for p in neighbors) >= 2
        melodic = next((n for n in group if n['id'] in melody_ids), None)
        choices = explicit[:1] if explicit else [n for n in ordered[:3]
                  if n['id'] not in overrides and n['id'] not in melody_ids and n['pitch'] < 63]
        candidates = []
        for score, previous, path in states:
            if not explicit:
                candidates.append((score-.12, previous, (path, None)))
            for note in choices:
                pitch = note['pitch']
                continuing = (previous is not None and at-previous['score_start'] <= 1
                              and abs(pitch-previous['pitch']) <= 5 and low_support)
                # C4-D4 can finish a genuine low-register run, but cannot start
                # a new automatic bass voice merely by being the lowest tone.
                if not explicit and pitch >= 60 and not continuing:
                    continue
                duration = .125
                gain = (.9 if pitch < 55 else .35 if pitch < 60 else .12)
                gain += .12*min(2,duration) + .1*(pitch == ordered[0]['pitch'])
                gain += .2 if melodic and melodic['pitch']-pitch >= 7 else 0
                gain += .12 if len(group) > 1 else 0
                if previous and at-previous['score_start'] <= 4:
                    gain += .15-.035*min(24,abs(pitch-previous['pitch']))
                candidates.append((score+gain,note,(path,note['id'])))
        best = {}
        for state in candidates:
            key = state[1]['id'] if state[1] else None
            if key not in best or state[0] > best[key][0]:
                best[key] = state
        states = sorted(best.values(),key=lambda s:s[0],reverse=True)[:24]
    selected = set()
    path = max(states,key=lambda s:s[0])[2] if states else None
    while path:
        path, identity = path
        if identity is not None:
            selected.add(identity)
    return selected


def assign(notes, overrides=None):
    overrides=overrides or {}
    groups=attack_groups(notes)
    highest_ids=highest_voice_ids(notes)
    selected=track_melody(groups,overrides,highest_ids)
    selected.update(n['id'] for n in notes if overrides.get(n['id'])=='melody')
    bass_selected=track_bass(groups,selected,overrides)
    conflicts=[]
    for group in groups:
        ordered=sorted(group,key=lambda n:(n['pitch'],str(n['id'])))
        high=next((n for n in ordered if n['id'] in selected),None)
        low=next((n for n in ordered if n['id'] in bass_selected),None)
        if low is high:low=None
        for n in group:n['auto_role']='melody' if n is high else 'bass' if n is low else 'accompaniment'
        winners = {}
        for role, default in [('melody', high), ('bass', low)]:
            explicit = [n for n in ordered if overrides.get(n['id']) == role]
            # Old projects can contain duplicates; resolve deterministically.
            winners[role] = (explicit[-1] if role == 'melody' else explicit[0]) if explicit else (
                default if default is not None and default['id'] not in overrides else None)
        for n in group:
            # Re-grouping after moves/alignment is not a user role edit.
            # Preserve every explicit ID; surface conflicts instead of erasing one.
            n['role'] = overrides.get(n['id'], next((r for r, winner in winners.items() if winner is n), 'accompaniment'))
        for role in ('melody','bass'):
            explicit=[n['id'] for n in group if overrides.get(n['id'])==role]
            if len(explicit)>1:
                conflicts.append(dict(role=role,start_beat=int(group[0]['score_start']*8+.5+1e-8)/8,note_ids=explicit))
    return dict(version=ROLE_VERSION, method='continuous_upper_voice_with_silence',
                highest_voice_only=False, automatic_highest_voice_only=True,
                manual_roles_preserved=True,
                manual_conflicts=conflicts,
                role_timing='fixed32',
                bass_method='continuous_lower_voice_with_register_gate',
                bass_ids=[n['id'] for n in notes if n.get('role')=='bass'],
                melody_ids=[n['id'] for n in notes if n.get('role')=='melody'],
                confidence='estimated', manual_count=len(overrides))
