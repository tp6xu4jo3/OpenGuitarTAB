"""Small deterministic rhythm library; source accompaniment votes once per section.

Slots are quarter-beat subdivisions, in final notation coordinates. Missing
hits mean a skipped stroke, not a forced choke of the previous guitar sound.
"""
import json
from bisect import bisect_right
from collections import defaultdict
from fractions import Fraction as F
from pathlib import Path

LIBRARY = json.loads(Path(__file__).with_name('strum_patterns.json').read_text(encoding='utf-8'))
TEMPLATES = LIBRARY['templates']
PICKING_TEMPLATES = LIBRARY['fingerpicking']
LEVELS = {'strong': 104, 'normal': 84, 'weak': 64}


def select_templates(notes, specs, sections, unit, explicit=False):
    evidence = defaultdict(lambda: defaultdict(float))
    bass_evidence = defaultdict(lambda: defaultdict(set))
    cycles = defaultdict(set)
    seen=set()
    bar_starts = [s['start_beat'] for s in specs]
    section_starts = [s['start_beat'] for s in sections]
    origins = []; origin = 0; prior = None
    for spec in specs:
        if spec['meter'] != prior: origin = spec['start_beat']; prior = spec['meter']
        origins.append(origin)
    for note in notes:
        if note.get('role') == 'melody': continue
        at = float(note['start']); index = bisect_right(bar_starts, at)-1
        if index < 0 or at >= specs[index]['end_beat']: continue
        si = bisect_right(section_starts, at)-1
        kind = sections[si]['kind'] if si >= 0 and at < sections[si]['end_beat'] else 'unknown'
        meter = specs[index]['meter']; num, den = map(int, meter.split('/'))
        slots = int(num*16/den)
        phase = (at-origins[index])/float(unit) % (slots/4)
        slot = int(phase*4+.5) % slots
        if abs(phase*4-round(phase*4)) > .3: continue
        key=(kind,meter)
        cycle=int((at-origins[index])/float(unit)/(slots/4))
        cycles[key].add(cycle)
        # One piano chord is one pulse, not three to six votes for a brush.
        identity=(key,at)
        if identity not in seen:evidence[key][slot]+=1;seen.add(identity)
        if note.get('role')=='bass' and note['end']-note['start']>=unit/2:
            bass_evidence[key][slot].add(cycle)
    keys = set(evidence)
    for section in sections:
        index = max(0, bisect_right(bar_starts, section['start_beat'])-1)
        while index < len(specs) and specs[index]['start_beat'] < section['end_beat']:
            if specs[index]['end_beat'] > section['start_beat']:
                keys.add((section['kind'],specs[index]['meter']))
            index += 1
    keys.update(('unknown', s['meter']) for s in specs)
    result = {}
    for key in keys:
        candidates = [t for t in TEMPLATES if t['meter'] == key[1]]
        if not candidates: continue
        energy = evidence[key]; total = sum(energy.values())
        # Sparse/sustained sources use a familiar six-stroke default. Dense
        # evidence must support extra strokes, rather than rewarding density.
        def score(t):
            match = sum(energy.get(slot, 0) for slot in t['hits'])/max(1, total)
            unsupported = sum(not energy.get(slot) for slot in t['hits'])/len(t['hits'])
            default = .04 if t['id'] == 'flowing' else 0
            # Section contrast is a preference; strong source evidence can override it.
            section_bonus = (.30 if key[0]=='verse' and t['id']=='verse-space' else
                             .26 if key[0]=='chorus' and t['id']=='chorus-sync' else 0)
            sixteenth_share=sum(v for slot,v in energy.items() if slot%2)/max(1,total)
            fine_penalty=.12 if t.get('subdivision')==16 and sixteenth_share<.1 else 0
            steady=sum(len(v)>=max(1,len(cycles[key])*.6) for v in bass_evidence[key].values())
            dense_penalty=.22 if t['id']=='eighths' and (steady<7 or key[0] not in ('chorus','unknown')) else 0
            return match-.2*unsupported-.025*len(t['hits'])+default+section_bonus-dense_penalty-fine_penalty
        result[key] = max(candidates, key=lambda t: (score(t), t['id']))
    return result


def stroke(template, at, origin, unit, meter, accents, bar_start):
    phase = (at-origin)/unit
    if meter in ('3/8', '6/8', '7/8'):
        # Compound-meter accents follow the established grouping.
        down = at-bar_start in accents
        strong = down
    else:
        # Continuous hand motion follows the chosen eighth/sixteenth grid.
        grid=4 if template and template.get('subdivision')==16 else 2
        down = int(phase*grid)%2 == 0
        beat = phase % (F(template['slots'], 4) if template else F(4))
        strong = down and (beat == 0 or meter == '4/4' and beat in (1, 3))
    strength = 'strong' if strong else 'normal' if down else 'weak'
    return dict(direction='down' if down else 'up', strength=strength, velocity=LEVELS[strength])


def brush_positions(positions, mark):
    # Voicings are ordered high strings first, bass last.
    return positions if mark['direction']=='down' else positions[:3]


def phrase_releases(notes, specs, sections, unit):
    """Source-supported breathing at four-bar endings and explicit transitions."""
    from bisect import bisect_left
    pulses=sorted({float(n['start']) for n in notes if n.get('role')!='melody'})
    regions=sections or [dict(start_beat=specs[0]['start_beat'],end_beat=specs[-1]['end_beat'])]
    result=set();beat=float(unit)
    for region in regions:
        a,b=region['start_beat'],region['end_beat']
        end=a+16*beat
        while end<=b:
            last=bisect_left(pulses,end)-bisect_left(pulses,end-beat)
            prior=(bisect_left(pulses,end-beat)-bisect_left(pulses,end-4*beat))/3
            if last<prior*.6:result.add(F(str(end)))
            end+=16*beat
        result.add(F(str(b)))
    return result


def velocity_curve(notes, unit):
    """Two-bar source-dynamics envelope; never randomize individual strokes."""
    values=defaultdict(list)
    for n in notes:
        if n.get('role')!='melody':
            values[int(n['start']//(8*unit))].append(n.get('velocity',80))
    means={key:sum(v)/len(v) for key,v in values.items()}
    baseline=sum(means.values())/max(1,len(means))
    return {key:max(.88,min(1.12,value/max(1,baseline))) for key,value in means.items()}
