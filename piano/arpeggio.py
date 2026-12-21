"""Explicit rolled chords: source-backed tones, distinct strings, at most five."""
from copy import deepcopy
from fractions import Fraction as F


def tag(notes, groups):
    by_id={n['id']:n for n in notes}
    for group in groups or []:
        members=[by_id[key] for key in group['note_ids'] if key in by_id]
        if len(members)<2:continue
        if len({n['start'] for n in members})!=1:
            raise ValueError('琶音音符已不在同一起音，請重新選取並標記琶音。')
        for note in members:
            note['_arpeggio']=group['id'];note['_arpeggio_direction']='up'
        lead=by_id.get(group['melody_id'])
        if lead in members:lead['_arpeggio_lead']=True


def retain(chosen, source):
    """Bound optional search while preserving explicit melody and real bass."""
    groups={}
    for note in source:
        if note.get('_arpeggio'):groups.setdefault(note['_arpeggio'],[]).append(note)
    identities={n['id'] for members in groups.values() for n in members}
    result=[n for n in chosen if n['id'] not in identities]
    for members in groups.values():
        mandatory=[n for n in members if n['role']=='melody' or n.get('_arpeggio_lead')]
        if len(mandatory)>5:raise ValueError('琶音含超過五個指定旋律音，無法分配至最多五條弦。')
        optional=[n for n in members if n not in mandatory]
        # Infer only from selected source tones; never invent a third or bass.
        # Three supported pitch classes establish harmony. Dyads remain literal.
        from .harmony import QUALITIES
        pcs={n['pitch']%12 for n in members}
        low=min(members,key=lambda n:(n['role']!='bass',n['pitch']))['pitch']%12
        candidates=[]
        for root in range(12):
            for intervals in QUALITIES.values():
                tones={(root+interval)%12 for interval in intervals}
                rank=(len(pcs-tones)*3+len(tones-pcs),root!=low,len(tones),root)
                candidates.append((rank,tones))
        tones=min(candidates,key=lambda row:row[0])[1]
        if len(pcs&tones)>=3:
            optional=[n for n in optional if n['pitch']%12 in tones or n['role']=='bass']
        optional=sorted(optional,
                        key=lambda n:(n['role']!='bass',n['pitch'], -n['velocity'],n['id']))[:8]
        result.extend(deepcopy(mandatory+optional))
    return sorted(result,key=lambda n:(n['start'],n['role']!='melody',n['id']))


def overlay(song, simple, document):
    """Carry explicit rolls into chord-only and vocal accompaniment regions."""
    if not document.get('arpeggios'):return song
    from .guitar import half_time, half_measure_specs, normalize_guitar_rhythm
    base=deepcopy(simple['original']);specs=simple['measures']
    if document.get('guitar_half_time',True):
        specs=half_measure_specs(specs);base=half_time(base,specs)
    base=normalize_guitar_rhythm(base,document.get('guitar_first_attack_only',True),specs)
    # The two scores share the same final bar timeline. Only explicit roll
    # attacks override accompaniment; no new attack is invented between them.
    removed=set()
    for index,(source,bar) in enumerate(zip(base['document']['measures'],song['document']['measures'])):
        for event in source['events']:
            if not any(mark['type']=='arpeggio' for mark in event['marks']):continue
            start=F(*event['at']);end=start+F(*event['duration']);kept=[]
            if any(F(*old['at'])==start and any(mark['type']=='arpeggio' for mark in old['marks'])
                   for old in bar['events']):continue
            for old in bar['events']:
                a=F(*old['at']);b=a+F(*old['duration'])
                if a>=start and a<end:
                    removed.update(n['id'] for n in old['notes']);continue
                if a<start<b:old['duration']=[(start-a).numerator,(start-a).denominator]
                kept.append(old)
            copied=deepcopy(event);prefix=f'arp-{index}-'
            copied['id']=prefix+copied['id']
            for note in copied['notes']:note['id']=prefix+note['id']
            for mark in copied['marks']:mark['id']=prefix+mark['id']
            kept.append(copied);bar['events']=sorted(kept,key=lambda row:F(*row['at']));bar['groups']=[]
    song['document']['relations']=[r for r in song['document']['relations']
                                  if r['fromNoteId'] not in removed and r['toNoteId'] not in removed]
    return song
