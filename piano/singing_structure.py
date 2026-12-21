"""Bounded repeated-phrase alignment and stable section accompaniment."""
from bisect import bisect_right, bisect_left
from collections import defaultdict
import numpy as np
from .harmony import QUALITIES


def section_at(sections, beat):
    index=bisect_right([s['start_beat'] for s in sections],float(beat))-1
    if index>=0 and float(beat)<sections[index]['end_beat']:return sections[index]
    return None


def section_patterns(notes, specs, sections, classify):
    """One template per section kind/meter; the chorus uses simple strumming."""
    sections=sorted(sections or [],key=lambda s:s['start_beat'])
    votes=defaultdict(lambda:defaultdict(int));starts=[n['start'] for n in notes]
    for spec in specs:
        a,b=spec['start_beat'],spec['end_beat'];cuts=sorted({a,b,*[s[k] for s in sections for k in ('start_beat','end_beat') if a<s[k]<b]})
        for begin,end in zip(cuts,cuts[1:]):
            section=section_at(sections,begin);kind=section['kind'] if section else 'unknown'
            if kind in ('intro','interlude','outro'):continue
            local=notes[bisect_left(starts,begin):bisect_left(starts,end)]
            votes[(kind,spec['meter'])][classify(local,begin,end,'auto')]+=float(end-begin)
    result={}
    for key,counts in votes.items():
        kind,_=key
        result[key]='strum' if kind=='chorus' else 'fingerpick' if kind=='verse' else max(counts,key=lambda p:(counts[p],p=='fingerpick',p=='sparse'))
    return result


def repeated_harmony(timeline, notes, specs, sections=None, unit=1):
    """Match 2/4/8 source-bar phrases, then reuse evidence-compatible harmony.

    Chroma/bass prefixes are built once. Fingerprints bound candidate matching;
    manual changes, confident variants, sustained colours/bass and rests win
    over a repeated prototype. No new chord-count or tempo constraint is added.
    """
    if len(specs)<4:return timeline,[]
    sections=sorted(sections or [],key=lambda s:s['start_beat'])
    count=max(1,int(np.ceil(specs[-1]['end_beat']*8)))
    delta=np.zeros((count+1,12));held=np.zeros_like(delta);bass=np.zeros_like(delta)
    for n in notes:
        a=max(0,min(count-1,int(round(float(n['start'])*8))));b=max(a+1,min(count,int(np.ceil(float(n['end'])*8))))
        pc=n['pitch']%12;weight=.15 if n['role']=='melody' else 1.
        delta[a,pc]+=weight;delta[b,pc]-=weight
        if float(n['end']-n['start'])>=unit:
            held[a,pc]+=1;held[b,pc]-=1
            if n['role']=='bass':bass[a,pc]+=1;bass[b,pc]-=1
    def prefix(d):return np.vstack((np.zeros(12),np.cumsum(np.clip(np.cumsum(d[:-1],axis=0),0,1),axis=0)))
    evidence,sustained,low=map(prefix,(delta,held,bass))
    def window(p,a,b):
        a=max(0,min(count,int(round(a*8))));b=max(a+1,min(count,int(round(b*8))))
        return (p[b]-p[a])/max(1,b-a)
    features=[];keys=[]
    for s in specs:
        a,b=s['start_beat'],s['end_beat'];v=window(evidence,a,b);l=window(low,a,b)
        features.append(v)
        keys.append((tuple(sorted(np.argsort(v)[-3:].tolist())) if v.sum()>.01 else (),int(np.argmax(l)) if max(l)>=.5 else None))
    regions=[]
    for i,s in enumerate(specs):
        section=section_at(sections,s['start_beat']);kind=section['kind'] if section else 'unknown'
        boundary=section['end_beat'] if section else next((r['start_beat'] for r in sections if r['start_beat']>s['start_beat']),specs[-1]['end_beat'])
        region=(section['start_beat'] if section else boundary,kind,s['meter'])
        if s['end_beat']>boundary or (section and s['start_beat']<section['start_beat']):region=('partial',i)
        regions.append(region)
    starts=[r['start'] for r in timeline]
    def phrase(a,b):
        begin=max(0,bisect_right(starts,a)-1);end=bisect_left(starts,b)
        return [dict(r,start=max(a,r['start']),end=min(b,r['end'])) for r in timeline[begin:end] if r['end']>a]
    replacements=[];reports=[];used=set()
    for width in (8,4,2):
        groups=defaultdict(list);anchor=0
        while anchor<len(specs):
            end=anchor+1
            while end<len(specs) and regions[end]==regions[anchor]:end+=1
            for i in range(anchor,end-width+1,width):
                if any(j in used for j in range(i,i+width)):continue
                meters={s['meter'] for s in specs[i:i+width]}
                lengths={round(s['end_beat']-s['start_beat'],6) for s in specs[i:i+width]}
                if len(meters)!=1 or len(lengths)!=1:continue
                groups[(regions[i][1],specs[i]['meter'],tuple(keys[i:i+width]),tuple(lengths))].append(i)
            anchor=end
        for members in groups.values():
            if len(members)<2:continue
            fingerprint=keys[members[0]:members[0]+width]
            size=next(p for p in (2,4,8) if p<=width and all(fingerprint[j]==fingerprint[j%p] for j in range(width)))
            if size<width:members=[i+j for i in members for j in range(0,width,size)]
            # Compare at most 16 prototype candidates, including late repeats.
            candidates=members if len(members)<=16 else [members[k] for k in np.linspace(0,len(members)-1,16,dtype=int)]
            def rank(i):
                a,b=specs[i]['start_beat'],specs[i+size-1]['end_beat'];rows=phrase(a,b)
                mean=sum((r['end']-r['start'])*r['confidence'] for r in rows)/(b-a)
                return mean-.06*sum(r['end']-r['start']<unit for r in rows),-len(rows),-i
            prototype=max(candidates,key=rank);pa=specs[prototype]['start_beat'];pb=specs[prototype+size-1]['end_beat'];pattern=phrase(pa,pb)
            if any(r.get('manual') for r in pattern):continue
            accepted=[];changed=0
            for i in members:
                similarity=[float(np.dot(features[j],features[k])/(max(1e-9,np.linalg.norm(features[j])*np.linalg.norm(features[k])))) for j,k in zip(range(i,i+size),range(prototype,prototype+size))]
                if min(similarity)<.95:continue
                a,b=specs[i]['start_beat'],specs[i+size-1]['end_beat'];target=phrase(a,b);new=[];offset=a-pa
                for candidate in pattern:
                    ca,cb=candidate['start']+offset,candidate['end']+offset
                    for old in target:
                        begin,finish=max(ca,old['start']),min(cb,old['end'])
                        if finish<=begin:continue
                        row=dict(old,start=begin,end=finish)
                        same=all(old[k]==candidate[k] for k in ('root','quality','bass'))
                        if not same and old['root'] is not None and candidate['root'] is not None and not old.get('manual') and old['confidence']<.7:
                            tones=[(candidate['root']+t)%12 for t in QUALITIES[candidate['quality']]]
                            energy=window(evidence,begin,finish);stable=window(sustained,begin,finish);l=window(low,begin,finish)
                            fit=energy[tones].sum()/max(.001,energy.sum())
                            outside=[pc for pc in range(12) if pc not in tones]
                            stable_bass=int(np.argmax(l)) if max(l)>=.65 else None
                            if fit>=.88 and max(stable[outside],default=0)<.65 and (stable_bass is None or stable_bass==candidate['bass']):
                                for k in ('root','quality','bass','symbol'):row[k]=candidate[k]
                                changed+=1
                        new.append(row)
                replacements.append((a,b,new));accepted.append(a);used.update(range(i,i+size))
            if len(accepted)>=2:reports.append(dict(source_bars=size,kind=regions[prototype][1],starts=accepted,prototype_start=pa,changed_segments=changed))
    if not replacements:return timeline,reports
    result=[];cursor=0
    for a,b,rows in sorted(replacements):
        for old in phrase(cursor,a):result.append(old)
        result.extend(rows);cursor=b
    result.extend(phrase(cursor,timeline[-1]['end']))
    merged=[]
    for row in result:
        if merged and merged[-1]['end']==row['start'] and all(merged[-1][k]==row[k] for k in ('root','quality','bass')) and bool(merged[-1].get('manual'))==bool(row.get('manual')):
            merged[-1]['end']=row['end'];merged[-1]['confidence']=min(merged[-1]['confidence'],row['confidence'])
        else:merged.append(row)
    return merged,reports
