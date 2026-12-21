"""Chord accompaniment, separate from mandatory-melody fingerstyle export."""
from fractions import Fraction as F
from bisect import bisect_right
from copy import deepcopy
from .guitar import (normalize, timeline_measures, pair, half_time, half_measure_specs,
                    complete_first_measure, validate_canonical, skeleton,
                    simple_rhythm_context, fit_register_limited, fit_register, solve, serialize,
                    normalize_guitar_rhythm, thirty_second_groups, TUNING, arrange as arrange_simple)
from .harmony import analyze, apply_overrides, singing_skeleton, NAMES, QUALITIES, melody_compatibility
from .chord_voicing import choose
from .singing_structure import section_patterns, section_at
from .strumming import select_templates, stroke, brush_positions, phrase_releases, velocity_curve
from .instrumental_accompaniment import harmony_notes, enrich

VERSION = 24

class InstrumentalRangeError(ValueError):
    """The complete instrumental melody cannot fit at any chord capo."""

VOCAL_SECTIONS={'verse','prechorus','chorus','bridge'}
INSTRUMENTAL_SECTIONS={'intro','interlude','outro'}


def fill_instrumental_release_gaps(song, ranges, half=False):
    """Absorb tiny release rests, preserving every attack and section boundary."""
    result = deepcopy(song)
    scale = F(2) if half else F(1)
    intervals = [(F(str(r['start_beat']))/scale, F(str(r['end_beat']))/scale)
                 for r in ranges]
    rows, cursor = [], F(0)
    for bar in result['document']['measures']:
        for event in bar['events']:
            start = cursor+F(*event['at'])
            rows.append((start, start+F(*event['duration']), event, bar))
        signature = bar['timeSignature']
        cursor += F(signature['numerator']*4, signature['denominator'])
    removed = set()
    for left, rest, right in zip(rows, rows[1:], rows[2:]):
        a, end, previous, _ = left
        start, stop, event, bar = rest
        next_start, _, following, _ = right
        if (previous['notes'] and not event['notes'] and following['notes']
                and end == start and stop == next_start and stop-start <= F(1,8)
                and any(begin <= a < start < next_start < finish
                        for begin, finish in intervals)):
            # A cross-bar release must keep its bar-local notation.
            if previous not in bar['events']:
                continue
            previous['duration'] = pair(F(*previous['duration'])+stop-start)
            removed.add(event['id'])
    for bar in result['document']['measures']:
        bar['events'] = [e for e in bar['events'] if e['id'] not in removed]
        for group in bar['groups']:
            group['eventIds'] = [key for key in group['eventIds'] if key not in removed]
        bar['groups'] = [g for g in bar['groups'] if g['eventIds']]
    return result


def instrumental_ranges(document, extent):
    """Only explicit non-vocal sections switch mode; unknown regions accompany."""
    ranges=[]
    for section in document.get('manual_sections') or []:
        if section.get('kind') not in INSTRUMENTAL_SECTIONS:continue
        a=max(F(0),F(str(section['start_beat'])));b=min(extent,F(str(section['end_beat'])))
        if b>a:ranges.append(dict(section,start_beat=float(a),end_beat=float(b)))
    return sorted(ranges,key=lambda row:row['start_beat'])


def instrumental_score(document, notes, specs, ranges, capo):
    """Reuse the simple fingerstyle skeleton and hand solver at the song's capo."""
    source=[];ends=[F(str(r['end_beat'])) for r in ranges]
    for n in notes:
        index=bisect_right(ends,n['start'])
        while index<len(ranges):
            section=ranges[index];a,b=F(str(section['start_beat'])),ends[index]
            if a>=n['end']:break
            source.append(dict(n,id=f"instrument-{index}-{n['id']}",start=max(a,n['start']),end=min(b,n['end'])))
            index+=1
    if not source:return None,0,{}
    chosen,_=skeleton(source,specs,document.get('guitar_half_time',True),'simple',ranges)
    if not chosen:return None,0,{}
    simple_rhythm_context(chosen,document.get('guitar_half_time',True),ranges)
    limited=document.get('guitar_lower_register') is not False
    fitted=(fit_register_limited(chosen,capo,specs,sections=ranges,simple=True)
            if limited else fit_register(chosen,capo))
    solution=solve(fitted[0],specs,capo,15,True) if fitted else None
    if solution is None:raise InstrumentalRangeError('無人聲段落的簡單指彈無法在目前 Capo 保留完整旋律；請啟用「降調／降八度」，或校對旋律音域與段落。')
    path=solution[0]
    required={n['id'] for n in source if n['role']=='melody'}
    retained={n['id'] for start,_,active,positions in path for n in active
              if n['start']==start and n['id'] in positions}
    if not required.issubset(retained):raise ValueError('無人聲段落的主旋律起音遺漏，已停止匯出。')
    score,_=serialize({**document,'arrangementName':document.get('arrangementName',document['name'])},path,specs,capo,'instrument')
    # Same untied attack notation as simple fingerstyle; source releases must
    # not turn held notes into a chain of tiny artificial re-attacks.
    score=normalize_guitar_rhythm(score,True,specs)
    score.pop('_quantization_omissions',None)
    for bar,spec in zip(score['document']['measures'],specs):
        for event in bar['events']:
            at=F(str(spec['start_beat']))+F(*event['at'])
            boundary=next((F(str(r['end_beat'])) for r in ranges if F(str(r['start_beat']))<=at<F(str(r['end_beat']))),None)
            if boundary is None:raise ValueError('段落交界的旋律起音無法放入格線，請校對交界拍點。')
            event['duration']=pair(min(F(*event['duration']),boundary-at))
            event['id']='if-'+event['id']
            for note in event['notes']:
                note['id']='if-'+note['id'];note.pop('_role',None)
    for relation in score['document']['relations']:
        relation['id']='if-'+relation['id']
        relation['fromNoteId']='if-'+relation['fromNoteId'];relation['toNoteId']='if-'+relation['toNoteId']
    return score,len(required),dict(octave_changes=fitted[1],register_phrases=fitted[3] if limited else [])


def accompaniment_timeline(timeline, half):
    """Keep accompaniment on a final sixteenth grid, before generating attacks.

    Analysis release edges are evidence, not instructions to re-strike a chord.
    Snap boundaries once in source coordinates; collapse sub-grid interruptions.
    """
    step = F(1,2) if half else F(1,4)
    def snap(value):
        at = F(str(value)); lower = at//step*step
        return min((lower,lower+step),key=lambda x:(abs(x-at),x))
    result = []
    for row in timeline:
        start,end = snap(row['start']),snap(row['end'])
        if end <= start: continue
        entry = dict(row,start=float(start),end=float(end))
        if entry['root'] is None: entry['symbol']=''
        if result and all(result[-1][k]==entry[k] for k in ('root','quality','bass')):
            result[-1]['end']=entry['end']
            result[-1]['confidence']=min(result[-1]['confidence'],entry['confidence'])
        else: result.append(entry)
    return result


def pattern_for(notes, start, end, requested):
    if requested != 'auto': return requested
    counts = {}
    for n in notes:
        if start <= n['start'] < end and n['role'] != 'melody':
            counts[n['start']] = counts.get(n['start'],0)+1
    if not counts or len(counts)/max(.5,float(end-start)) < .7: return 'sparse'
    return 'strum' if sum(v>=3 for v in counts.values())/len(counts) >= .45 else 'fingerpick'


def picking_notes(positions, phase, pattern='fingerpick'):
    """Shared T1213121 / T1 cycles, from a legal chord shape."""
    if len(positions)<2:return positions
    upper = positions[:-1]
    cycle = ((positions[-1],upper[-1]) if pattern=='thumb-pair' else
             (positions[-1],upper[-1],upper[len(upper)//2],upper[-1],
              upper[0],upper[-1],upper[len(upper)//2],upper[-1]))
    return (cycle[phase%len(cycle)],)


def arrange(document, identity='local'):
    from .arcs import finalize_connections
    result=_arrange_export({**document,'guitar_first_attack_only':True},identity)
    result['song']=finalize_connections(result['song'],document,result.pop('_arc_mapping',{}))
    validate_canonical(result['song'])
    return result


def _arrange_export(document, identity='local'):
    notes=normalize(document)
    ranges=instrumental_ranges(document,F(str(timeline_measures(document)[-1]['end_beat'])))
    if document.get('guitar_chord_mode','singing')=='singing' and ranges and any(n['role']=='melody' for n in notes):
        shared=arrange_simple({**document,'guitar_bass_mode':'simple'},identity)
        down=-shared['report']['transpose_semitones']
        trial=deepcopy(document)
        for note in trial['quantized_notes']:note['pitch']-=down
        for chord in trial.get('chord_overrides') or []:
            for key in ('root','bass'):
                if chord.get(key) is not None:chord[key]=(chord[key]-down)%12
        result=_arrange(trial,identity,shared)
        result['report'].update({key:shared['report'][key] for key in
                                ('lower_register','key_preserved','transpose_semitones','octave_changes','register_phrases')})
        result['report']['instrumental_base']='simple-fingerstyle'
        result['_arc_mapping']=shared['report']
        return result
    # Try the original key first. Any key shift applies to melody, accompaniment,
    # inferred chords and manual chords together; source data remains untouched.
    limited=document.get('guitar_lower_register') is not False
    last_error=None
    for down in range(12) if limited else [0]:
        trial=deepcopy(document)
        if down:
            for note in trial['quantized_notes']:note['pitch']-=down
            for chord in trial.get('chord_overrides') or []:
                for key in ('root','bass'):
                    if chord.get(key) is not None:chord[key]=(chord[key]-down)%12
        try:
            result=_arrange(trial,identity)
            result['report'].update(lower_register=limited,key_preserved=down==0,transpose_semitones=-down)
            return result
        except InstrumentalRangeError as error:last_error=error
    raise InstrumentalRangeError('無人聲段落的完整旋律仍無法放進實際第15品內；請校對旋律聲部、音域或段落。' if limited else str(last_error))


def shared_instrumental_score(document, shared, specs, ranges):
    """Keep the simple export's pitches, strings, frets, attacks and rests."""
    score=deepcopy(shared['original'])
    scale=F(2) if document.get('guitar_half_time',True) else F(1)
    if scale==2:score=half_time(score,half_measure_specs(specs))
    score=normalize_guitar_rhythm(score,document.get('guitar_first_attack_only',True),
                                 half_measure_specs(specs) if scale==2 else specs)
    score.pop('_quantization_omissions',None)
    if scale==2:
        # A half-time bar contains two source bars. Rebuild using absolute time;
        # multiplying its local offsets would put the second half outside a bar.
        score=half_time(score,specs,divisor=F(1,2))
        scale=F(1)
    for index in range(len(score['document']['measures']),len(specs)):
        numerator,denominator=map(int,specs[index]['meter'].split('/'))
        score['document']['measures'].append(dict(id=f'if-empty-{index}',
            timeSignature=dict(numerator=numerator,denominator=denominator),events=[],groups=[]))
    kept_notes=set()
    for bar,spec in zip(score['document']['measures'],specs):
        retained=[];start=F(str(spec['start_beat']))
        for event in bar['events']:
            at=start+F(*event['at'])*scale;end=at+F(*event['duration'])*scale
            for region in ranges:
                a=max(at,F(str(region['start_beat'])));b=min(end,F(str(region['end_beat'])))
                if b<=a:continue
                copied=deepcopy(event);copied['at']=pair(a-start);copied['duration']=pair(b-a)
                copied['id']=f"if-{len(retained)}-{event['id']}"
                for note in copied['notes']:kept_notes.add(note['id']);note.pop('_role',None)
                retained.append(copied)
        bar['events']=retained;bar['groups']=[]
    score['document']['relations']=[r for r in score['document']['relations']
                                   if r['fromNoteId'] in kept_notes and r['toNoteId'] in kept_notes]
    melody_count=sum(row['attack'] and row['role']=='melody' and
                     any(F(str(r['start_beat']))<=F(*row['start'])<F(str(r['end_beat'])) for r in ranges)
                     for row in shared['report']['mapping'])
    return score,melody_count,{}


def label_non_strum(song, timeline, voicings, capo, unit, origin=0):
    """Label final non-strum bars once, plus sustained harmonic changes.

    Only notation is reduced; source notes, harmony and brush marks are intact.
    """
    starts=[F(str(r['start'])) for r in timeline]
    cursor=F(str(origin))
    for bar in song['document']['measures']:
        previous=None
        for event in sorted(bar['events'],key=lambda e:F(*e['at'])):
            if not event['notes']:
                event.pop('chord',None);continue
            at=cursor+F(*event['at'])*unit
            i=bisect_right(starts,at)-1
            row=timeline[i] if i>=0 and at<F(str(timeline[i]['end'])) else None
            if any(m.get('type')=='strum' for m in event.get('marks',[])):
                if row and row['root'] is not None:previous=(row['root'],row['quality'],row['bass'])
                continue
            event.pop('chord',None)
            if not row or row['root'] is None:continue
            key=(row['root'],row['quality'],row['bass'])
            if key==previous:continue
            duration=F(str(row['end']))-F(str(row['start']))
            clear=row.get('manual') or duration>=unit and row.get('confidence',0)>=.6
            same_third=previous and (3 in QUALITIES[key[1]])==(3 in QUALITIES[previous[1]])
            if previous and key[0]==previous[0] and same_third and key[1:]!=previous[1:]:
                clear=row.get('manual') or duration>=2*unit and row.get('confidence',0)>=.7
            if previous is not None and not clear:continue
            positions=voicings.get(i,())
            event['chord']=dict(symbol=row['symbol'],voicingId=f"{NAMES[row['root']]}:{row['quality'] or 'maj'}:capo{capo}:"+'-'.join(f'{st}.{fr}' for st,fr in positions))
            previous=key
        signature=bar['timeSignature']
        cursor+=F(signature['numerator']*4,signature['denominator'])*unit
    return song


def harmony_plan(document):
    """One mode-independent skeleton using explicit user sections."""
    notes=normalize(document);specs=timeline_measures(document)
    unit=F(2) if document.get('guitar_half_time',True) else F(1)
    ranges=instrumental_ranges(document,F(str(specs[-1]['end_beat'])))
    evidence,inferred=harmony_notes(notes,ranges,unit)
    analysis=apply_overrides(analyze(evidence,specs,lookahead=float(unit)),document.get('chord_overrides'))
    timeline=accompaniment_timeline(singing_skeleton(analysis,evidence,minimum=float(unit)*2),document.get('guitar_half_time',True))
    return analysis,timeline,inferred


def _arrange(document, identity='local', shared=None, plan=None):
    notes=normalize(document);specs=timeline_measures(document)
    mode=document.get('guitar_chord_mode','singing')
    if mode not in ('singing','chords'):raise ValueError('未知的和弦模式。')
    unit=F(2) if document.get('guitar_half_time',True) else F(1)
    source_ranges=instrumental_ranges(document,F(str(specs[-1]['end_beat'])))
    analysis,timeline,inferred_bass=deepcopy(plan if plan is not None else harmony_plan(document))
    if not timeline: raise ValueError('來源片段過短，無法建立彈唱伴奏。')
    choices=choose(timeline,simple=True,ranked=True,capo=shared['report']['capo'] if shared else None)
    ranges=source_ranges if mode=='singing' else []
    instrument=None;melody_count=0;last_error=None;register={}
    for _,capo,voicings in choices:
        try:
            instrument,melody_count,register=(shared_instrumental_score(document,shared,specs,ranges) if shared
                                             else instrumental_score(document,notes,specs,ranges,capo)) if ranges else (None,0,{})
            break
        except InstrumentalRangeError as error:last_error=error
    else:raise last_error
    support_notes,hook_count=enrich(instrument,specs,ranges,timeline,voicings,capo,unit) if instrument else (0,0)
    conflicts=[]
    range_starts=[F(str(r['start_beat'])) for r in ranges]
    def instrumental(at):
        index=bisect_right(range_starts,at)-1
        return index>=0 and at<F(str(ranges[index]['end_beat']))
    bars = []; patterns = {}; event_count = note_count = 0
    sections=sorted(document.get('manual_sections') or [],key=lambda s:s['start_beat'])
    automatic=section_patterns(notes,specs,sections,pattern_for)
    requested=document.get('guitar_pattern','auto')
    strum_templates=select_templates(notes,specs,sections,unit,explicit=requested=='strum')
    releases=phrase_releases(notes,specs,sections,unit)
    dynamics=velocity_curve(notes,unit)
    harmony_attacks={}
    for n in notes:
        if n.get('role')!='melody':
            at=F(str(n['start']));harmony_attacks[at]=harmony_attacks.get(at,0)+1
    def strum_template(at,meter):
        section=section_at(sections,at)
        return strum_templates.get((section['kind'] if section else 'unknown',meter))
    def accompaniment(at,meter):
        if mode=='chords':return 'strum'
        if requested!='auto':return requested
        section=section_at(sections,at);kind=section['kind'] if section else 'unknown'
        return automatic.get((kind,meter),'sparse')
    meter_origin=F(0);prior_meter=None
    for bi,spec in enumerate(specs):
        start, end = F(str(spec['start_beat'])), F(str(spec['end_beat']))
        length = end-start; num,den = map(int,spec['meter'].split('/'))
        if length != F(num*4,den): num,den = length.numerator,4*length.denominator
        bar = dict(id=f'sm-{bi}',timeSignature=dict(numerator=num,denominator=den),events=[],groups=[])
        if spec['meter']!=prior_meter:meter_origin=start;prior_meter=spec['meter']
        splits=sorted({start,end,*[F(str(s[k])) for s in sections for k in ('start_beat','end_beat') if start<F(str(s[k]))<end]})
        used_patterns={accompaniment(a,spec['meter']) for a,b in zip(splits,splits[1:]) if not instrumental(a)}
        for pattern in used_patterns:patterns[pattern]=patterns.get(pattern,0)+1
        if any(F(str(r['start_beat']))<end and F(str(r['end_beat']))>start for r in ranges):
            patterns['simple_fingerstyle']=patterns.get('simple_fingerstyle',0)+1
        accents = {F(0)}
        if spec['meter'] in ('3/8','6/8'):
            accents = {F(i,2) for i in range(0,int(length*2),3)}
        elif spec['meter'] == '7/8':
            grouping = spec.get('grouping') or [2,2,3]
            if not isinstance(grouping,list) or sum(grouping)!=7: grouping=[2,2,3]
            cursor = F(0)
            for group in grouping: accents.add(cursor);cursor += F(group,2)
        else:
            accents = {F(i) for i in range(int(length)+1)}
        attacks={at for at in splits[:-1] if accompaniment(at,spec['meter'])!='strum'
                 or at==0 or any(F(str(s['start_beat']))==at for s in sections)}
        for begin,finish in zip(splits,splits[1:]):
            pattern=accompaniment(begin,spec['meter'])
            template=strum_template(begin,spec['meter']) if pattern=='strum' else None
            step=unit/4 if template and template.get('subdivision')==16 else unit/2 if pattern in ('fingerpick','strum') else unit
            if pattern=='bass+chord' and spec['meter'] in ('3/8','6/8'):step=F(3,2)
            at=meter_origin+((begin-meter_origin)//step)*step
            if at<begin:at+=step
            while at<finish:
                template=strum_template(at,spec['meter']) if pattern=='strum' else None
                phase=((at-meter_origin)/unit) % (F(template['slots'],4) if template else F(4))
                breathe=pattern=='strum' and at+unit/2 in releases and phase.denominator!=1
                if not breathe and (template is None or phase*4 in template['hits']):
                    if pattern!='sparse' or at==begin:attacks.add(at)
                at+=step
        # Only source-supported harmony attacks can interrupt a brush template.
        # Other chord labels wait for the next stroke; real silence still splits.
        attacks.update(F(str(r['start'])) for i,r in enumerate(timeline)
                       if start <= F(str(r['start'])) < end and
                       (accompaniment(F(str(r['start'])),spec['meter'])!='strum'
                        or r['root'] is None or i>0 and timeline[i-1]['root'] is None
                        or r.get('manual') or harmony_attacks.get(F(str(r['start'])),0)>=2))
        attacks.update(F(str(r[key])) for r in ranges for key in ('start_beat','end_beat')
                       if start<F(str(r[key]))<end)
        attacks = sorted(attacks)
        ri = next((i for i,r in enumerate(timeline) if F(str(r['end'])) > start),len(timeline)-1)
        last_picked_chord=None
        for ai,at in enumerate(attacks):
            if instrumental(at):continue
            pattern=accompaniment(at,spec['meter'])
            step=unit/2 if pattern in ('fingerpick','strum') else unit
            if pattern=='bass+chord' and spec['meter'] in ('3/8','6/8'):step=F(3,2)
            while ri+1 < len(timeline) and F(str(timeline[ri]['end'])) <= at: ri += 1
            row = timeline[ri]; positions = voicings.get(ri,())
            event_count += 1
            event = dict(id=f'se-{event_count}',at=pair(at-start),
                         duration=pair((attacks[ai+1] if ai+1<len(attacks) else end)-at),notes=[],marks=[])
            if row['root'] is not None:
                selected = positions
                mark = None
                if pattern == 'strum':
                    mark=stroke(strum_template(at,spec['meter']),at,meter_origin,unit,spec['meter'],accents,start)
                    lower,upper={'strong':(95,118),'normal':(75,94),'weak':(45,74)}[mark['strength']]
                    mark['velocity']=max(lower,min(upper,round(mark['velocity']*dynamics.get(int(at//(8*unit)),1))))
                    selected=brush_positions(positions,mark)
                    # String 0 is high E: downstrokes run from low to high.
                    selected=sorted(selected,key=lambda position:position[0],reverse=mark['direction']=='down')
                if pattern == 'fingerpick':
                    selected = picking_notes(positions,int((at-meter_origin)/unit*2))
                elif pattern == 'bass+chord':
                    selected = (positions[-1],) if int((at-start)/step)%2 == 0 else positions[:-1]
                for string,fret in selected:
                    note_count += 1
                    event['notes'].append(dict(id=f'sn-{note_count}',string=string,fret=str(fret),techniques=[]))
                picked_key=(row['root'],row['quality'],row['bass'])
                first_pick=pattern in ('fingerpick','bass+chord') and picked_key!=last_picked_chord
                if len(event['notes'])>1 or first_pick:
                    event['chord'] = dict(symbol=row['symbol'],voicingId=f"{NAMES[row['root']]}:{row['quality'] or 'maj'}:capo{capo}:"+'-'.join(f'{s}.{f}' for s,f in positions))
                last_picked_chord=picked_key if pattern in ('fingerpick','bass+chord') else None
                if pattern == 'strum':
                    event['marks'] = [dict(id=f'smk-{event_count}',type='strum',**mark)]
            else:
                last_picked_chord=None
                event['rhythmOnly'] = True
            if (bar['events'] and not event['notes'] and not bar['events'][-1]['notes']
                and F(*bar['events'][-1]['at'])+F(*bar['events'][-1]['duration'])==F(*event['at'])):
                previous=bar['events'][-1]
                previous['duration']=pair(F(*previous['duration'])+F(*event['duration']))
                continue
            bar['events'].append(event)
        if not ranges and (not bar['events'] or F(*bar['events'][0]['at'])>0):
            gap=F(*bar['events'][0]['at']) if bar['events'] else length
            bar['events'].insert(0,dict(id=f'sr-{bi}',at=pair(F(0)),duration=pair(gap),notes=[],marks=[],rhythmOnly=True))
        if ranges:
            for event in instrument['document']['measures'][bi]['events'] if instrument else []:
                event=deepcopy(event);at=start+F(*event['at'])
                row_index=next((i for i,r in enumerate(timeline) if F(str(r['start']))<=at<F(str(r['end']))),None)
                if row_index is not None and timeline[row_index]['root'] is not None:
                    row=timeline[row_index];pos=voicings.get(row_index,())
                    tones={(row['root']+k)%12 for k in QUALITIES[row['quality']]}
                    low=[TUNING[n['string']]+int(n['fret'])+capo for n in event['notes']
                         if TUNING[n['string']]+int(n['fret'])+capo<=55]
                    if low and any(p%12 not in tones for p in low) and not row.get('manual'):
                        conflicts.append(dict(start_beat=float(at),symbol=row['symbol'],bass_pitches=low))
                    elif len(event['notes'])>1:
                        event['chord']=dict(symbol=row['symbol'],voicingId=f"{NAMES[row['root']]}:{row['quality'] or 'maj'}:capo{capo}:"+'-'.join(f'{s}.{f}' for s,f in pos))
                bar['events'].append(event)
            # Keep rests explicit, including empty instrumental sections and
            # partial-bar switches, without inventing accompaniment attacks.
            merged=[];cursor=F(0)
            for event in sorted(bar['events'],key=lambda e:F(*e['at'])):
                at=F(*event['at'])
                if at>cursor:merged.append(dict(id=f'ir-{bi}-{len(merged)}',at=pair(cursor),duration=pair(at-cursor),notes=[],marks=[],rhythmOnly=True))
                merged.append(event);cursor=at+F(*event['duration'])
            if cursor<length:merged.append(dict(id=f'ir-{bi}-{len(merged)}',at=pair(cursor),duration=pair(length-cursor),notes=[],marks=[],rhythmOnly=True))
            bar['events']=merged
        bars.append(bar)
    song = dict(id=f'{mode}-{identity}',name=document['name'],arrangementName=document.get('arrangementName',document['name']),
                artist=document.get('artist',''),album=document.get('album',''),tempo=document['settings']['bpm'],capo=capo,
                beatsPerMeasure=bars[0]['timeSignature']['numerator'],meter=specs[0]['meter'],tuning='standard',
                source='OpenGuitarTAB AI',playStyle='chord',
                document=dict(version=3,measures=bars,relations=instrument['document']['relations'] if instrument else [],layout={}))
    if document.get('guitar_half_time',True):
        specs = half_measure_specs(specs); song = half_time(song,specs)
    if shared is not None and document.get('arpeggios'):
        from .arpeggio import overlay
        song=overlay(song,shared,document)
    if shared is None:song = fill_instrumental_release_gaps(song, ranges, document.get('guitar_half_time',True))
    if mode=='singing':song=label_non_strum(song,timeline,voicings,capo,unit)
    song,_ = complete_first_measure(song,specs)
    song = thirty_second_groups(song)
    validate_canonical(song)
    return dict(song=song,report=dict(score_type='chord',variant=mode,capo=capo,chords=timeline,
                chord_count=sum(r['root'] is not None for r in timeline),
                melody_review=melody_compatibility(timeline,notes,float(unit)),
                uncertain_count=sum(r['root'] is not None and r['confidence']<.6 for r in timeline),
                patterns=patterns,analysis_chord_count=sum(r['root'] is not None for r in analysis),
                section_patterns=[dict(kind=k[0],meter=k[1],pattern=v) for k,v in sorted(automatic.items())],
                strum_templates=[dict(kind=k[0],meter=k[1],template=v['id']) for k,v in sorted(strum_templates.items())],
                capo_candidates=[dict(capo=c,score=round(v,3)) for v,c,_ in choices],
                inferred_instrumental_bass=inferred_bass,instrumental_support_notes=support_notes,
                instrumental_hook_events=hook_count,instrumental_chord_conflicts=conflicts,
                phrase_release_points=[float(at) for at in sorted(releases)],
                instrumental_sections=ranges,instrumental_melody_attacks=melody_count,
                **register,
                algorithm='chroma-prefix/top8-dp/singing-skeleton/manual-sections/section-patterns',key_preserved=True,transpose_semitones=0))
