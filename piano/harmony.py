"""Bounded offline harmonic analysis: one chroma sweep, top-8 sequence DP."""
import numpy as np

VERSION = 1
NAMES = ('C', 'C♯', 'D', 'E♭', 'E', 'F', 'F♯', 'G', 'A♭', 'A', 'B♭', 'B')
QUALITIES = {'': (0, 4, 7), 'm': (0, 3, 7), '7': (0, 4, 7, 10),
             'maj7': (0, 4, 7, 11), 'm7': (0, 3, 7, 10),
             'dim': (0, 3, 6), 'sus2': (0, 2, 7), 'sus4': (0, 5, 7)}
CANDIDATES = [(root, quality, tuple((root+i) % 12 for i in tones))
              for root in range(12) for quality, tones in QUALITIES.items()]
MASKS = np.array([[int(pc in tones) for pc in range(12)]
                  for _, _, tones in CANDIDATES], dtype=float)


def symbol(root, quality, bass=None):
    return NAMES[root]+quality+(('/'+NAMES[bass]) if bass is not None and bass != root else '')


def analyze(notes, specs, lookahead=1):
    # A difference-array sweep is O(notes + frames*12), independent of sustain.
    end = max(float(s['end_beat']) for s in specs)
    count = max(1, int(np.ceil(end*8)))
    delta = np.zeros((count+1, 12)); bass_delta = np.zeros_like(delta)
    attacks = np.zeros(count); activity_delta = np.zeros(count+1)
    for n in notes:
        a = max(0, min(count-1, int(round(float(n['start'])*8))))
        # Cap decay evidence at two quarter beats to limit piano pedal smearing.
        b = max(a+1, min(count, int(np.ceil(min(float(n['end']), float(n['start'])+2)*8))))
        actual_end = max(b,min(count,int(np.ceil(float(n['end'])*8))))
        activity_delta[a] += 1; activity_delta[actual_end] -= 1
        pc = n['pitch'] % 12
        weight = .55 if n['role'] == 'melody' else 1.
        delta[a, pc] += weight; delta[b, pc] -= weight
        if actual_end > b:
            delta[b,pc] += weight*.25; delta[actual_end,pc] -= weight*.25
        if n['role'] == 'bass':
            bass_weight = 1. if float(n['end']-n['start']) >= 1 else .1
            bass_delta[a, pc] += bass_weight; bass_delta[b, pc] -= bass_weight
            if actual_end > b:
                bass_delta[b,pc] += bass_weight*.25; bass_delta[actual_end,pc] -= bass_weight*.25
        if n['role'] != 'melody': attacks[a] += 1
    frames = np.minimum(np.cumsum(delta[:-1], axis=0), 2.)
    bass_frames = np.minimum(np.cumsum(bass_delta[:-1], axis=0), 1.)
    active = np.cumsum(activity_delta[:-1]) > 0
    rest_edges = set(); frame = 0
    while frame < count:
        if active[frame]: frame += 1; continue
        finish = frame+1
        while finish < count and not active[finish]: finish += 1
        if finish-frame >= 4: rest_edges.update((frame/8,finish/8))
        frame = finish
    prefix = np.vstack((np.zeros(12), np.cumsum(frames, axis=0)))
    bass_prefix = np.vstack((np.zeros(12), np.cumsum(bass_frames, axis=0)))
    rows = []
    for spec in specs:
        start, stop = float(spec['start_beat']), float(spec['end_beat'])
        # Include half-beat attacks for syncopation, never cut on melody alone.
        points = {start, stop}
        points.update(at for at in rest_edges if start < at < stop)
        for frame in range(max(0, int(round(start*8))), min(count, int(np.ceil(stop*8)))):
            at = frame/8
            if start < at < stop and frame % 4 == 0 and attacks[frame]:
                points.add(at)
        points = sorted(points)
        for a, b in zip(points, points[1:]):
            ia, ib = int(round(a*8)), min(count, int(round(b*8)))
            energy = prefix[ib]-prefix[ia]
            if energy.sum() < .01:
                rows.append(dict(start=a, end=b, options=None)); continue
            # A one-beat look-ahead gathers broken chords; local evidence still dominates.
            look = min(count, int(round(min(stop, a+lookahead)*8)))
            evidence = energy + .35*(prefix[look]-prefix[ia])
            evidence /= max(1., evidence.sum())
            bass = bass_prefix[ib]-bass_prefix[ia]
            bass /= max(1., bass.sum())
            scores = 5*(MASKS@evidence) - 3*((1-MASKS)@evidence)
            scores += .65*(MASKS@bass)
            scores -= .14*(MASKS.sum(axis=1)-3)
            for i, (root, _, tones) in enumerate(CANDIDATES):
                scores[i] += .8*bass[root]
                scores[i] -= .35*sum(evidence[pc] < .015 for pc in tones)
            ids = sorted(range(len(scores)), key=lambda i: (-scores[i], i))[:8]
            rows.append(dict(start=a, end=b, options=[(i, float(scores[i])) for i in ids], bass=bass))
    # Backpointers, rather than copying full paths at every step.
    layers = []; previous = {None: 0.}
    for row in rows:
        options = row['options'] or [(None, 0.)]
        current = {}; links = {}
        for candidate, score in options:
            choices = []
            for old, total in previous.items():
                penalty = 0 if candidate == old or candidate is None or old is None else .85
                choices.append((total+score-penalty, old))
            value, parent = max(choices, key=lambda x: x[0])
            current[candidate] = value; links[candidate] = parent
        layers.append(links); previous = current
    selected = []
    node = max(previous, key=previous.get)
    for links in reversed(layers):
        selected.append(node); node = links[node]
    selected.reverse()
    timeline = []
    for row, index in zip(rows, selected):
        if index is None:
            entry = dict(start=row['start'], end=row['end'], root=None, quality='', bass=None,
                         symbol='N.C.', confidence=1., alternatives=[])
        else:
            root, quality, tones = CANDIDATES[index]
            bass = int(np.argmax(row['bass'])) if max(row['bass']) >= .65 else root
            # Only stable chord-member bass becomes an inversion in phase one.
            if bass not in tones: bass = root
            scores = dict(row['options']); margin = scores[index]-max(v for k,v in row['options'] if k != index)
            entry = dict(start=row['start'], end=row['end'], root=root, quality=quality, bass=bass,
                         symbol=symbol(root, quality, bass), confidence=round(max(0., min(1., .5+margin/2)), 3),
                         alternatives=[symbol(*CANDIDATES[k][:2]) for k,_ in row['options'] if k != index][:3])
        if timeline and all(timeline[-1][k] == entry[k] for k in ('root','quality','bass')):
            timeline[-1]['end'] = entry['end']; timeline[-1]['confidence'] = min(timeline[-1]['confidence'], entry['confidence'])
        else: timeline.append(entry)
    return timeline


def apply_overrides(timeline, overrides):
    for edit in overrides or []:
        a, b = edit['start_beat'], edit['end_beat']
        result = []
        for row in timeline:
            if row['end'] <= a or row['start'] >= b:
                result.append(row); continue
            if row['start'] < a: result.append(dict(row, end=a))
            root, quality, bass = edit['root'], edit['quality'], edit.get('bass')
            result.append(dict(row, start=max(a,row['start']), end=min(b,row['end']), root=root,
                               quality=quality, bass=bass if bass is not None else root,
                               symbol='N.C.' if root is None else symbol(root,quality,bass),
                               confidence=1., alternatives=[], manual=True))
            if row['end'] > b: result.append(dict(row, start=b))
        timeline = result
    return timeline


def singing_skeleton(timeline, notes, minimum=1):
    """Conservative accompaniment reduction, retaining supported fast changes.

    One prefix sweep measures sustained colour/bass. Brief changes may merge
    only into a neighbouring chord compatible with the observed pitch classes.
    Manual harmony, major/minor identity and rests are never blindly rewritten.
    """
    if not timeline: return []
    count=max(1,int(np.ceil(timeline[-1]['end']*8)))
    delta=np.zeros((count+1,12));stable=np.zeros_like(delta);bass=np.zeros_like(delta)
    onsets={}
    for n in notes:
        a=max(0,min(count-1,int(round(float(n['start'])*8))))
        b=max(a+1,min(count,int(np.ceil(float(n['end'])*8))))
        pc=n['pitch']%12;weight=.3 if n['role']=='melody' else 1.
        delta[a,pc]+=weight;delta[b,pc]-=weight
        if float(n['end']-n['start'])>=1:
            stable[a,pc]+=1;stable[b,pc]-=1
            if n['role']=='bass':bass[a,pc]+=1;bass[b,pc]-=1
        group=onsets.setdefault(a,dict(bass=set(),harmony=set()))
        if n['role']=='bass':group['bass'].add(pc)
        elif n['role']!='melody':group['harmony'].add(pc)
    def prefix(values):
        return np.vstack((np.zeros(12),np.cumsum(np.clip(np.cumsum(values[:-1],axis=0),0,1),axis=0)))
    evidence,sustained,stable_bass=map(prefix,(delta,stable,bass))
    def window(values,row,padding=0):
        a=max(0,int(round((row['start']-padding)*8)));b=min(count,int(round((row['end']+padding)*8)))
        return (values[b]-values[a])/max(1,b-a)
    def strong(row):
        if row['root'] is None:return False
        group=onsets.get(int(round(row['start']*8)),{})
        tones={(row['root']+i)%12 for i in QUALITIES[row['quality']]}
        return bool(group.get('bass',set())&{row['bass'],row['root']}) and len(group.get('harmony',set())&tones)>=2
    rows=[dict(r) for r in timeline]
    for i,row in enumerate(rows):
        if row['root'] is None or row.get('manual'):continue
        root,quality=row['root'],row['quality'];duration=row['end']-row['start']
        supported=strong(row);held=window(sustained,row)
        if quality in ('7','maj7','m7'):
            colour=(root+QUALITIES[quality][-1])%12
            if held[colour]<.65 and not supported:row['quality']='m' if quality=='m7' else ''
        elif (quality in ('sus2','sus4') and duration<minimum and not supported
              and held[(root+(2 if quality=='sus2' else 5))%12]<.65):
            # Resolve only when a nearby same-root third establishes maj/min.
            for other in sorted(range(max(0,i-2),min(len(rows),i+3)),key=lambda j:abs(j-i)):
                if other==i:continue
                neighbour=timeline[other]
                if neighbour['root']==root and neighbour['quality'] in ('','7','maj7','m','m7'):
                    row['quality']='m' if neighbour['quality'] in ('m','m7') else '';break
        if row['bass']!=root and window(stable_bass,row)[row['bass']]<.65 and not supported:
            row['bass']=root
        row['symbol']=symbol(root,row['quality'],row['bass'])
    def merge(rows):
        result=[]
        for row in rows:
            if result and all(result[-1][k]==row[k] for k in ('root','quality','bass')):
                result[-1]['end']=row['end'];result[-1]['confidence']=min(result[-1]['confidence'],row['confidence'])
                result[-1]['manual']=result[-1].get('manual',False) or row.get('manual',False)
            else:result.append(dict(row))
        return result
    rows=merge(rows)
    for i,row in enumerate(rows):
        if row['root'] is None or row.get('manual') or row['end']-row['start']>=minimum or strong(row):continue
        energy=window(evidence,row);choices=[]
        for j in (i-1,i+1):
            if not 0<=j<len(rows):continue
            other=rows[j]
            if other['root'] is None:continue
            tones=[(other['root']+k)%12 for k in QUALITIES[other['quality']]]
            fit=float(energy[tones].sum()/max(.001,energy.sum()))
            # Never change the same root's major/minor third for convenience.
            if other['root']==row['root'] and (3 in QUALITIES[other['quality']])!=(3 in QUALITIES[row['quality']]):continue
            if fit>=.75:choices.append((fit,other['end']-other['start'],j<i,other))
        if choices:
            other=max(choices,key=lambda item:item[:3])[-1]
            for key in ('root','quality','bass','symbol'):row[key]=other[key]
    return merge(rows)


def melody_compatibility(timeline, notes, unit=1):
    """Report sustained/accented non-chord tones, without rejecting passing tones.

    A flag is review evidence, not proof of an incorrect chord: suspensions and
    expressive appoggiaturas can be intentional. Uses the original assigned lead.
    """
    from bisect import bisect_right, bisect_left
    starts=[r['start'] for r in timeline]
    result=[]
    for n in notes:
        if n.get('role')!='melody':continue
        duration=float(n['end']-n['start'])
        accented=abs(float(n['start'])/unit-round(float(n['start'])/unit))<1e-6
        if duration<unit and not (accented and duration>=unit/2):continue
        first=max(0,bisect_right(starts,float(n['start']))-1)
        last=bisect_left(starts,float(n['end']))
        for row in timeline[first:last]:
            begin=max(float(n['start']),row['start']);end=min(float(n['end']),row['end'])
            if end-begin<unit/2 or row['root'] is None:continue
            tones={(row['root']+i)%12 for i in QUALITIES[row['quality']]}
            if n['pitch']%12 not in tones:
                result.append(dict(note_id=n['id'],start_beat=begin,end_beat=end,
                                   pitch=n['pitch'],symbol=row['symbol'],manual=bool(row.get('manual'))))
    return result
