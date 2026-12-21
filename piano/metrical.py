"""Explicit mixed-meter measures; no inferred musical first beat."""



def bar_length(meter):
    n,d=map(int,meter.split('/'));return n*4/d


def measures(timeline, end):
    timeline=sorted(timeline,key=lambda x:x['start_beat'])
    if not timeline or timeline[0]['start_beat']>0:
        timeline=[dict(start_beat=0,meter='4/4',confidence=0,source='fallback')]+timeline
    result=[];number=0 if timeline[0].get('pickup') else 1
    for i,change in enumerate(timeline):
        start=change['start_beat'];stop=timeline[i+1]['start_beat'] if i+1<len(timeline) else end
        if start>=end:break
        length=bar_length(change['meter'])
        while start<stop-1e-8:
            finish=min(start+length,stop) if i+1<len(timeline) else start+length
            result.append(dict(number=number,start_beat=round(start,6),end_beat=round(finish,6),
                               meter=change['meter'],confidence=change.get('confidence',0),
                               partial=finish-start<length-1e-8))
            result[-1]['pickup']=bool(change.get('pickup'))
            result[-1]['grouping']=change.get('grouping')
            start=finish;number+=1
    return result
