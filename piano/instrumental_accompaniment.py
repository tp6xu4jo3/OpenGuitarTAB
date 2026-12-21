"""Contextual arpeggio bass evidence and melody-preserving T1-hook-1 support."""
from bisect import bisect_left, bisect_right
from itertools import combinations
from fractions import Fraction as F
from .guitar import TUNING
from .harmony import QUALITIES
from . import left_hand
from .strumming import PICKING_TEMPLATES


def harmony_notes(notes, ranges, unit):
    result=[dict(n) for n in notes];starts=[n['start'] for n in notes]
    inferred=[]
    for region in ranges:
        a,b=F(str(region['start_beat'])),F(str(region['end_beat']))
        group=result[bisect_left(starts,a):bisect_left(starts,b)]
        # Polyphonic/manual bass evidence already has its own role assignment.
        if not group or sum(n['role']=='melody' for n in group)<len(group)*.8:continue
        lows=[n for n in group if n['pitch']<=55 and n['end']-n['start']>=F(1,2)
              and ((n['start']-a)/unit).denominator==1]
        if len(lows)<2 or max(n['pitch'] for n in group)-min(n['pitch'] for n in lows)<7:continue
        ids={n['id'] for n in lows}
        for n in group:
            if n['id'] in ids:n['role']='bass'
        inferred.extend(n['id'] for n in lows)
    return result,inferred


def enrich(score, specs, ranges, timeline, voicings, capo, unit):
    """Add only playable chord-member support, retaining every original attack."""
    starts=[F(str(r['start'])) for r in timeline]
    added=hooks=0
    for bar,spec in zip(score['document']['measures'],specs):
        for event in bar['events']:
            if not event['notes']:continue
            if any(mark.get('type')=='arpeggio' for mark in event['marks']):continue
            at=F(str(spec['start_beat']))+F(*event['at'])
            region=next((r for r in ranges if F(str(r['start_beat']))<=at<F(str(r['end_beat']))),None)
            index=bisect_right(starts,at)-1
            if region is None or index<0 or timeline[index]['root'] is None:continue
            phase=(at-F(str(region['start_beat'])))/unit*2
            if phase.denominator!=1:continue
            step=PICKING_TEMPLATES['T1hook1'][int(phase)%4]['role']
            positions=tuple((n['string'],int(n['fret'])) for n in event['notes'])
            existing=set(s for s,f in positions)
            row=timeline[index];tones={(row['root']+v)%12 for v in QUALITIES[row['quality']]}
            extra=()
            if step=='bass' and positions:
                bass=voicings[index][-1]
                if bass[0] not in existing and min(TUNING[s]+f for s,f in positions)>=TUNING[bass[0]]+bass[1]+7:
                    if left_hand.candidates(positions+(bass,)):extra=(bass,)
            elif step=='hook':
                high=[p for p in positions if p[0]<=3 and TUNING[p[0]]+p[1]+capo>=55]
                needed=max(0,2-len(high))
                options=[(s,f) for s in range(4) if s not in existing for f in range(10)
                         if capo+f<=15 and (TUNING[s]+f+capo)%12 in tones]
                candidates=[]
                for group in combinations(options,needed) if needed else [()]:
                    if len({s for s,f in group})!=needed:continue
                    combined=positions+group
                    if len(combined)>3:continue
                    hand=left_hand.candidates(combined)
                    if hand:
                        cost=hand[0][4]+sum(f for s,f in group)*.3
                        candidates.append((cost,group))
                if candidates:extra=min(candidates,key=lambda v:(v[0],v[1]))[1]
            for string,fret in extra:
                added+=1
                event['notes'].append(dict(id=f'ip-{added}',string=string,fret=str(fret),techniques=[]))
            if step=='hook':
                upper=sorted((n['string'] for n in event['notes'] if n['string']<=3
                              and TUNING[n['string']]+int(n['fret'])+capo>=55),reverse=True)[:2]
                if len(upper)==2:
                    hooks+=1
                    event['marks'].append(dict(id=f'pluck-{hooks}',type='pluck',fingers=[2,3],strings=upper))
    return added,hooks
