"""Offline simple fingerstyle arranger and Canonical V3 serializer.

The piano document is read-only. Octave changes, density reduction and release
changes belong to this arrangement, and are recorded separately from the song.
"""
from bisect import bisect_left, bisect_right
from collections import defaultdict
from copy import deepcopy
from fractions import Fraction
from functools import lru_cache
from itertools import combinations, product

from .melody import assign
from .metrical import measures
from .song_metadata import ensure as ensure_song_metadata
from . import left_hand
from .arcs import preserve_arc_format

VERSION = 39
TUNING = (64, 59, 55, 50, 45, 40)  # string 0 is high E


def fraction(value):
    return Fraction(str(value)).limit_denominator(960)


def pair(value):
    return [value.numerator, value.denominator]


def validate_canonical(song):
    """Check our V3 output invariants, not an external formal schema."""
    document = song['document']
    if document.get('version') != 3:
        raise ValueError('吉他文件必須為 Canonical V3。')
    identities, notes = set(), {}
    def identity(item):
        key = item.get('id')
        if not isinstance(key, str) or not key or key in identities:
            raise ValueError('Canonical ID 缺失或重複。')
        identities.add(key)
    def exact(value):
        if not isinstance(value, list) or len(value) != 2 or any(type(x) is not int for x in value) or value[1] <= 0:
            raise ValueError('Canonical 時間必須是精確 fraction。')
        return Fraction(*value)
    identity(song)
    for bar in document['measures']:
        identity(bar)
        meter = bar['timeSignature']
        length = Fraction(meter['numerator']*4, meter['denominator'])
        at_seen, events = set(), set()
        for event in bar['events']:
            identity(event)
            events.add(event['id'])
            at, duration = exact(event['at']), exact(event['duration'])
            if at in at_seen or at < 0 or duration <= 0 or at+duration > length:
                raise ValueError('Canonical 起音重複或事件超出小節。')
            at_seen.add(at)
            for mark in event.get('marks', []):
                if mark.get('type')=='arpeggio' and (mark.get('direction') not in ('up','down')
                        or not 2<=len(event['notes'])<=5
                        or len({n['string'] for n in event['notes']})!=len(event['notes'])):
                    raise ValueError('琶音必須為二至五個不同弦的音符。')
                if mark.get('type')=='pluck':
                    strings=mark.get('strings',[])
                    if (mark.get('fingers')!=[2,3] or len(strings)!=2 or len(set(strings))!=2
                        or any(type(s) is not int or s not in [n['string'] for n in event['notes']] for s in strings)):
                        raise ValueError('雙弦勾撥標記無效。')
                if mark.get('type') == 'strum' and ('strength' in mark or 'velocity' in mark):
                    if (mark.get('direction') not in ('up','down')
                        or mark.get('strength') not in ('strong','normal','weak')
                        or type(mark.get('velocity')) is not int or not 1 <= mark['velocity'] <= 127):
                        raise ValueError('刷弦強弱標記無效。')
            strings = set()
            for note in event['notes']:
                identity(note)
                string, fret = note['string'], note['fret']
                if type(string) is not int or string not in range(6) or string in strings:
                    raise ValueError('Canonical 弦號無效或同弦重複。')
                if not isinstance(fret, str) or not fret.isdecimal() or not 0 <= int(fret) <= 15:
                    raise ValueError('Canonical 品位必須為 0～15 的字串。')
                strings.add(string)
                notes[note['id']] = (string, fret)
        for group in bar['groups']:
            identity(group)
            if not set(group['eventIds']).issubset(events):
                raise ValueError('Canonical 群組引用不存在的事件。')
            if not 0 <= exact(group['startAt']) < exact(group['endExclusive']) <= length:
                raise ValueError('Canonical 群組超出小節。')
            exact(group['duration'])
            for slot in group.get('slots', []):exact(slot)
    for relation in document['relations']:
        identity(relation)
        if relation['type']=='arc':continue
        left, right = relation['fromNoteId'], relation['toNoteId']
        if left not in notes or right not in notes or left == right:
            raise ValueError('Canonical 連結端點無效。')
        if relation['type'] == 'tie' and notes[left] != notes[right]:
            raise ValueError('Canonical 延音不能改變弦品。')
    if any(r['type']=='arc' for r in document['relations']):
        from .arcs import index, target
        arc_notes,arc_events=index(song)
        for relation in document['relations']:
            if relation['type']=='arc':target(relation,arc_notes,arc_events)


@preserve_arc_format
def first_attacks_only(song):
    """Keep the first segment of each tie chain without re-plucking its tail.

    Independent same-pitch attacks and untied chord members remain unchanged.
    Gaps are implicit rests; the first segment's duration is not extended.
    """
    result = deepcopy(song)
    document = result['document']
    continuations = {r['toNoteId'] for r in document['relations'] if r['type'] == 'tie'}
    retained = set()
    for measure in document['measures']:
        events = []
        for event in measure['events']:
            event['notes'] = [n for n in event['notes'] if n['id'] not in continuations]
            retained.update(n['id'] for n in event['notes'])
            if event['notes'] or event.get('rhythmOnly') or event.get('rhythmAnchor'):
                events.append(event)
        measure['events'] = events
        event_ids = {e['id'] for e in events}
        for group in measure['groups']:
            group['eventIds'] = [identity for identity in group['eventIds'] if identity in event_ids]
    document['relations'] = [r for r in document['relations'] if r['type'] != 'tie'
                             and r['fromNoteId'] in retained and r['toNoteId'] in retained]
    return result


@preserve_arc_format
def thirty_second_groups(song):
    """Add the Canonical V3 two-slot subdivision used by the reference test.

    A group is needed for an attack between sixteenth slots, not merely a short
    release or a tied continuation. Its two slots cover one sixteenth cell.
    """
    result = deepcopy(song)
    step = Fraction(1, 8)
    incoming = {r['toNoteId'] for r in result['document']['relations'] if r['type']=='tie'}
    for measure in result['document']['measures']:
        signature = measure['timeSignature']
        length = Fraction(signature['numerator']*4, signature['denominator'])
        groups = measure.setdefault('groups', [])
        candidates = set()
        for event in measure['events']:
            at = Fraction(*event['at'])
            attack = bool(event['notes']) and any(n['id'] not in incoming for n in event['notes'])
            if attack and (at/step).denominator == 1 and (at*4).denominator != 1:
                candidates.add(Fraction(int(at*4), 4))
        occupied = [(Fraction(*g['startAt']), Fraction(*g['endExclusive'])) for g in groups]
        for start in sorted(candidates):
            end = min(start+2*step, length)
            if any(start < b and end > a for a, b in occupied):
                continue
            groups.append(dict(id=f'g32-{measure["id"]}-{start.numerator}-{start.denominator}',
                               type='subdivision', subdivision='thirty-second', beamCount=3,
                               startAt=pair(start), endExclusive=pair(end), duration=pair(step),
                               slots=[pair(x) for x in (start, start+step) if x < end],
                               eventIds=[e['id'] for e in measure['events'] if start <= Fraction(*e['at']) < end]))
        groups.sort(key=lambda g: Fraction(*g['startAt']))
    return result


@preserve_arc_format
def normalize_guitar_rhythm(song, first_only=True, specs=None):
    """Reconstruct logical attacks before making playable 16/32 notation.

    All final boundaries use a 1/8-quarter grid (32nds). Half-grid ambiguities
    prefer sixteenths. Release cuts in another voice never define a new attack.
    With ties disabled, write an attack chord until the next real attack, rather
    than inheriting the first tiny fragment made by the piano serializer.
    """
    step = Fraction(1,8)
    def snap(value):
        lower = (value//step)*step
        choices = (lower, lower+step)
        return min(choices,key=lambda x:(abs(x-value),(x*4).denominator!=1,x))

    result = deepcopy(song)
    segments, timeline, cursor, previous_meter = {}, [], Fraction(0), None
    for measure in song['document']['measures']:
        signature = measure['timeSignature']
        meter = f"{signature['numerator']}/{signature['denominator']}"
        if meter != previous_meter:
            point = snap(cursor)
            if timeline and fraction(timeline[-1]['start_beat']) == point:
                timeline[-1]['meter'] = meter
            else:
                timeline.append(dict(start_beat=float(point),meter=meter))
            previous_meter = meter
        for event in measure['events']:
            start = cursor+Fraction(*event['at'])
            end = start+Fraction(*event['duration'])
            for note in event['notes']:
                segments[note['id']] = dict(start=start,end=end,note=note,marks=event.get('marks',[]))
        cursor += Fraction(signature['numerator']*4,signature['denominator'])
    next_note = {r['fromNoteId']:r['toNoteId'] for r in song['document']['relations'] if r['type']=='tie'}
    incoming = set(next_note.values())
    notes = []
    for identity, segment in segments.items():
        if identity in incoming:
            continue
        tail, visited = identity, {identity}
        while tail in next_note:
            tail = next_note[tail]
            if tail in visited or tail not in segments:
                raise ValueError('吉他延音鏈無效。')
            visited.add(tail)
        notes.append(dict(id=identity,role=segment['note'].get('_role','melody'),source_start=segment['start'],start=segment['start'],
                          end=segments[tail]['end'],note=deepcopy(segment['note']),marks=deepcopy(segment['marks'])))
    if not notes:
        raise ValueError('沒有可用的吉他起音。')
    # Very close independent attacks may land on the same slot. Keep both, in
    # their original order, instead of silently discarding a melody note.
    by_start = defaultdict(list)
    for note in notes:
        by_start[note['start']].append(note)
    attacks = {}
    omissions=[]
    for original, group in sorted(by_start.items()):
        start = snap(original)
        # Never push later attacks to make room for rounding collisions.
        existing = attacks.get(start, [])
        if {n['note']['string'] for n in existing} & {n['note']['string'] for n in group}:
            earlier = start-step
            if earlier >= 0 and earlier not in attacks and all(abs(n['source_start']-earlier)<=step/2 for n in existing):
                attacks[earlier]=attacks.pop(start)
                for n in existing:n['start']=earlier
            else:
                # Optional inner voices may be thinned, but two real melody
                # attacks are never silently merged or pushed out of time.
                for old in list(existing):
                    new=next((n for n in group if n['note']['string']==old['note']['string']),None)
                    if new is None:continue
                    rank=lambda n:({'melody':3,'bass':2}.get(n['role'],1),n['source_start']==start)
                    if old['role']==new['role']=='melody':
                        raise ValueError(f'第 {float(start):g} 拍附近有同弦旋律起音無法放進三十二分格；請調整該處或關閉 BPM ÷2。')
                    victim=new if rank(old)>=rank(new) else old
                    omissions.append(victim['id']);victim['_omit']=True
                    if victim is new:group.remove(new)
                    else:existing.remove(old)
                if not group:continue
        for note in group:
            note['start'] = start
            note['end'] = max(start+step,snap(note['end']))
        attacks.setdefault(start, []).extend(group)
    notes[:]=[n for n in notes if not n.get('_omit')]
    for n in notes:
        if n['end'] not in attacks and (n['end']*4).denominator != 1:
            release=Fraction(round(n['end']*4),4)
            if release<=n['start']:release=(n['end']//Fraction(1,4)+1)*Fraction(1,4)
            n['end']=release
    extent = max(n['end'] for n in notes)
    specs = measures(timeline, float(extent)) if specs is None else extend_measures(specs, extent)
    bars = []
    for index,spec in enumerate(specs):
        num,den=map(int,spec['meter'].split('/'))
        length=fraction(spec['end_beat'])-fraction(spec['start_beat'])
        if length != Fraction(num*4,den):
            num,den=length.numerator,4*length.denominator
        bars.append(dict(id=f'gm-{index+1:04}',timeSignature=dict(numerator=num,denominator=den),events=[],groups=[]))
    relations, previous, event_index = [], {}, 0
    starts = sorted(attacks)
    if first_only:
        # Repeated plucks on the same string cannot overlap. Individual
        # releases are then represented by the single untied chord duration.
        for string in range(6):
            voice=sorted((n for n in notes if n['note']['string']==string),key=lambda n:n['start'])
            for left,right in zip(voice,voice[1:]):left['end']=min(left['end'],right['start'])
        for attack_index, start in enumerate(starts):
            bar_index=next(i for i,spec in enumerate(specs) if fraction(spec['start_beat'])<=start<fraction(spec['end_beat']))
            group=attacks[start]
            bar_end=fraction(specs[bar_index]['end_beat'])
            # Canonical V3 has one duration per chord, not per note. Without
            # ties, retain every attack in one chord and end its notation at
            # the next attack/bar line (or the longest natural release).
            end=min(bar_end, max(n['end'] for n in group),
                    starts[attack_index+1] if attack_index+1<len(starts) else bar_end)
            marks=[]
            for n in group:
                for mark in n['marks']:
                    if mark not in marks:marks.append(deepcopy(mark))
            event_index+=1
            bars[bar_index]['events'].append(dict(id=f'ge-{event_index:06}',at=pair(start-fraction(specs[bar_index]['start_beat'])),
                duration=pair(end-start),notes=[deepcopy(n['note']) for n in group],marks=marks))
    else:
        cuts = {x for n in notes for x in (n['start'],n['end'])}
        cuts.update(fraction(spec[key]) for spec in specs for key in ('start_beat','end_beat'))
        cuts = sorted(cuts)
        # Release quantization may slightly overlap successive attacks on the
        # same string. End the preceding voice at the following attack.
        for string in range(6):
            voice=sorted((n for n in notes if n['note']['string']==string),key=lambda n:n['start'])
            for a,b in zip(voice,voice[1:]):
                a['end']=min(a['end'],b['start'])
        pieces = defaultdict(int)
        for start,end in zip(cuts,cuts[1:]):
            active = [n for n in notes if n['start'] <= start < n['end']]
            if not active:
                previous={}
                continue
            bar_index=next(i for i,spec in enumerate(specs) if fraction(spec['start_beat']) <= start < fraction(spec['end_beat']))
            current, event_notes = {}, []
            for n in active:
                note=deepcopy(n['note']);pieces[n['id']]+=1
                if pieces[n['id']]>1:
                    note['id']=f'gn-{n["id"]}-{pieces[n["id"]]}'
                if n['id'] in previous:
                    relations.append(dict(id=f'gr-{len(relations)+1:06}',type='tie',fromNoteId=previous[n['id']],toNoteId=note['id']))
                current[n['id']]=note['id'];event_notes.append(note)
            event_index+=1
            bars[bar_index]['events'].append(dict(id=f'ge-{event_index:06}',at=pair(start-fraction(specs[bar_index]['start_beat'])),
                duration=pair(end-start),notes=event_notes,marks=deepcopy(next((n['marks'] for n in active if n['start']==start),[]))))
            previous=current
    retained={n['id'] for m in bars for e in m['events'] for n in e['notes']}
    relations.extend(deepcopy(r) for r in song['document']['relations'] if r['type']!='tie'
                     and r['fromNoteId'] in retained and r['toNoteId'] in retained)
    result['document'].update(measures=bars,relations=relations,layout={})
    for bar in bars:
        onsets=[Fraction(*event['at']) for event in bar['events']]
        if len(onsets)!=len(set(onsets)):
            raise ValueError('同一小節同一拍點存在重複事件，已停止匯出。')
        for event in bar['events']:
            for note in event['notes']:note.pop('_role',None)
    result['_quantization_omissions']=omissions
    incoming = {r['toNoteId'] for r in relations if r['type'] == 'tie'}
    actual_attacks = {n['id'] for m in bars for e in m['events'] for n in e['notes'] if n['id'] not in incoming}
    if not {n['id'] for n in notes}.issubset(actual_attacks):
        raise ValueError('吉他節奏簡化遺漏起音，已停止匯出。')
    signature=bars[0]['timeSignature']
    result.update(beatsPerMeasure=signature['numerator'],meter=f"{signature['numerator']}/{signature['denominator']}")
    return result


@preserve_arc_format
def half_time(song, specs=None, *, divisor=2):
    """Rebar our V3 export at half the beat count and tempo, keeping seconds.

    Rebuilding bars matters: halving local offsets inside the old bars would
    introduce rests and change timing. Existing attacks and ties remain distinct.
    """
    result = deepcopy(song)
    timeline, events, cursor = [], [], Fraction(0)
    previous_meter = None
    for measure in song['document']['measures']:
        signature = measure['timeSignature']
        current_meter = f"{signature['numerator']}/{signature['denominator']}"
        if current_meter != previous_meter:
            timeline.append(dict(start_beat=float(cursor/divisor),meter=current_meter))
            previous_meter = current_meter
        for event in measure['events']:
            start = (cursor+Fraction(*event['at']))/divisor
            events.append((start,start+Fraction(*event['duration'])/divisor,event))
        cursor += Fraction(signature['numerator']*4,signature['denominator'])
    if not events:
        raise ValueError('沒有可用的吉他音符。')
    extent = max(end for _, end, _ in events)
    specs = measures(timeline, float(extent)) if specs is None else extend_measures(specs, extent)
    bars = []
    for i,spec in enumerate(specs):
        num,den=map(int,spec['meter'].split('/'))
        length=fraction(spec['end_beat'])-fraction(spec['start_beat'])
        if length != Fraction(num*4,den):
            num,den=length.numerator,4*length.denominator
        bars.append(dict(id=f'hm-{i+1:04}',timeSignature=dict(numerator=num,denominator=den),events=[],groups=[]))
    references, new_ties = {}, []
    bar_index = event_index = note_index = 0
    for start,end,event in events:
        # Our arranger emits no tuplets/groups or layout references; all note
        # techniques and event marks still survive this change in notation.
        prior = {}
        while start < end:
            while bar_index+1 < len(specs) and start >= fraction(specs[bar_index]['end_beat']):
                bar_index += 1
            stop = min(end,fraction(specs[bar_index]['end_beat']))
            fragment = deepcopy(event)
            event_index += 1
            fragment.update(id=f'he-{event_index:06}',at=pair(start-fraction(specs[bar_index]['start_beat'])),duration=pair(stop-start))
            if prior:
                fragment['marks']=[]
            current = {}
            for note in fragment['notes']:
                original_id = note['id']
                note_index += 1
                note['id']=f'hn-{note_index:06}'
                refs=references.setdefault(original_id,[note['id'],note['id']])
                refs[1]=note['id']
                if original_id in prior:
                    new_ties.append(dict(id=f'hr-{len(new_ties)+1:06}',type='tie',fromNoteId=prior[original_id],toNoteId=note['id']))
                current[original_id]=note['id']
            bars[bar_index]['events'].append(fragment)
            prior=current
            start=stop
    for old in song['document']['relations']:
        relation=deepcopy(old)
        relation.update(id=f'hr-{len(new_ties)+1:06}',fromNoteId=references[old['fromNoteId']][1],toNoteId=references[old['toNoteId']][0])
        new_ties.append(relation)
    tempo=Fraction(str(song['tempo']))/divisor
    result['tempo']=int(tempo) if tempo.denominator==1 else float(tempo)
    result['document'].update(measures=bars,relations=new_ties)
    first=bars[0]['timeSignature']
    result.update(beatsPerMeasure=first['numerator'],meter=f"{first['numerator']}/{first['denominator']}")
    return result


def position_cost(positions):
    frets = [f for _, f in positions if f]
    return (max(frets, default=0) * .8 + sum(frets) * .18
            + (max(frets)-min(frets) if frets else 0) * .7
            - sum(f == 0 for _, f in positions) * .3)


@lru_cache(maxsize=8192)
def fingerings(pitches, capo, physical_limit=None):
    maximum = 15 if physical_limit is None else min(15, physical_limit-capo)
    options = [tuple((s, p-base-capo) for s, base in enumerate(TUNING)
                     if 0 <= p-base-capo <= maximum) for p in pitches]
    legal = []
    for positions in product(*options):
        if len({s for s, _ in positions}) != len(positions):
            continue
        frets = [f for _, f in positions if f]
        # Three or fewer notes do not require a barre; keep the reach conservative.
        if frets and max(frets)-min(frets) > 4:
            continue
        legal.append(positions)
    return tuple(sorted(legal, key=lambda x: (position_cost(x), x)))


def normalize(document):
    notes = deepcopy([n for n in document.get('quantized_notes', [])
                      if n.get('enabled', True) and not n.get('deleted', False)])
    if not notes:
        raise ValueError('沒有可匯出的音符，請先完成轉譜並儲存。')
    for n in notes:
        n['start'] = fraction(n['score_start'])
        n['end'] = fraction(n.get('original_score_end', n['score_end']))
        n['source_pitch'] = n['pitch']
        n.setdefault('velocity',80)
        if n['end'] <= n['start']:
            raise ValueError('音符音長無效，請重新儲存。')
    # Same final voice assignment as the roll, including migration of old files.
    assign(notes, document.get('role_edits'))
    from .arpeggio import tag
    tag(notes,document.get('arpeggios'))
    notes.sort(key=lambda n: (n['start'], n['pitch'], n['id']))
    return notes


def extend_measures(specs, end):
    """Keep all existing boundaries; cover a tail moved by 32nd quantization."""
    result = deepcopy(specs)
    num, den = map(int, result[-1]['meter'].split('/'))
    length = Fraction(num * 4, den)
    while fraction(result[-1]['end_beat']) < fraction(end):
        start = fraction(result[-1]['end_beat'])
        result.append(dict(number=result[-1].get('number', len(result)) + 1,
                           start_beat=float(start), end_beat=float(start + length),
                           meter=result[-1]['meter'], pickup=False, partial=False))
    return result


def timeline_measures(document):
    """The applied piano-roll bars are the source of truth for JSON export."""
    saved = document.get('measures')
    if saved is None:
        settings = document['settings']
        saved = measures(settings.get('meter_map') or [dict(start_beat=0, meter=settings['meter'])],
                         max((n.get('original_score_end', n['score_end']) for n in document['quantized_notes']), default=4))
    if not isinstance(saved, list) or not 1 <= len(saved) <= 10000:
        raise ValueError('時間圖小節資料無效，請先套用修改。')
    prior = Fraction(0)
    meters = {'2/4','3/4','4/4','5/4','7/4','3/8','4/8','5/8','6/8','7/8'}
    for row in saved:
        if not isinstance(row, dict) or row.get('meter') not in meters:
            raise ValueError('時間圖小節拍號無效。')
        values = [row.get('start_beat'), row.get('end_beat')]
        if any(type(v) not in (int, float) or not 0 <= v <= 4000 for v in values):
            raise ValueError('時間圖小節位置無效。')
        start, end = map(fraction, values)
        if start != prior or end <= start:
            raise ValueError('時間圖小節必須連續且依時間排列。')
        prior = end
    return deepcopy(saved)


def half_measure_specs(specs):
    """Merge pairs of complete bars; retain pickups and exact meter-change times."""
    result, index = [], 0
    while index < len(specs):
        row = specs[index]
        num, den = map(int, row['meter'].split('/'))
        length = Fraction(num * 4, den)
        full = fraction(row['end_beat']) - fraction(row['start_beat']) == length
        count = 1
        if full and not row.get('pickup') and index + 1 < len(specs):
            following = specs[index + 1]
            if (following['meter'] == row['meter'] and not following.get('pickup')
                    and fraction(following['start_beat']) == fraction(row['end_beat'])
                    and fraction(following['end_beat']) - fraction(following['start_beat']) == length):
                count = 2
        start = fraction(row['start_beat']) / 2
        end = fraction(specs[index + count - 1]['end_beat']) / 2
        # An odd final complete bar has trailing rest, rather than an invented 2/4.
        if index + count == len(specs) and full and not row.get('pickup'):
            end = start + length
        result.append({**row, 'start_beat': float(start), 'end_beat': float(end),
                       'partial': end - start != length})
        index += count
    return result


@preserve_arc_format
def trim_empty_pickups(song, specs):
    """Remove only consecutive, completely silent pickup bars at the start."""
    bars = song['document']['measures']
    count, removed = 0, Fraction(0)
    for bar, spec in zip(bars, specs):
        if not spec.get('pickup') or any(event['notes'] for event in bar['events']):
            break
        signature = bar['timeSignature']
        removed += Fraction(signature['numerator'] * 4, signature['denominator'])
        count += 1
    if not count:
        return song, 0, Fraction(0)
    result = deepcopy(song)
    result['document']['measures'] = result['document']['measures'][count:]
    if not result['document']['measures']:
        raise ValueError('移除空白弱起後沒有可匯出的小節。')
    first = result['document']['measures'][0]['timeSignature']
    result.update(beatsPerMeasure=first['numerator'], meter=f"{first['numerator']}/{first['denominator']}")
    return result, count, removed


@preserve_arc_format
def complete_first_measure(song, specs):
    """Notate a sounding pickup at the end of a full bar, with leading rests.

    Internal attack intervals and all later bar boundaries remain unchanged.
    Apply after half-time and removal of silent pickups, so the rest is computed
    in the final beat unit rather than doubled or halved a second time.
    """
    result = deepcopy(song)
    first = result['document']['measures'][0]
    num, den = map(int, specs[0]['meter'].split('/'))
    nominal = Fraction(num * 4, den)
    signature = first['timeSignature']
    actual = Fraction(signature['numerator'] * 4, signature['denominator'])
    padding = max(Fraction(0), nominal - actual)
    if padding:
        first['timeSignature'] = dict(numerator=num, denominator=den)
        for event in first['events']:
            event['at'] = pair(Fraction(*event['at']) + padding)
        for group in first['groups']:
            for key in ('startAt', 'endExclusive'):
                group[key] = pair(Fraction(*group[key]) + padding)
            group['slots'] = [pair(Fraction(*slot) + padding) for slot in group.get('slots', [])]
    # Encode the silence as well as the signature: the full bar can be inspected
    # from event coverage, rather than only from the last sounding note.
    for bar in result['document']['measures']:
        signature = bar['timeSignature']
        length = Fraction(signature['numerator'] * 4, signature['denominator'])
        cursor, rests = Fraction(0), []
        for event in sorted(bar['events'], key=lambda e: Fraction(*e['at'])):
            start = Fraction(*event['at'])
            end = start + Fraction(*event['duration'])
            if start < 0 or end > length or end <= start:
                raise ValueError('吉他音符超出小節，已停止匯出。')
            if start > cursor:
                rests.append((cursor, start))
            cursor = max(cursor, end)
        if cursor < length:
            rests.append((cursor, length))
        for i, (start, end) in enumerate(rests):
            bar['events'].append(dict(id=f'rest-{bar["id"]}-{i}', at=pair(start),
                                     duration=pair(end-start), notes=[], marks=[], rhythmOnly=True))
        bar['events'].sort(key=lambda e: Fraction(*e['at']))
    signature = first['timeSignature']
    result.update(beatsPerMeasure=signature['numerator'],
                  meter=f"{signature['numerator']}/{signature['denominator']}")
    return result, padding


def select_bass_line(bass, specs, half, mode):
    """Thin a source bass voice without moving or inventing its attacks."""
    final_specs = half_measure_specs(specs) if half and specs else specs
    coordinates = []
    cells = defaultdict(set)
    first = {}
    for note in bass:
        at = note['start']/(2 if half else 1)
        index = next((i for i,s in enumerate(final_specs or [])
                      if fraction(s['start_beat']) <= at < fraction(s['end_beat'])), -1)
        bar = final_specs[index] if index >= 0 else None
        local = at-fraction(bar['start_beat']) if bar else at
        cell = (bar['meter'] if bar else '4/4',local)
        cells[cell].add(index)
        first.setdefault(index,note['id'])
        coordinates.append((at,local,index,cell))
    runs = set()
    for i in range(1,len(bass)-1):
        left,right = bass[i]['pitch']-bass[i-1]['pitch'],bass[i+1]['pitch']-bass[i]['pitch']
        if (0 < abs(left) <= 2 and 0 < abs(right) <= 2 and left*right > 0
                and coordinates[i+1][0]-coordinates[i-1][0] <= 1):
            runs.update((i-1,i,i+1))
    ranked = []
    for i,(note,(at,local,index,cell)) in enumerate(zip(bass,coordinates)):
        onbeat = local.denominator == 1
        duration = (note['end']-note['start'])/(2 if half else 1)
        repeated = len(cells[cell]) >= 2
        stable = sum(bass[j]['pitch']%12 == note['pitch']%12
                     for j in range(max(0,i-4),min(len(bass),i+5))
                     if abs(coordinates[j][0]-at) <= 2) >= 2
        priority = (4 if local == 0 else 3.5 if onbeat else 2.8 if first[index] == note['id']
                    else 2.7 if i in runs else 2.4 if repeated else 2.2 if duration >= .5
                    else 1.8 if stable else 0)
        if priority:
            ranked.append((priority,i,Fraction(1,4) if i in runs else Fraction(1,2)))
        elif mode == 'simple':
            ranked.append((1, i, Fraction(0)))
    if mode == 'simple':
        # Let the fingering path decide which source attacks are affordable.
        # Other on-beat notes are not automatically essential. Protect bar
        # starts and clear bass runs; functional harmony still needs review.
        return {bass[i]['id']:4 if coordinates[i][1] == 0 else min(3, priority)
                for priority,i,_ in ranked}
    selected = []
    for priority,i,spacing in sorted(ranked,key=lambda row:(-row[0],coordinates[row[1]][0])):
        at = coordinates[i][0]
        if priority >= 3.5 or not any(abs(at-coordinates[j][0]) < min(spacing,prior_spacing)
                                     for j,prior_spacing,_ in selected):
            selected.append((i,spacing,priority))
    return {bass[i]['id']:priority for i,_,priority in selected}


def beat_bass_line(notes, specs, half, harmony=None):
    """Plan item 3: exactly one bass attack on every final notated beat.

    Pitch: a source bass attacked at the beat, else one still sounding, else
    the chord bass/root from the shared harmony timeline, else the previous
    bass. Silent beats stay silent. Off-beat source bass attacks are dropped.
    """
    scale = Fraction(2 if half else 1)
    bass = sorted((n for n in notes if n.get('role') == 'bass'), key=lambda n: n['start'])
    starts = [n['start'] for n in bass]
    all_notes = sorted(notes, key=lambda n: n['start'])
    rows = [(Fraction(str(r['start'])), Fraction(str(r['end'])), r) for r in harmony or []]
    result, previous = [], None
    for spec in specs or []:
        t, end = fraction(spec['start_beat']), fraction(spec['end_beat'])
        while t < end:
            nxt = min(t+scale, end)
            busy = any(n['start'] < nxt and n['end'] > t for n in all_notes)
            if not busy:
                t = nxt; continue
            lo, hi = bisect_left(starts, t-Fraction(1,8)), bisect_left(starts, t+scale/4)
            attacked = sorted(bass[lo:hi], key=lambda n: (abs(n['start']-t), n['pitch']))
            sounding = [n for n in bass[max(0, lo-12):lo] if n['start'] < t < n['end']]
            pitch, origin = None, None
            if attacked:
                origin = attacked[0]; pitch = origin['pitch']
            elif sounding:
                origin = min(sounding, key=lambda n: n['pitch']); pitch = origin['pitch']
            else:
                row = next((r for a, b, r in rows if a <= t < b and r['root'] is not None), None)
                if row is not None:
                    pc = row['bass'] if row.get('bass') is not None else row['root']
                    anchor = previous if previous is not None else 45
                    pitch = min((p for p in range(36, 60) if p % 12 == pc), key=lambda p: (abs(p-anchor), p))
                elif previous is not None:
                    pitch = previous
            if pitch is not None:
                if origin is not None and origin['start'] == t:
                    note = deepcopy(origin)
                else:
                    note = dict(id=f'beat-bass-{t.numerator}-{t.denominator}', pitch=pitch,
                                source_pitch=pitch, velocity=origin['velocity'] if origin else 70,
                                role='bass', score_start=float(t))
                    note['_beat_source'] = origin['id'] if origin else 'harmony'
                # Bar starts stay mandatory; other beats are strongly priced, so
                # an unplayable beat can drop instead of forcing a hand jump.
                note.update(start=t, end=nxt, _bass_importance=4 if t == fraction(spec['start_beat']) else 3,
                            _beat_bass=True)
                note['pitch'] = pitch
                result.append(note)
                previous = pitch
            t = nxt
    return result


def skeleton(notes, specs=None, half=False, bass_mode='full', sections=None, harmony=None):
    """Keep melody and a playable bass line, with at most one real guide tone."""
    def low_fret(note):
        return min((note['pitch']+octave-base for octave in range(-48,25,12)
                    for base in TUNING if 0 <= note['pitch']+octave-base <= 15), default=15)
    def source_guide(group):
        # Recognize only qualities supported by notes at this source attack.
        pcs = {n['pitch'] % 12 for n in group}
        patterns = ((0,4,7,10),(0,4,7,11),(0,3,7,10),(0,3,6),
                    (0,4,8),(0,2,7),(0,5,7),(0,4,7),(0,3,7))
        chord = next(((root,p) for p in patterns for root in sorted(pcs)
                      if {(root+x)%12 for x in p}.issubset(pcs)), None)
        if chord is None:return None
        root, pattern = chord
        present = {(n['pitch']-root)%12 for n in group if n['role'] in ('melody','bass')}
        essential = [x for x in pattern if x not in (0,7) and x not in present]
        ceiling = min((n['pitch'] for n in group if n['role']=='melody'),default=108)
        candidates = [n for n in group if n['role']=='accompaniment' and (n['pitch']-root)%12 in essential
                      and (bass_mode!='simple' or n['pitch']<ceiling)]
        if not candidates:return None
        return min(candidates,key=lambda n:(essential.index((n['pitch']-root)%12),low_fret(n) if bass_mode=='simple' else 0,n['pitch']))
    groups = defaultdict(list)
    for n in notes:
        groups[n['start']].append(n)
    chosen = [deepcopy(n) for n in notes if n.get('role') == 'melody']
    bass = [n for n in notes if n.get('role') == 'bass']
    selected_ids = select_bass_line(bass,specs,half,bass_mode)
    beat_mode = bass_mode == 'simple' and harmony is not None
    if beat_mode:
        bass = beat_bass_line(notes, specs, half, harmony)
        selected_ids = {n['id']: 4 for n in bass}
    if bass_mode == 'simple' and not beat_mode:
        # Keep a few alternatives per two final beats, rather than every rapid
        # piano bass attack. The joint DP still decides which one is playable.
        windows = defaultdict(list)
        section_ranges = [(fraction(s['start_beat']),fraction(s['end_beat']),s.get('kind')) for s in sections or []]
        for n in bass:
            section = next((s for s in section_ranges if s[0] <= n['start'] < s[1]), None)
            origin = section[0] if section else Fraction(0)
            # Intro/interlude/outro keep more of the source rhythm.
            width = (2 if half else 1)*(1 if section and section[2] in ('intro','interlude','outro') else 2)
            windows[(origin, (n['start']-origin)//width)].append(n)
        shortlist = set()
        for group in windows.values():
            def rank(n):
                return (-selected_ids.get(n['id'], 0), low_fret(n), n['start'], -n['velocity'])
            shortlist.update(n['id'] for n in sorted(group, key=rank)[:3])
            shortlist.update(n['id'] for n in group if selected_ids.get(n['id'], 0) >= 3.5)
        selected_ids = {key: value for key, value in selected_ids.items() if key in shortlist}
    # True rests include sustained melody, not just the absence of an attack.
    melody_intervals = sorted((n['start'], n['end']) for n in chosen)
    melody_starts, melody_ends = [], []
    for start, end in melody_intervals:
        melody_starts.append(start)
        melody_ends.append(max(end, melody_ends[-1] if melody_ends else end))
    def melody_sounding(start):
        i = bisect_right(melody_starts, start)-1
        return i >= 0 and start < melody_ends[i]
    scale = 2 if half else 1
    bar_starts = {fraction(s['start_beat']) for s in specs or []}
    lead_attacks = sorted(set(melody_starts))
    def harmony_point(start):
        # Sparse structural attacks only, with time for the next melody motion.
        i = bisect_right(lead_attacks, start)
        if i < len(lead_attacks) and lead_attacks[i]-start < scale:
            return False
        return start in bar_starts or start % (scale*2) == 0
    last_guide = None
    for n in bass:
        if n['id'] not in selected_ids:
            continue
        selected = deepcopy(n)
        selected['_bass_importance'] = selected_ids[n['id']]
        length = (2 if bass_mode == 'full' else 1)*(2 if half else 1)
        selected['end'] = min(selected['end'], selected['start']+length)
        chosen.append(selected)
        if bass_mode == 'simple' and (not harmony_point(n['start']) or
                (last_guide is not None and n['start']-last_guide < scale*2)):
            continue
        # Read chord quality only from this source attack. Never add a chord
        # tone which the piano did not play, nor force slash bass to the root.
        group = groups[n['start']]
        candidate = source_guide(group)
        if candidate:
            guide = deepcopy(candidate)
            guide['_guide_tone'] = True
            guide['end'] = min(guide['end'], guide['start']+1)
            chosen.append(guide)
            last_guide = guide['start']
    # Retain one real inner voice at a core attack instead of removing nearly
    # all chord colour. Playability still limits the result to three voices.
    occupied={n['start'] for n in chosen if n['role']=='accompaniment'}
    guide_starts = sorted(occupied)
    core={n['start'] for n in chosen if n['role'] in ('melody','bass')}
    last_fill = None
    for start, group in sorted(groups.items()):
        if start in occupied or (bass_mode != 'simple' and start not in core):continue
        harmonic = None
        if bass_mode == 'simple' and melody_sounding(start):
            if not any(n['role']=='melody' for n in group) or not harmony_point(start):continue
            index = bisect_left(guide_starts,start)
            if any(abs(start-t) < scale*2 for t in guide_starts[max(0,index-1):index+1]):continue
            harmonic = source_guide(group)
            if harmonic is None:continue
        elif bass_mode == 'simple' and any(n['role']=='bass' for n in group):continue
        if bass_mode == 'simple' and last_fill is not None and start-last_fill < (2 if half else 1):
            continue
        top=min((n['pitch'] for n in group if n['role']=='melody'),default=108)
        candidates=[n for n in group if n['role']=='accompaniment' and n['pitch']<top]
        if candidates:
            if bass_mode == 'simple':
                selected = harmonic or min(candidates,key=lambda n:(low_fret(n),-n['velocity'],n['pitch']))
            else:
                selected = max(candidates,key=lambda n:(n['velocity'],min(1,n['end']-n['start']),n['pitch']))
            guide=deepcopy(selected)
            if harmonic:
                guide['_guide_tone'] = True
                guide_starts.insert(index,start)
            guide['end']=min(guide['end'],guide['start']+1)
            if bass_mode == 'simple':
                next_melody = bisect_right(melody_starts, start)
                if next_melody < len(melody_starts):
                    guide['end'] = min(guide['end'], melody_starts[next_melody])
                last_fill = start
            chosen.append(guide)
    chosen.sort(key=lambda n: (n['start'], n['role'] != 'melody', n['id']))
    # Piano pedal overlap is unsuitable for a simple single melody line. Release
    # an earlier melodic attack at the following one, preserving its onset.
    melodic_starts = sorted({n['start'] for n in chosen if n['role'] == 'melody'})
    next_start = dict(zip(melodic_starts, melodic_starts[1:]))
    releases = []
    for n in chosen:
        if n['role'] == 'melody' and n['end'] > next_start.get(n['start'], n['end']):
            releases.append(n['id'])
            n['end'] = next_start[n['start']]
    for role in ('bass', 'accompaniment'):
        role_starts = sorted({n['start'] for n in chosen if n['role'] == role})
        following = dict(zip(role_starts, role_starts[1:]))
        for n in chosen:
            if n['role'] == role:
                n['end'] = min(n['end'], following.get(n['start'], n['end']))
    from .arpeggio import retain
    chosen=retain(chosen,notes)
    return chosen, releases


def fit_register(chosen, capo):
    """Unselected octave option: preserve every retained note's exact pitch."""
    notes, omitted = [], set()
    for original in chosen:
        note = deepcopy(original)
        if not 40+capo <= note['pitch'] <= 79:
            if note['role']=='melody':return None
            omitted.add(note['id'])
            continue
        notes.append(note)
    return notes, [], omitted


def register_phrases(chosen, specs, sections=None):
    """Pitch-independent phrase boundaries; never split to isolate a high note."""
    if not chosen:
        return []
    if sections:
        # Manual sections are indivisible, including rests and long passages.
        automatic = register_phrases(chosen, specs)
        extent = max(n['end'] for n in chosen)
        result, cursor = [], Fraction(0)
        for section in sorted(sections, key=lambda s: s['start_beat']):
            start, end = fraction(section['start_beat']), fraction(section['end_beat'])
            if start >= extent:
                break
            if start > cursor:
                result.extend((max(a,cursor),min(b,start)) for a,b in automatic if max(a,cursor)<min(b,start))
            result.append((start,end))
            cursor = end
        if cursor < extent:
            result.extend((max(a,cursor),b) for a,b in automatic if b>cursor)
        return result
    lead = sorted((n for n in chosen if n['role'] == 'melody'), key=lambda n: n['start'])
    if not lead:
        lead = sorted(chosen, key=lambda n: n['start'])
    bars = {fraction(s['start_beat']) for s in specs}
    boundaries = [Fraction(0)]
    previous = lead[0]
    for note in lead[1:]:
        start = note['start']
        elapsed = start-boundaries[-1]
        gap = start-previous['end']
        # A rest is a natural phrase break. In a continuous line, use a cadence
        # at a bar boundary after at least two bars, or a broad 8-bar block.
        rest = gap >= Fraction(3, 4)
        cadence = (elapsed >= 8 and start in bars and
                   previous['end']-previous['start'] >= 1)
        block = elapsed >= 32 and (start in bars or elapsed >= 36)
        if start > boundaries[-1] and previous['end'] <= start and (rest or cadence or block):
            boundaries.append(start)
        previous = note
    boundaries.append(max(n['end'] for n in chosen))
    return [(a, b) for a, b in zip(boundaries, boundaries[1:]) if b > a]


def repair_bass_locally(bass, melody, capo):
    """Preserve playable bass attacks; repair only invalid pitches, using context."""
    low,high=40+capo,79
    choices=[]
    for note in bass:
        active=[m for m in melody if m['start']<note['end'] and note['start']<m['end']]
        ceiling=min((m['pitch'] for m in active),default=high+1)
        def playable(pitch):
            if not low<=pitch<=high or pitch>=ceiling:return False
            # Check each melody overlap independently; inner voices are optional.
            for m in active:
                if not any(pos[0][0]<pos[1][0] for pos in fingerings((m['pitch'],pitch),capo,15)):
                    return False
            return True
        original=note['pitch']
        if playable(original):
            choices.append([original]);continue
        # Octaves preserve inversion/passing-bass identity. Chord membership
        # alone does not authorize replacing a source bass pitch class.
        allowed={original%12}
        candidates=[pitch for pitch in range(low,min(high,ceiling-1)+1)
                    if pitch%12 in allowed and playable(pitch)]
        choices.append(candidates+[None])
    # Original playable notes remain anchors. Retry at most the immediate
    # neighbor on either side only when a failed attack cannot be repaired alone.
    neighbor_indices=set()
    def select_path(options):
        states={(None,None):(0,[])}
        for i,(note,candidates) in enumerate(zip(bass,options)):
            following={}
            for pitch in candidates:
                for (prior_index,prior_pitch),(cost,path) in states.items():
                    if pitch is None:
                        key=(prior_index,prior_pitch)
                        value=(cost+250*note.get('_bass_importance',3),path+[None])
                    else:
                        original=note['pitch']
                        local=(200 if i in neighbor_indices and pitch!=original else 0)+abs(pitch-original)*3+(60 if pitch%12!=original%12 else 0)
                        if prior_pitch is not None:
                            source_gap=original-bass[prior_index]['pitch']
                            actual_gap=pitch-prior_pitch
                            changed=pitch!=original or prior_pitch!=bass[prior_index]['pitch']
                            if changed and abs(actual_gap)>=12 and abs(actual_gap)>abs(source_gap)+7:
                                continue
                            local+=abs(actual_gap-source_gap)*1.5+max(0,abs(actual_gap)-abs(source_gap))*5
                        key=(i,pitch);value=(cost+local,path+[pitch])
                    if key not in following or value[0]<following[key][0]:following[key]=value
            states=following
        return min(states.values(),key=lambda v:v[0])[1]
    path=select_path(choices)
    failed={i for i,pitch in enumerate(path) if pitch is None}
    for i in failed:
        for j in (i-1,i+1):
            if 0<=j<len(bass) and choices[j]==[bass[j]['pitch']]:
                neighbor_indices.add(j)
    if neighbor_indices:
        expanded=[list(row) for row in choices]
        for j in neighbor_indices:
            note=bass[j]
            active=[m for m in melody if m['start']<note['end'] and note['start']<m['end']]
            for delta in (-12,12):
                pitch=note['pitch']+delta
                if not low<=pitch<=high or any(pitch>=m['pitch'] for m in active):continue
                if all(any(pos[0][0]<pos[1][0] for pos in fingerings((m['pitch'],pitch),capo,15)) for m in active):
                    expanded[j].append(pitch)
        trial=select_path(expanded)
        restored={i for i in failed if trial[i] is not None}
        changed_neighbors={i for i in neighbor_indices if trial[i]!=bass[i]['pitch']}
        if restored and all(trial[i] is not None for i,pitch in enumerate(path) if pitch is not None) and all(any(abs(j-i)==1 for j in restored) for i in changed_neighbors):
            path=trial
        else:neighbor_indices=set()
    for index,(note,pitch) in enumerate(zip(bass,path)):
        if pitch is None:note['discard']=True
        elif pitch!=note['pitch']:
            note['_bass_repair']='neighbor_octave' if index in neighbor_indices else 'octave'
            note['pitch']=pitch
    return bass


def settle_beat_bass(notes, capo):
    """Simple mode: put each per-beat bass in the octave with the lowest thumb fret.

    Strings 4-6 only, below every melody note sounding with it. Open E/A/D win
    automatically. Ties keep the line closest to the previous bass.
    """
    melody = [n for n in notes if n['role'] == 'melody']
    previous = None
    for note in sorted((n for n in notes if n.get('_beat_bass')), key=lambda n: n['start']):
        ceiling = min((m['pitch'] for m in melody if m['start'] < note['end'] and note['start'] < m['end']), default=80)
        options = []
        for pitch in range(40+capo, min(ceiling, 64+capo)):
            if pitch % 12 != note['pitch'] % 12:continue
            frets = [pitch-TUNING[s]-capo for s in (3, 4, 5) if 0 <= pitch-TUNING[s]-capo <= 12]
            if frets:options.append((min(frets), abs(pitch-(previous if previous is not None else note['pitch'])), pitch))
        if options:
            note['pitch'] = min(options)[2]
        previous = note['pitch']


def fit_register_limited(chosen, capo, specs, transpose=0, sections=None, forced_offsets=None, simple=False, melody_pitches=None):
    """One octave offset per melodic phrase, with a hard physical fret ceiling."""
    notes = deepcopy(chosen)
    if melody_pitches is not None:
        # A shared decision contains sounding pitches, including song transpose.
        # Fit the other voices around it; never choose another melody octave.
        for note in notes:
            if note['role']=='melody':
                note['pitch']=melody_pitches[note['id']]-transpose
    phrases = register_phrases(notes, specs, sections)
    groups = [[] for _ in phrases]
    index = 0
    for note in sorted(notes, key=lambda n: n['start']):
        while index+1 < len(phrases) and note['start'] >= phrases[index][1]:
            index += 1
        note['_register_phrase'] = index
        groups[index].append(note)
    low, high = 40+capo, 79  # high E at physical fret 15, regardless of capo
    states = {None: (0, [])}
    for group_index, group in enumerate(groups):
        melodic = [n for n in group if n['role'] == 'melody']
        offsets = [d for d in ((0,) if melody_pitches is not None else (0, -12, -24, -36, -48, -60, -72))
                   if all(low <= n['pitch']+transpose+d <= high for n in melodic)] if melodic else [0]
        if forced_offsets is not None and group_index in forced_offsets:
            offsets = [d for d in offsets if d == forced_offsets[group_index]]
        if not offsets:
            return None
        following = {}
        for offset in offsets:
            # Decide whole-phrase octaves before the expensive voicing search.
            # Prefer the original register unless its mean minimum fret is high.
            minimum_frets = [min(p[0][1] for p in fingerings((n['pitch']+transpose+offset,), capo, 15)) for n in melodic] if simple else []
            high_cost = max(0, sum(minimum_frets)/max(1,len(minimum_frets))-5)*24*len(melodic)
            following[offset] = min(
                (cost + abs(offset)*len(melodic) + high_cost + (abs(offset-prior)*2 if prior is not None else 0), path+[offset])
                for prior, (cost, path) in states.items())
        states = following
    _, offsets = min(states.values())
    adaptations = []
    for i, (group, offset) in enumerate(zip(groups, offsets)):
        melodic = [n for n in group if n['role'] == 'melody']
        for note in group:
            note['pitch'] += transpose+(offset if note['role']!='bass' else 0)
        if offset and melodic:
            adaptations.append(dict(start_beat=float(phrases[i][0]), end_beat=float(phrases[i][1]),
                                    octave_semitones=offset, melody_ids=[n['id'] for n in melodic]))
    bass=sorted((n for n in notes if n['role']=='bass'),key=lambda n:n['start'])
    repair_bass_locally(bass,[n for n in notes if n['role']=='melody'],capo)
    ceilings={n['id']:min((m['pitch'] for m in notes if m['role']=='melody'
                         and m['start']<n['end'] and n['start']<m['end']),default=None)
              for n in notes if n['role']!='melody'}
    def ceiling(note):return ceilings[note['id']]
    # Optional inner voices can follow the melody's register, as a whole phrase.
    for group in groups:
        voice = [n for n in group if n['role']=='accompaniment']
        if not voice:
            continue
        def valid(n,d):
            pitch=n['pitch']+d
            lead=ceiling(n)
            # A melody rest has no upper-voice register to follow. A synthetic
            # high-E ceiling used to raise legal low accompaniment by an octave.
            return low<=pitch<=high and (lead is None or lead-24<=pitch<lead)
        offset=min(range(-48,49,12),key=lambda d:(sum(not valid(n,d) for n in voice),abs(d),d))
        for note in voice:
            if valid(note,offset):note['pitch']+=offset
            else:note['discard']=True
    if simple:
        settle_beat_bass([n for n in notes if not n.get('discard')], capo)
    shifts = [dict(id=n['id'], role=n['role'], before=n['source_pitch']+transpose, after=n['pitch'])
              for n in notes if not n.get('discard') and n['pitch'] != n['source_pitch']+transpose]
    omitted = {n['id'] for n in notes if n.get('discard')}
    return [n for n in notes if not n.get('discard')], shifts, omitted, adaptations


def slices(notes, specs):
    starts, ends = defaultdict(list), defaultdict(list)
    boundaries = {fraction(s[k]) for s in specs for k in ('start_beat', 'end_beat')}
    for n in notes:
        starts[n['start']].append(n)
        ends[n['end']].append(n)
        boundaries.update((n['start'], n['end']))
    points = sorted(boundaries)
    active, result = {}, []
    for start, end in zip(points, points[1:]):
        for n in ends[start]:
            active.pop(n['id'], None)
        for n in starts[start]:
            active[n['id']] = n
        if active:
            result.append((start, end, sorted(active.values(), key=lambda n: (n['role'] != 'melody', n['role'] != 'bass', n['id']))))
    return result


def simple_rhythm_context(notes, half=False, sections=None):
    """Annotate candidates, never pre-delete attacks. Targets use final beats."""
    scale = 2 if half else 1
    lead = sorted({n['start'] for n in notes if n['role'] == 'melody'})
    section_ranges = [(fraction(s['start_beat']),fraction(s['end_beat']),s.get('kind')) for s in sections or []]
    for note in notes:
        start = note['start']
        kind = next((kind for a,b,kind in section_ranges if a <= start < b), None)
        note['_time_scale'] = scale
        note['_bass_interval'] = scale*(1 if kind in ('intro','interlude','outro') else 2)
        # Two adjacent rapid melody attacks already need right-hand headroom.
        left = bisect_left(lead, start-Fraction(scale, 4))
        right = bisect_right(lead, start+Fraction(scale, 4))
        note['_melody_busy'] = right-left >= 2


@lru_cache(maxsize=32768)
def simple_transition(start, rhythm, hand_position, next_position, reset, history):
    """Soft density, right-hand attacks and short out-and-back position shifts."""
    bass_at, attack_at, strings, direction, shift_at = history
    scale, interval, now_strings, importance, extras, busy, inner_only = rhythm
    cost = extras*(18 if busy else 2)
    if importance is not None and bass_at is not None:
        factor = 0 if importance >= 3.5 else .65 if importance >= 2.7 else 1
        cost += 40*max(0, interval-float(start-bass_at))/interval*factor
    if now_strings:
        elapsed = float(start-attack_at)/scale if attack_at is not None else 10
        if elapsed <= .25:
            cost += max(0, len(now_strings)-2)*24
            if strings and len(strings) == len(now_strings) == 1:
                cost += max(0, abs(now_strings[0]-strings[0])-2)*3
        if inner_only:
            cost += 10 if elapsed < 1 else 3
        attack_at, strings = start, now_strings
    delta = next_position-hand_position if None not in (next_position, hand_position) else 0
    shift = abs(delta)
    cost += shift*10 + reset*8
    if shift >= 2:
        sign = 1 if delta > 0 else -1
        if direction == -sign and shift_at is not None and start-shift_at <= scale:
            cost += 24+shift*8
        direction, shift_at = sign, start
    if shift_at is not None and start-shift_at > scale:
        direction, shift_at = 0, None
    if importance is not None:
        bass_at = start
    elif bass_at is not None and start-bass_at >= interval:
        bass_at = None
    if attack_at is not None and start-attack_at > scale*2:
        attack_at, strings = None, ()
    return cost, (bass_at, attack_at, strings, direction, shift_at)


def solve(notes, specs, capo, physical_limit=None, simple=False, beam=64, shape_at=None):
    """Joint voicing/finger DP; melody mandatory, sustained contacts immutable."""
    layers = []
    for start, end, original in slices(notes, specs):
        mandatory = [n for n in original if n['role'] == 'melody' or n.get('_arpeggio_lead')]
        optional = [n for n in original if n not in mandatory]
        rolled=any(n.get('_arpeggio') and n['start']==start for n in original)
        # All same-pitch positions already exist. Price avoidable high frets
        # softly, so a stable high phrase can still beat repeated low shifts.
        low_frets = {n['id']: min((p[0][1] for p in fingerings((n['pitch'],),capo,physical_limit)),default=15)
                     for n in original} if simple else {}
        choices = []
        structural = simple and any(n.get('_guide_tone') for n in optional) and not any(n.get('_melody_busy') for n in original)
        voice_limit = max(len(mandatory), 3 if structural else 2) if simple else 3
        if rolled:voice_limit=5
        for count in range(min(len(optional), voice_limit-len(mandatory))+1):
            for extra in combinations(optional, count):
                active = mandatory + list(extra)
                if rolled and sum(bool(n.get('_arpeggio')) for n in active)<2:continue
                if simple and not rolled and len(active)>2 and len(active)>len(mandatory) and not any(n.get('_guide_tone') for n in active):continue
                active.sort(key=lambda n: (n['role'] != 'melody', n['role'] != 'bass', n['id']))
                kept = {n['id'] for n in active}
                removed = [n for n in optional if n['id'] not in kept and n['start'] == start]
                important = sum(n.get('_bass_importance', 0) for n in removed
                                if n['role'] == 'bass' and n.get('_bass_importance', 0) >= 3.5)
                # Full bass mode preserves optional attacks ahead of ergonomics.
                # Plan 1A: only bar-start bass (>=3.5) outranks ergonomics in
                # both modes; other bass/inner losses are priced, not absolute.
                music = sum(1+(2 if n['role']=='bass' else 0) for n in removed if n.get('_arpeggio')) if rolled else important
                loss = sum(12+n.get('_bass_importance', 1)*3 if n['role'] == 'bass'
                           else 15 if n.get('_guide_tone') else 7 for n in removed)
                shape = shape_at(start) if shape_at else frozenset()
                for pos in fingerings(tuple(n['pitch'] for n in active), capo, physical_limit):
                    mapping = dict(zip((n['id'] for n in active), pos))
                    if any(n['pitch'] >= m['pitch'] or mapping[n['id']][0] <= mapping[m['id']][0]
                           for m in mandatory for n in active if n not in mandatory):
                        continue
                    # Thumb bass stays on strings 4-6 (indices 3-5).
                    if any(n.get('_beat_bass') and mapping[n['id']][0] < 3 for n in active):
                        continue
                    pressed_sf = [(s, f) for s, f in pos if f]
                    # Plan 2: low frets and open strings, inside the 5-fret window.
                    low_position = sum(f*.6 if f else -1.2 for _, f in pos)
                    # Plan 1E: a wide fret span is harder across distant strings.
                    reach = 0
                    if len(pressed_sf) >= 2:
                        fs = [f for _, f in pressed_sf]; ss = [s for s, _ in pressed_sf]
                        if max(fs)-min(fs) >= 3 and max(ss)-min(ss) >= 3:
                            reach = (max(fs)-min(fs)-2)*6
                    # Plan 1C: prefer positions inside the song's chord shape.
                    anchor = -2.5*sum(p in shape for p in pos) if shape else 0
                    if simple and not rolled and len(active)>2 and len(active)>len(mandatory):
                        pressed = [f for _,f in pos if f]
                        if len(pressed)>2 or (pressed and max(pressed)-min(pressed)>3):continue
                        if any(f>5 for n,(_,f) in zip(active,pos) if n['role']!='melody'):continue
                    low_cost = sum(max(0,f-max(5,low_frets[n['id']]))*4
                                   + max(0,f-low_frets[n['id']])*.5
                                   for n,(_,f) in zip(active,pos)) if simple else 0
                    for fingering in left_hand.candidates(pos):
                        local = (fingering[4] + position_cost(pos)*.25 + low_cost
                                 + sum(max(0, f-3)*1.5 + (max(0, f-5)*8 if simple else 0) for n, (_, f) in zip(active, pos) if n['role'] != 'melody')
                                 + max(0, len(active)-2)*10 + low_position + reach + anchor)
                        choices.append((active, mapping, pos, fingering, music, loss, local))
        current = {}
        prior = layers[-1][1] if layers else [((0, 0), {}, (None, (), 0, 0), -1, [], (None, None, (), 0, None), None)]
        gap = float(start-layers[-1][0][1]) if layers else 0
        held = [n for n in original if n['start'] < start]
        attack = any(n['start'] == start for n in original)
        previous_fingers = [{(s, f): i for s, f, i in item[2][1]} for item in prior]
        for active, mapping, pos, fingering, music, loss, local in choices:
            base_hand = left_hand.state(pos, fingering)
            base_fingers = {(s, f): i for s, f, i in base_hand[1]}
            base_key = tuple(mapping.items())
            new = [n for n in active if n['start'] == start]
            bass_priority = max((n.get('_bass_importance', 1) for n in new if n['role'] == 'bass'), default=None)
            rhythm_info = (original[0].get('_time_scale', 1), original[0].get('_bass_interval', 2),
                           tuple(sorted(mapping[n['id']][0] for n in new)), bass_priority,
                           sum(n['role'] != 'melody' for n in new), any(n.get('_melody_busy') for n in original),
                           bool(new) and all(n['role'] == 'accompaniment' for n in new)) if simple else None
            for j, (cost, previous, hand, _, _, history, last_window) in enumerate(prior):
                # A dropped attack cannot reappear as a fake continuation; a
                # sounding note cannot change string, fret or finger mid-hold.
                if any(previous.get(n['id']) != mapping.get(n['id']) for n in held):
                    continue
                current_hand = base_hand if base_hand[0] is not None else (hand[0], *base_hand[1:])
                if any(n['id'] in mapping and previous_fingers[j].get(mapping[n['id']], 0) != base_fingers.get(mapping[n['id']], 0)
                       for n in held):
                    continue
                hand_change = left_hand.transition(hand, current_hand)
                change = hand_change[0]
                if gap >= 1:
                    change *= .25
                rhythm, next_history = simple_transition(start, rhythm_info, hand[0], current_hand[0], hand_change[2], history) if simple else (0, history)
                # Plan 2 priority: consecutive pressed frets must share one
                # 5-fret window (span <= 4); a finger stretch is not a window.
                # Compare with the last pressed frets, so an open string in
                # between does not hide a jump. Window state rides with the path.
                window = 0
                pressed_now = [f for _, f in pos if f]
                next_window = last_window
                if pressed_now:
                    if attack and last_window is not None and start-last_window[2] < 2:
                        union = pressed_now+[last_window[0], last_window[1]]
                        if max(union)-min(union) > 4:
                            window = 30+(max(union)-min(union)-4)*10
                    next_window = (min(pressed_now), max(pressed_now), start)
                total = (cost[0]+music, cost[1]+loss+change+rhythm+window+(local if attack else 0))
                key = (base_key, current_hand, next_history)
                if key not in current or total < current[key][0]:
                    current[key] = (total, mapping, current_hand, j if layers else -1, active, next_history, next_window)
        if not current:
            if simple and beam == 64:
                # Held contacts can defeat a bounded search. Use a wider beam
                # only on failure; never silently lose a melody attack.
                return solve(notes, specs, capo, physical_limit, simple, 512, shape_at)
            return None
        states = sorted(current.values(), key=lambda x: x[0])
        # Keep varied voicings and held contacts within the simple-mode beam.
        # Full mode preserves all held combinations as before.
        counts, compact = defaultdict(int), []
        continuing = {n['id'] for n in original if n['end'] > end}
        for item in states:
            key = (tuple(item[1].items()), tuple((s,f,i) for s,f,i in item[2][1]
                   if (s,f) in {item[1][identity] for identity in continuing if identity in item[1]}))
            if counts[key] < (4 if simple else 2):
                compact.append(item)
                counts[key] += 1
            if simple and beam is not None and len(compact) >= beam:
                break
        layers.append(((start, end), compact))
    if not layers:
        return None
    index, path, hands = 0, [], []
    for (start, end), states in reversed(layers):
        cost, mapping, hand, prior_index, active, *_ = states[index]
        path.append((start, end, active, mapping))
        hands.append(hand)
        index = prior_index
    path.reverse(); hands.reverse()
    # Path-local state supports reporting without mutating input or JSON schema.
    path = [(start, end, [dict(n, _hand_state=hand) for n in active], mapping)
            for (start, end, active, mapping), hand in zip(path, hands)]
    retained = {n['id'] for start, _, active, _ in path for n in active if n['start'] == start}
    omitted = {n['id'] for n in notes}-retained
    return path, layers[-1][1][0][0][1], omitted


def serialize(document, path, specs, capo, identity, fixed=False):
    ensure_song_metadata(document)
    out = []
    for i, spec in enumerate(specs):
        num, den = map(int, spec['meter'].split('/'))
        actual = fraction(spec['end_beat'])-fraction(spec['start_beat'])
        if actual != Fraction(num*4, den):
            # V3 has no measure-length override: encode partial bars with their
            # actual meter, so subsequent attacks retain their absolute times.
            num, den = actual.numerator, 4*actual.denominator
        out.append(dict(id=f'm-{i+1:04}', timeSignature=dict(numerator=num, denominator=den), events=[], groups=[]))
    relations, previous, mapping = [], {}, []
    measure_index = 0
    event_index = note_index = 0
    for start, end, notes, positions in path:
        if not notes:
            previous = {}
            continue
        while measure_index+1 < len(specs) and start >= fraction(specs[measure_index]['end_beat']):
            measure_index += 1
        event_index += 1
        event_notes, current = [], {}
        for n in notes:
            note_index += 1
            nid = f'n-{note_index:06}'
            string, fret = positions[n['id']]
            event_notes.append(dict(id=nid, string=string, fret=str(fret), techniques=[], _role=n['role']))
            if n['id'] in previous and n['start'] < start:
                relations.append(dict(id=f'r-{len(relations)+1:06}', type='tie', fromNoteId=previous[n['id']], toNoteId=nid))
            current[n['id']] = nid
            mapping.append(dict(note_id=nid, source_id=n['id'], role=n['role'], start=pair(start),
                                end=pair(end), pitch=n['pitch'], attack=n['start'] == start))
        out[measure_index]['events'].append(dict(id=f'e-{event_index:06}', at=pair(start-fraction(specs[measure_index]['start_beat'])),
                                               duration=pair(end-start), notes=event_notes, marks=[]))
        accompaniment_chord=next((n['_accompaniment_chord'] for n in notes
                                  if n.get('_accompaniment_chord') and n['start']==start),None)
        if accompaniment_chord and not any(n['role']=='melody' for n in notes):
            out[measure_index]['events'][-1]['chord']=dict(symbol=accompaniment_chord)
        rolled=next((n for n in notes if n.get('_arpeggio') and n['start']==start),None)
        if rolled:
            if not 2<=len(event_notes)<=5:raise ValueError('琶音無法保留至少兩音並分配最多五條不同弦。')
            out[measure_index]['events'][-1]['marks']=[dict(id=f'arp-{event_index:06}',type='arpeggio',direction=rolled['_arpeggio_direction'])]
        previous = current
    song = dict(id=f'guitar-{identity}' + ('-32' if fixed else ''), name=document['name'],
                arrangementName=document['arrangementName'],
                tempo=int(round(document['settings']['bpm'])), capo=capo, beatsPerMeasure=out[0]['timeSignature']['numerator'],
                meter=f"{out[0]['timeSignature']['numerator']}/{out[0]['timeSignature']['denominator']}",
                tuning='standard', source='OpenGuitarTAB AI', playStyle='fingerstyle',
                artist=document.get('artist', ''), album=document.get('album', ''),
                document=dict(version=3, measures=out, relations=relations, layout={}))
    return song, mapping


def melody_fret_means(path):
    """One vote per melody attack ID; ties and duration do not add votes."""
    attacks = {}
    for start, _, active, positions in path:
        for note in active:
            if note['role'] == 'melody' and note['start'] == start and note['id'] in positions:
                attacks.setdefault(note['id'], (note.get('_register_phrase', 0), positions[note['id']][1]))
    groups = defaultdict(list)
    for group, fret in attacks.values():
        groups[group].append(fret)
    return {group: sum(frets)/len(frets) for group, frets in groups.items()}


def prefer_low_melody(chosen, specs, capo, transpose, sections, fitted, solution, simple=False):
    """Try one whole-section octave drop when actual mean relative fret exceeds 5."""
    path, _, _ = solution
    before = melody_fret_means(path)
    offsets = {}
    leads = defaultdict(list)
    for note in fitted[0]:
        if note['role'] == 'melody':
            group = note['_register_phrase']
            leads[group].append(note)
            offsets[group] = note['pitch']-note['source_pitch']-transpose
    proposals = {group: offsets[group]-12 for group, mean in before.items()
                 if mean > 5 and all(n['pitch']-12 >= 40+capo for n in leads[group])}
    accepted = {}
    bass_conflicts = set()
    phrases = register_phrases(chosen,specs,sections)
    # Retry only affected sections; no global bass-loss veto.
    for _ in range(3):
        if not proposals:
            break
        trial = fit_register_limited(chosen, capo, specs, transpose, sections, {**offsets, **proposals})
        if trial is None:
            break
        solved = solve(trial[0], specs, capo, 15, simple)
        if solved is None:
            break
        after = melody_fret_means(solved[0])
        improved = {group: offset for group, offset in proposals.items()
                    if after.get(group, float('inf')) < before[group]}
        baseline_bass={n['id']:n for n in fitted[0] if n['role']=='bass' and n['id'] not in solution[2]}
        retained_bass={n['id'] for n in trial[0] if n['role']=='bass' and n['id'] not in solved[2]}
        blocked=set()
        for group in proposals:
            start,end=phrases[group]
            related={key for key,n in baseline_bass.items() if n['start']<end and n['end']>start}
            # Original bass conflicts trigger local repair, not a register veto.
            # Revert only when no bass voice can be placed in this entire section.
            if related and not related & retained_bass:blocked.add(group)
        bass_conflicts.update(blocked)
        improved = {group:offset for group,offset in improved.items() if group not in blocked}
        if len(improved) != len(proposals):
            proposals = improved
            continue
        # Keep melody and important bass; simplify optional inner voices first.
        accepted = improved
        fitted, solution = trial, solved
        break
    after = melody_fret_means(solution[0])
    phrases = register_phrases(chosen, specs, sections)
    averages = [dict(start_beat=float(phrases[group][0]), end_beat=float(phrases[group][1]),
                     mean_fret_before=round(mean,3), mean_fret_after=round(after.get(group,mean),3),
                     lowered_octave=group in accepted, kept_for_bass=group in bass_conflicts and group not in accepted)
                for group, mean in sorted(before.items())]
    return fitted, solution, averages


def chord_shapes(harmony, capo, transpose):
    """Plan 1C: chord shape (string, fret) set per time, from the shared harmony."""
    if not harmony:return None
    from .chord_voicing import choose
    rows=[dict(r,root=(r['root']+transpose)%12 if r['root'] is not None else None,
               bass=(r['bass']+transpose)%12 if r.get('bass') is not None else None) for r in harmony]
    try:_,voicings=choose(rows,simple=True,capo=capo)
    except ValueError:return None
    starts=[Fraction(str(r['start'])) for r in rows]
    cache={}
    def lookup(at):
        i=bisect_right(starts,at)-1
        if i not in cache:cache[i]=frozenset(voicings.get(i,()))
        return cache[i]
    return lookup


def lower_positions(path, capo):
    """Plan 2: move each note to the same pitch at a lower fret when legal.

    Hard rules first: every sounding slice keeps a 5-fret window (span <= 4),
    a legal finger assignment, free strings, pitch/string order and thumb
    bass strings. Then lower is better, unless it adds hand travel.
    """
    path = [(a, b, active, dict(mapping)) for a, b, active, mapping in path]
    where = defaultdict(list); info = {}
    for j, (a, _, active, mapping) in enumerate(path):
        for n in active:
            if n['id'] in mapping:
                where[n['id']].append(j); info[n['id']] = n
    def hand(j):
        frets = [f for _, f in path[j][3].values() if f]
        return min(frets) if frets else None
    def travel(js):
        js = sorted({k for j in js for k in (j-1, j, j+1) if 0 <= k < len(path)})
        total, last = 0, None
        for k in js:
            h = hand(k)
            if h is None:continue
            if last is not None and k-last[0] <= 2:total += abs(h-last[1])
            last = (k, h)
        return total
    def legal(j):
        mapping = path[j][3]; notes = [info[i] for i in mapping]
        strings = [s for s, _ in mapping.values()]
        if len(set(strings)) != len(strings):return False
        pressed = [f for _, f in mapping.values() if f]
        if pressed and max(pressed)-min(pressed) > 4:return False
        for x in notes:
            if x.get('_beat_bass') and mapping[x['id']][0] < 3:return False
            for y in notes:
                if x['pitch'] > y['pitch'] and mapping[x['id']][0] >= mapping[y['id']][0]:return False
        return bool(left_hand.candidates(tuple(mapping.values())))
    lowered = []
    for _ in range(3):
        changed = False
        for nid, js in where.items():
            s0, f0 = path[js[0]][3][nid]
            if f0 == 0:continue
            pitch = TUNING[s0]+capo+f0
            options = sorted(((s, pitch-TUNING[s]-capo) for s in range(6)
                              if s != s0 and 0 <= pitch-TUNING[s]-capo < f0), key=lambda x: x[1])
            before = travel(js)
            for s, f in options:
                for j in js:path[j][3][nid] = (s, f)
                if all(legal(j) for j in js) and travel(js) <= before:
                    lowered.append(dict(id=nid, before=[s0, f0], after=[s, f])); changed = True
                    break
                for j in js:path[j][3][nid] = (s0, f0)
        if not changed:break
    return path, lowered


def window_shifts(path):
    """Count real position shifts: consecutive pressed attacks outside one 5-fret window."""
    count, last = 0, None
    for start, _, active, positions in path:
        if not any(n['start'] == start for n in active):continue
        pressed = [f for _, f in positions.values() if f]
        if not pressed:continue
        if last is not None and start-last[2] < 2 and max(pressed+list(last[:2]))-min(pressed+list(last[:2])) > 4:
            count += 1
        last = (min(pressed), max(pressed), start)
    return count


def fingering_metrics(path):
    """Evaluate final attack chords; count each plucked note only once."""
    attacks, chords, spans, movement = {}, [], [], []
    previous = None
    hand_previous = (None, (), 0, 0)
    shifts = resets = retained = 0
    fingers = []
    for start, _, active, positions in path:
        new = [n for n in active if n['start'] == start and n['id'] in positions]
        if not new:
            if not active:previous = None
            continue
        for n in new:attacks.setdefault(n['id'], positions[n['id']][1])
        hand = active[0].get('_hand_state', hand_previous)
        _, shift, reset, _, kept = left_hand.transition(hand_previous, hand)
        shifts += int(shift >= 2)
        resets += reset
        retained += kept
        fingers.append(len({i for _, _, i in hand[1]}))
        hand_previous = hand
        frets = [f for _, f in positions.values()]
        pressed = [f for f in frets if f > 0]
        chords.append(any(f > 5 for f in frets))
        spans.append(max(pressed, default=0)-min(pressed, default=0))
        center = sum(pressed)/len(pressed) if pressed else 0
        if previous is not None:movement.append(abs(center-previous))
        previous = center
    frets = list(attacks.values())
    return dict(window_shifts=window_shifts(path), high_chord_ratio=sum(chords)/max(1,len(chords)),
                high_note_ratio=sum(f>5 for f in frets)/max(1,len(frets)),
                mean_fret=sum(frets)/max(1,len(frets)),
                mean_span=sum(spans)/max(1,len(spans)),
                mean_movement=sum(movement)/max(1,len(movement)),
                max_fret=max(frets,default=0),
                hand_shifts=shifts, shape_resets=resets, retained_fingers=retained,
                mean_finger_count=sum(fingers)/max(1,len(fingers)))


def range_preview(document):
    """Cheap melody range estimate; no arrangement, octave repair or finger DP."""
    lead = [n['pitch'] for n in normalize(document) if n['role'] == 'melody']
    if not lead:
        raise ValueError('找不到可用旋律，請先指定主旋律並儲存。')
    candidates = []
    for capo in range(8):
        frets = [min((pitch-base for base in TUNING if pitch >= base+capo), default=100) for pitch in lead]
        candidates.append(((sum(f > 15 for f in frets), max(frets), sum(frets), capo), capo, max(frets)))
    _, capo, maximum = min(candidates)
    return dict(capo=capo, highest_pitch=max(lead), max_physical_fret=maximum,
                needs_lowering=maximum > 15, estimated=True)


def capo_samples(notes, specs, sections, half):
    """At most four short windows: verse, chorus, highest and busiest melody."""
    width = 4 if half else 2  # about two final bars per window
    starts = [fraction(s['start_beat']) for s in specs]
    bars = [[] for _ in specs]
    for n in notes:
        bars[max(0,bisect_right(starts,n['start'])-1)].append(n)
    difficulty, peaks = [], []
    for group in bars:
        lead = [n for n in group if n['role']=='melody']
        difficulty.append(len(lead)*2+len(group)+sum(abs(a['pitch']-b['pitch']) for a,b in zip(lead,lead[1:])))
        peaks.append(max((n['pitch'] for n in lead),default=0))
    windows = set()
    for kind in ('verse','chorus'):
        candidates = [i for i,a in enumerate(starts) if any(s.get('kind')==kind and
                      fraction(s['start_beat'])<=a<fraction(s['end_beat']) for s in sections or [])]
        if candidates:
            i = max(candidates,key=lambda i:sum(difficulty[i:i+width]))
            windows.add((i,min(len(specs),i+width)))
    for scores in (peaks,difficulty):
        i = max(range(len(specs)),key=lambda i:scores[i])
        a = max(0,min(i-width//2,len(specs)-width))
        windows.add((a,min(len(specs),a+width)))
    # Merge overlapping windows so their difficulty is not counted twice.
    merged=[]
    for a,b in sorted(windows):
        if merged and a<merged[-1][1]:merged[-1]=(merged[-1][0],max(b,merged[-1][1]))
        else:merged.append((a,b))
    samples=[]
    for a,b in merged:
        begin,end=starts[a],fraction(specs[b-1]['end_beat'])
        local=[dict(n,start=max(begin,n['start']),end=min(end,n['end']))
               for n in notes if n['start']<end and n['end']>begin]
        if local:samples.append((local,specs[a:b]))
    return samples


def rank_sample_capos(samples, limited, transpose, sections=None, reuse=False):
    """Run the same bounded hand DP for every capo on the representative windows."""
    results=[]; cached={}
    for capo in range(8):
        important_loss=cost=duration=0
        playable=True
        for local,specs in samples:
            fitted=fit_register_limited(local,capo,specs,transpose,sections,simple=True) if limited else fit_register(local,capo)
            solution=solve(fitted[0],specs,capo,15,True) if fitted else None
            if solution is None:
                playable=False;break
            if reuse:cached[capo]=(fitted,solution)
            omitted=solution[2]|fitted[2]
            important_loss+=sum(n.get('_bass_importance',0) for n in local if n['id'] in omitted and n.get('_bass_importance',0)>=3.5)
            cost+=solution[1]
            duration+=float(fraction(specs[-1]['end_beat'])-fraction(specs[0]['start_beat']))
        rank=(not playable,important_loss,cost/max(1,duration),capo)
        results.append((rank,dict(capo=capo,playable=playable,
                                 priority_loss=important_loss if playable else None,
                                 cost_per_beat=round(cost/max(1,duration),3) if playable else None)))
    results.sort(key=lambda item:item[0])
    return [item[1]['capo'] for item in results],[item[1] for item in results],cached


def arrange(document, identity='local', *, capo=None, transpose=None, melody_pitches=None):
    document = deepcopy(document)
    source = normalize(document)
    bass_mode = document.get('guitar_bass_mode') or 'full'
    if bass_mode not in ('full','simple'):
        raise ValueError('吉他低音編配模式無效。')
    from .singing import harmony_plan
    try:harmony = harmony_plan(document)[1]
    except ValueError:harmony = None
    chosen, releases = skeleton(source, timeline_measures(document), document.get('guitar_half_time', True), bass_mode, document.get('manual_sections'), harmony)
    if bass_mode == 'simple':
        simple_rhythm_context(chosen, document.get('guitar_half_time', True), document.get('manual_sections'))
    if not chosen:
        raise ValueError('找不到可用旋律，請先在時間圖指定主旋律並儲存。')
    # Solve real attacks independently of the visual arc preference.
    # Arc connections are added only after the complete fingering is fixed.
    starts=sorted({n['start'] for n in chosen})
    following=dict(zip(starts,starts[1:]))
    chosen=[dict(n,end=min(n['end'],following.get(n['start'],n['end']))) for n in chosen]
    extent = max(n['end'] for n in chosen)
    specs = extend_measures(timeline_measures(document), extent)
    candidates = []
    limited = document.get('guitar_lower_register') is not False
    samples = capo_samples(chosen,specs,document.get('manual_sections'),document.get('guitar_half_time',True)) if bass_mode=='simple' and capo is None else []
    reuse_samples = len(samples)==1 and len(samples[0][1])==len(specs)
    sample_results=[]
    # Retain the original key if whole-phrase octave moves suffice. Only if no
    # capo/phrase combination fits, try a single downward key shift for all voices.
    required_melody = {n['id'] for n in source if n['role']=='melody'}
    forced_capo=capo
    if forced_capo is not None and forced_capo not in range(8):raise ValueError('Capo 必須為 0–7。')
    if transpose is not None and (transpose not in range(-11,1) or not limited and transpose):raise ValueError('降調設定不一致。')
    for down in [-transpose] if transpose is not None else range(12) if limited else [0]:
        capos = range(8) if forced_capo is None else [forced_capo]
        sampled_solutions={}
        if bass_mode == 'simple' and forced_capo is None:
            capos,sample_results,sampled_solutions = rank_sample_capos(samples,limited,-down,document.get('manual_sections'),reuse_samples)
        for capo_index, capo in enumerate(capos):
            fitted,solution=sampled_solutions.get(capo,(None,None))
            if fitted is None:
                fitted = fit_register_limited(chosen, capo, specs, -down, document.get('manual_sections'), simple=bass_mode == 'simple', melody_pitches=melody_pitches) if limited else fit_register(chosen, capo)
            if fitted is None:
                continue
            if solution is None:
                solution = solve(fitted[0], specs, capo, 15, bass_mode == 'simple', shape_at=chord_shapes(harmony, capo, -down))
            if solution is None:
                continue
            averages=[]
            if limited and bass_mode != 'simple' and melody_pitches is None:
                fitted, solution, averages = prefer_low_melody(
                    chosen, specs, capo, -down, document.get('manual_sections'), fitted, solution, bass_mode == 'simple')
            notes, shifts, register_omissions = fitted[:3]
            adaptations = fitted[3] if limited else []
            path, cost, omitted = solution
            omitted = omitted | register_omissions
            retained = {n['id'] for start,_,active,positions in path for n in active
                        if n['start']==start and n['id'] in positions}
            if not required_melody.issubset(retained):continue
            if melody_pitches is not None and any(n['pitch']!=melody_pitches[n['id']]
                    for n in notes if n['role']=='melody'):
                continue
            metrics=fingering_metrics(path)
            melodic_changes = sum(s['role'] == 'melody' for s in shifts)
            bass_loss=sum(n.get('_bass_importance',1) for n in chosen if n['id'] in omitted and n['role']=='bass')
            important_loss = sum(n.get('_bass_importance', 0) for n in chosen if n['id'] in omitted
                                 and n['role'] == 'bass' and n.get('_bass_importance', 0) >= 3.5)
            rank = (important_loss if bass_mode == 'simple' else bass_loss, cost/max(1,float(extent)),
                    melodic_changes, metrics['mean_fret'], capo)
            candidates.append((rank, capo, notes, shifts, path, omitted, -down, adaptations, averages, metrics))
        if candidates:
            break
    if not candidates:
        if limited:
            raise ValueError('完整樂句的音域無法放進實際第15品內，已停止匯出以保留旋律；請校對聲部，或取消「降調／降八度」。')
        raise ValueError('原音高無法在實際第15品內完成編配；請勾選「降調／降八度」，或校對主旋律。')
    _, capo, notes, shifts, path, omitted, transpose, adaptations, melody_register_averages, metrics = min(candidates, key=lambda x: x[0])
    generated_accompaniment = dict(attacks=0,ranges=[])
    if bass_mode == 'simple':
        from .accompaniment import fill
        notes,path,generated_accompaniment = fill(document,source,notes,path,specs,capo,transpose)
        if generated_accompaniment['attacks']:
            retained = {n['id'] for a,_,active,_ in path for n in active if n['start']==a}
            omitted = {n['id'] for n in chosen if n['id'] not in retained} | omitted
            metrics = fingering_metrics(path)
    path, lowered = lower_positions(path, capo)
    metrics = fingering_metrics(path)
    # One capo and one transposition apply throughout. Octave changes may not
    # change melodic pitch classes; frets must reconstruct the sounding pitch.
    if any((n['pitch']-n['source_pitch']-transpose)%12 for n in notes if n['role']=='melody' and n['id'] not in omitted):
        raise ValueError('旋律調性不一致，已停止匯出。')
    if not limited and any(n['pitch'] != n['source_pitch'] for n in notes):
        raise ValueError('未勾選降調／降八度卻改變音高，已停止匯出。')
    if any(TUNING[string]+capo+fret != n['pitch']
           for _,_,active,positions in path for n in active
           for string,fret in [positions[n['id']]]):
        raise ValueError('Capo 與實際音高不一致，已停止匯出。')
    normal, mapping = serialize(document, path, specs, capo, identity)
    # Reuse the same attack fingerings and capo in the short-duration version.
    attacks = {m['source_id']: m for m in mapping if m['attack']}
    melody_ids = {n['id'] for n in source if n['role'] == 'melody'}
    if not melody_ids.issubset(attacks):
        raise ValueError('吉他編配遺漏主旋律起音，已停止匯出。')
    short = [dict(n, end=n['start']+Fraction(1,8)) for n in notes if n['id'] in attacks]
    short_specs = extend_measures(specs, max(n['end'] for n in short))
    short_path = []
    attack_positions = {}
    for start, _, active, positions in path:
        for n in active:
            if n['start'] == start:
                attack_positions[n['id']] = positions[n['id']]
    for start, end, active in slices(short, short_specs):
        short_path.append((start, end, active, {n['id']: attack_positions[n['id']] for n in active}))
    fixed, _ = serialize(document, short_path, short_specs, capo, identity, True)
    source_bass_ids = {n['id'] for n in source if n['role']=='bass'}
    report = dict(version=VERSION, capo=capo, source_notes=len(source), retained_attacks=len(attacks),
                  capo_sample_results=sample_results,
                  capo_sample_ranges=[dict(start_beat=s[0]['start_beat'],end_beat=s[-1]['end_beat']) for _,s in samples],
                  fingering_metrics=metrics, key_preserved=transpose==0,
                  capo_candidates=[dict(capo=c[1],transpose_semitones=c[6],metrics=c[9],
                                        priority_loss=c[0][0], bass_loss=sum(n.get('_bass_importance',1) for n in chosen if n['id'] in c[5] and n['role']=='bass')) for c in candidates],
                  bass_mode=bass_mode, bass_source=sum(n['role']=='bass' for n in source),
                  bass_selected=sum(n['role']=='bass' for n in chosen),
                  bass_retained=sum(m['role']=='bass' and m['source_id'] in source_bass_ids for m in attacks.values()),
                  generated_accompaniment=generated_accompaniment, lowered_positions=lowered,
                  beat_bass=sum(1 for n in chosen if n.get('_beat_bass')),
                  lower_register=bool(limited), transpose_semitones=transpose, register_phrases=adaptations,
                  bass_local_repairs=[dict(id=n['id'],before=n['source_pitch']+transpose,after=n['pitch'],
                                         kind=n['_bass_repair']) for n in notes if n.get('_bass_repair') and n['id'] not in omitted],
                  melody_mean_fret_threshold=5, melody_register_averages=melody_register_averages,
                  max_physical_fret=max((capo+fret for *_, positions in path for _, fret in positions.values()), default=capo),
                  melody_source=sum(n['role']=='melody' for n in source),
                  melody_retained=len(melody_ids & attacks.keys()), octave_changes=shifts,
                  manual_melody_count=sum(n['role']=='melody' and n['id'] in (document.get('role_edits') or {}) for n in source),
                  shortened_melody_ids=releases, omitted_for_fingering=sorted(omitted),
                  partial_measure_count=sum(fraction(s['end_beat'])-fraction(s['start_beat']) != Fraction(int(s['meter'].split('/')[0])*4, int(s['meter'].split('/')[1])) for s in specs),
                  mapping=mapping)
    return dict(original=normal, fixed32=fixed, measures=specs, fixed_measures=short_specs, report=report)
