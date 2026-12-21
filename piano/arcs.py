"""Position-based OpenGuitarTAB arcs, with a private adapter for rhythm work."""
from copy import deepcopy
from fractions import Fraction as F
from functools import wraps

LEGACY = {'tie','slur','hammer','pull','hammer-on','pull-off','hammerOn','pullOff'}
HP = {'H','P','hammer','pull','hammer-on','pull-off','hammerOn','pullOff'}


def index(song):
    notes={};events={}
    for bar in song['document']['measures']:
        for event in bar['events']:
            position=dict(measureId=bar['id'],at=list(event['at']))
            events[(bar['id'],F(*event['at']))]=event['notes']
            for note in event['notes']:notes[note['id']]=(position,note)
    return notes,events


def position_key(position):
    at=position.get('at') if isinstance(position,dict) else None
    if (not isinstance(at,list) or len(at)!=2 or any(type(v) is not int for v in at)
            or at[1]<=0 or at[0]<0 or not isinstance(position.get('measureId'),str)):
        raise ValueError('弧線位置必須包含小節 ID 與有效的精確拍點。')
    return position['measureId'],F(*at)


def target(relation, notes, events):
    left=relation.get('fromNoteId')
    if left not in notes:raise ValueError('弧線起點音符不存在。')
    if relation.get('direction','up') not in ('up','down'):raise ValueError('弧線方向必須為 up 或 down。')
    if relation.get('type')=='arc' and 'toNoteId' not in relation:
        if position_key(relation.get('fromPosition'))!=position_key(notes[left][0]):
            raise ValueError('弧線起點位置與起點音符不符。')
        possible=events.get(position_key(relation.get('toPosition')),[])
        if not possible:raise ValueError('弧線終點位置沒有音符。')
        same=[note for note in possible if note['string']==notes[left][1]['string']]
        right=(same or possible)[0]['id']
    else:right=relation.get('toNoteId')
    if right not in notes or right==left:raise ValueError('弧線終點音符無效。')
    return left,right


def export_arcs(song):
    result=deepcopy(song);notes,events=index(result);relations=[]
    for old in result['document']['relations']:
        if old['type'] not in LEGACY|{'arc'}:
            relations.append(old);continue
        left,right=target(old,notes,events)
        relations.append(dict(id=old['id'],type='arc',direction=old.get('direction','up'),
                              fromNoteId=left,fromPosition=deepcopy(notes[left][0]),
                              toPosition=deepcopy(notes[right][0])))
    for _,note in notes.values():
        note['techniques']=[tech for tech in note.get('techniques',[])
                            if (tech.get('type') if isinstance(tech,dict) else tech) not in HP]
    result['document']['relations']=relations
    return result


def internal_arcs(song):
    result=deepcopy(song);notes,events=index(result)
    for relation in result['document']['relations']:
        if relation['type']!='arc':continue
        left,right=target(relation,notes,events)
        relation['toNoteId']=right
    return result


def finalize_connections(song, document, report, *, time_offset=0):
    """Add short, source-supported melodic gestures after fingering is fixed.

    These are visual connections, including cross-string ones. Never turn an
    arc into a held contact or infer hammer/pull performance from frets.
    """
    result=export_arcs(song)
    if document.get('guitar_first_attack_only',True):
        result['document']['relations']=[r for r in result['document']['relations'] if r['type']!='arc']
        return result
    if document.get('guitar_score_type')=='chord' and document.get('guitar_chord_mode','singing')=='chords':return result
    source={n['id']:n for n in document['quantized_notes']}
    half=2 if document.get('guitar_half_time',True) else 1
    notes,events=index(result);timeline={};cursor=F(0)
    for bar in result['document']['measures']:
        for event in bar['events']:timeline[cursor+F(*event['at'])]=event
        signature=bar['timeSignature'];cursor+=F(signature['numerator']*4,signature['denominator'])
    def snap(at):
        step=F(1,8);lower=at//step*step
        return min((lower,lower+step),key=lambda value:(abs(at-value),(value*4).denominator!=1,value))
    sections=document.get('manual_sections') or []
    def section(at):return next((i for i,s in enumerate(sections) if F(str(s['start_beat']))<=at<F(str(s['end_beat']))),None)
    arpeggio_ids={key for group in document.get('arpeggios') or [] for key in group['note_ids']}
    rows=[];seen=set()
    melody_attacks={F(*row['start']) for row in report.get('mapping',[]) if row['attack'] and row['role']=='melody'}
    boundaries={F(str(s[key])) for s in sections for key in ('start_beat','end_beat')}
    for row in report.get('mapping',[]):
        if not row['attack'] or row['role']!='melody' or row['source_id'] in seen:continue
        seen.add(row['source_id']);raw=source.get(row['source_id'])
        if raw is None or row['source_id'] in arpeggio_ids:continue
        at=F(*row['start']);when=snap(at/half)+F(time_offset)
        if document.get('guitar_score_type')=='chord':
            region=next((s for s in sections if F(str(s['start_beat']))<=at<F(str(s['end_beat']))),None)
            if not region or region['kind'] not in ('intro','interlude','outro'):continue
        event=timeline.get(when)
        if not event:continue
        matching=[note for note in event['notes'] if (64,59,55,50,45,40)[note['string']]+int(note['fret'])+result['capo']==row['pitch']]
        if len(matching)==1:rows.append((when,at,raw,matching[0],row['pitch']))
    rows.sort(key=lambda row:row[0]);run=0
    used={(r['fromNoteId'],position_key(r['toPosition'])) for r in result['document']['relations'] if r['type']=='arc'}
    identities={r['id'] for r in result['document']['relations']}
    for left,right in zip(rows,rows[1:]):
        when,at,raw,note,pitch=left;next_when,next_at,next_raw,next_note,next_pitch=right
        # No rest, strong-beat arrival, large leap, repeated attack, section
        # crossing or long chains. At most a three-note ornamental gesture.
        end=F(str(raw.get('original_score_end',raw['score_end'])))
        allowed=(0<next_when-when<=F(1,2) and 0<abs(next_pitch-pitch)<=5
                 and next_at<=end+F(1,8) and section(at)==section(next_at)
                 and not any(at<point<next_at for point in melody_attacks)
                 and not any(at<point<=next_at for point in boundaries)
                 and next_when.denominator!=1
                 and next_raw.get('velocity',80)<=raw.get('velocity',80)+10)
        if not allowed or run>=2:run=0;continue
        a,b=notes[note['id']][0],notes[next_note['id']][0]
        key=note['id'],position_key(b)
        if key not in used:
            identity=f'arc-auto-{len(identities)+1}'
            while identity in identities:identity+='-a'
            result['document']['relations'].append(dict(id=identity,type='arc',direction='up',
                fromNoteId=note['id'],fromPosition=deepcopy(a),toPosition=deepcopy(b)))
            identities.add(identity);used.add(key)
        run+=1
    return result


def preserve_arc_format(function):
    """Run old rhythm algorithms privately, then rebuild final arc positions."""
    @wraps(function)
    def wrapped(song,*args,**kwargs):
        arcs=any(r['type']=='arc' for r in song['document']['relations'])
        value=function(internal_arcs(song) if arcs else song,*args,**kwargs)
        if not arcs:return value
        if isinstance(value,tuple):return (export_arcs(value[0]),*value[1:])
        return export_arcs(value)
    return wrapped
