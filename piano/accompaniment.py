"""Reuse singing harmony/shapes for long, accompanied melody rests only."""
from bisect import bisect_left, bisect_right
from fractions import Fraction as F


def melody_gaps(notes, extent, minimum):
    cursor, gaps = F(0), []
    for n in sorted((n for n in notes if n['role']=='melody'),key=lambda n:n['start']):
        if n['start']-cursor >= minimum:gaps.append((cursor,n['start']))
        cursor = max(cursor,n['end'])
    if extent-cursor >= minimum:gaps.append((cursor,extent))
    return gaps


def source_shape(local, capo, at):
    """Small source-note shape; no guessed third, seventh or substituted bass."""
    from .guitar import fingerings, TUNING
    from . import left_hand
    from itertools import combinations
    if not local:return ()
    bass = min((n for n in local if n['role']=='bass'),key=lambda n:(abs(n['start']-at),n['pitch']),default=min(local,key=lambda n:n['pitch']))
    def playable_pitch(n, ceiling=80):
        choices = [n['pitch']+octave for octave in (0,-12,12,-24,24)
                   if n['pitch']+octave<ceiling and any(0<=n['pitch']+octave-base-capo<=5 for base in TUNING)]
        return min(choices,key=lambda p:abs(p-n['pitch'])) if choices else None
    low = playable_pitch(bass,60+capo)
    if low is None:return ()
    tones=[]
    for n in sorted(local,key=lambda n:(n['role']=='bass',-(n['end']-n['start']),-n.get('velocity',80),n['pitch'])):
        pitch = playable_pitch(n)
        if pitch is not None and pitch>low and pitch%12!=low%12 and pitch%12 not in {p%12 for p in tones}:
            tones.append(pitch)
        if len(tones)==3:break
    for count in (2,1):
        candidates=[]
        for upper in combinations(tones,count):
            for pos in fingerings(tuple(sorted((*upper,low),reverse=True)),capo,15):
                fs=[f for _,f in pos]
                if max(fs)>5 or sum(f>0 for f in fs)>2:continue
                if pos[-1][0]!=max(s for s,_ in pos):continue
                fingers=left_hand.candidates(pos)
                if fingers:candidates.append((max(fs)*2+sum(fs)+fingers[0][4],tuple(sorted(pos))))
        if candidates:return min(candidates)[1]
    return ()


def fill(document, source, notes, path, specs, capo, transpose):
    # Lazy imports keep singing's existing fingerstyle reuse free of import cycles.
    from .guitar import fraction, slices, TUNING
    from .singing import accompaniment_timeline, picking_notes, pattern_for
    from .harmony import analyze, apply_overrides, singing_skeleton
    from .chord_voicing import choose, shapes
    from . import left_hand

    scale = 2 if document.get('guitar_half_time',True) else 1
    gaps = melody_gaps(source,fraction(specs[-1]['end_beat']),scale*2)
    starts = [n['start'] for n in source]
    # A missing melody label alone does not justify playing through silence.
    gaps = [(a,b) for a,b in gaps if any(n['role']!='melody' for n in
            source[bisect_left(starts,a):bisect_left(starts,b)])]
    if not gaps:return notes,path,dict(attacks=0,ranges=[])
    activity_starts,activity_ends=[],[]
    for n in source:
        if n['role']=='melody':continue
        activity_starts.append(n['start'])
        activity_ends.append(max(n['end'],activity_ends[-1] if activity_ends else F(0)))
    protected={n['id']:n for a,_,active,_ in path for n in active
               if n['start']==a and n.get('_bass_importance',0)>=3.5}
    protected_starts,protected_ends=[],[]
    for n in sorted(protected.values(),key=lambda n:n['start']):
        protected_starts.append(n['start'])
        protected_ends.append(max(n['end'],protected_ends[-1] if protected_ends else F(0)))
    evidence = [dict(n,pitch=n['pitch']+transpose) for n in source]
    edits = [dict(e,root=(e['root']+transpose)%12 if e['root'] is not None else None,
                  bass=(e['bass']+transpose)%12 if e.get('bass') is not None else None)
             for e in document.get('chord_overrides') or []]
    analysis = apply_overrides(analyze(evidence,specs),edits)
    timeline = accompaniment_timeline(singing_skeleton(analysis,evidence,minimum=scale),scale==2)
    rows, ranges, patterns, fallback_shapes = [], [], [], {}
    gap_starts = [a for a,_ in gaps]
    gap_patterns = {}
    for row in timeline:
        if row['root'] is None:continue
        i = max(0,bisect_right(gap_starts,F(str(row['start'])))-1)
        while i<len(gaps) and gaps[i][0]<F(str(row['end'])):
            a,b = gaps[i];start=max(a,F(str(row['start'])));end=min(b,F(str(row['end'])))
            if start<end:
                reliable = row.get('manual') or row['confidence']>=.6
                available = shapes(row['root'],row['quality'],row['bass'],capo) if reliable else ()
                fallback = ()
                if not any(max(f for _,f in pos)<=5 for pos,_ in available):
                    local = [n for n in evidence[bisect_left(starts,start-scale*2):bisect_left(starts,end)]
                             if n['role']!='melody' and n['end']>start]
                    fallback = source_shape(local,capo,start)
                    if not fallback:
                        i+=1;continue
                if i not in gap_patterns:
                    local = source[bisect_left(starts,a):bisect_left(starts,b)]
                    gap_patterns[i] = 'thumb-pair' if pattern_for(local,a,b,'auto')=='sparse' else 'fingerpick'
                pattern = gap_patterns[i]
                index=len(rows)
                if fallback:fallback_shapes[index]=fallback
                rows.append(dict(row,start=float(start),end=float(end)))
                ranges.append((start,end,a));patterns.append(pattern)
            i+=1
    if not rows:return notes,path,dict(attacks=0,ranges=[])
    confident = [(i,row) for i,row in enumerate(rows) if i not in fallback_shapes]
    _, selected = choose([row for _,row in confident],simple=True,capo=capo,max_fret=5)
    voicings = {confident[i][0]:pos for i,pos in selected.items()}
    voicings.update(fallback_shapes)
    generated, positions, replaced, summaries = [], {}, [], []
    for i,(start,end,origin) in enumerate(ranges):
        pos = voicings[i]
        if max(f for _,f in pos)>5:continue
        pattern = patterns[i];step=F(scale,2) if pattern=='fingerpick' else F(scale)
        at = origin+(start-origin)//step*step
        if at<start:at+=step
        if at>=end:continue
        shape_hand = left_hand.state(pos,left_hand.candidates(pos)[0])
        fingers = {s:j for s,_,j in shape_hand[1]}
        before = len(generated)
        while at<end:
            activity=bisect_right(activity_starts,at)-1
            held=bisect_right(protected_starts,at)-1
            if activity<0 or at>=activity_ends[activity] or (held>=0 and at<protected_ends[held]):
                at+=step;continue
            string,fret = picking_notes(pos,int((at-origin)/step),pattern)[0]
            pitch = TUNING[string]+capo+fret
            identity = f"generated-accompaniment-{len(generated)}"
            finger = fingers.get(string,0)
            hand = (shape_hand[0],((string,fret,finger),) if finger else (),
                    abs(fret-(shape_hand[0]+finger-1)) if finger else 0,0)
            release=min(at+step,end,activity_ends[activity])
            if held+1<len(protected_starts):release=min(release,protected_starts[held+1])
            generated.append(dict(id=identity,start=at,end=release,pitch=pitch,source_pitch=pitch,
                                  role='bass' if string==pos[-1][0] else 'accompaniment',velocity=70,
                                  _generated=True,_hand_state=hand))
            positions[identity]=(string,fret);at+=step
        if len(generated)>before:
            if i not in fallback_shapes:
                generated[before]['_accompaniment_chord']=rows[i]['symbol']
            replaced.append((start,end))
            summaries.append(dict(start_beat=float(start),end_beat=float(end),pattern=pattern,
                                  chord=rows[i]['symbol'] if i not in fallback_shapes else None,
                                  basis='source_notes' if i in fallback_shapes else 'chord'))
    if not generated:return notes,path,dict(attacks=0,ranges=[])
    # Rebuild slices once. Replace ordinary source accompaniment in filled rows;
    # preserve melody attacks and cut held notes rather than resurrecting them.
    retained = {}; range_starts=[a for a,_ in replaced]
    for start,_,active,mapping in path:
        for n in active:
            if n['start']==start:
                retained[n['id']]=n;positions[n['id']]=mapping[n['id']]
    kept=[]
    for n in retained.values():
        i=bisect_right(range_starts,n['start'])-1
        optional = n['role']!='melody' and n['id'] not in protected
        if optional and i>=0 and n['start']<replaced[i][1]:continue
        next_range=bisect_right(range_starts,n['start'])
        end=min(n['end'],replaced[next_range][0]) if optional and next_range<len(replaced) else n['end']
        kept.append(dict(n,end=end))
    kept.extend(generated)
    rebuilt=[(a,b,active,{n['id']:positions[n['id']] for n in active}) for a,b,active in slices(kept,specs)]
    return kept,rebuilt,dict(attacks=len(generated),ranges=summaries)
