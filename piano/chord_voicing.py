"""Cached, bounded contiguous guitar chord shapes; no silent harmonic changes."""
from functools import lru_cache
from itertools import product
from .guitar import TUNING
from .harmony import QUALITIES
from . import left_hand


@lru_cache(maxsize=1024)
def shapes(root, quality, bass, capo):
    tones = {(root+i) % 12 for i in QUALITIES[quality]}
    choices = {}
    for hand in range(1, 9):
        frets = (0, *range(hand, hand+4))
        for low in range(2, 6):
            # Sound a contiguous span so a brush never crosses an interior muted string.
            for high in range(0, low-1):
                strings = list(range(high, low+1))
                options = [[f for f in frets if capo+f <= 15 and (TUNING[s]+capo+f) % 12 in tones] for s in strings]
                if any(not p for p in options): continue
                for fs in product(*options):
                    pitches = [TUNING[s]+capo+f for s,f in zip(strings,fs)]
                    if min(pitches) != pitches[-1] or pitches[-1] % 12 != bass: continue
                    if {p % 12 for p in pitches} != tones: continue
                    pos = tuple(zip(strings,fs))
                    cost = (max(fs)*.8+sum(fs)*.12+sum(f>0 for f in fs)*.3-len(fs)*.9
                            +max(0,4-len(fs))*8)
                    choices[pos] = cost
    playable = []
    # Ergonomics runs only on the best bounded candidates, not every combination.
    for pos,cost in sorted(choices.items(), key=lambda item: (item[1],item[0]))[:80]:
        fingering = left_hand.candidates(pos)
        if fingering: playable.append((pos,cost+fingering[0][4]*.12))
        if len(playable) == 12: break
    return tuple(sorted(playable,key=lambda x: (x[1],x[0])))


def choose(timeline, simple=False, capo=None, max_fret=None, ranked=False):
    unique = {(r['root'],r['quality'],r['bass']) for r in timeline if r['root'] is not None}
    if not unique: return [(0,capo or 0,{})] if ranked else (capo or 0,{})
    weights = {key:sum(r['end']-r['start'] for r in timeline
                      if (r['root'],r['quality'],r['bass'])==key) for key in unique}
    results=[]
    for position in range(8) if capo is None else (capo,):
        available = {key: shapes(*key,position) for key in sorted(unique)}
        if max_fret is not None:
            available = {key:tuple(item for item in options if max(f for _,f in item[0])<=max_fret)
                         for key,options in available.items()}
        if not all(available.values()):continue
        def cost(item):
            pos,local = item
            if simple:
                # Complete downstrokes first, then open/low ergonomic shapes.
                fs=[f for _,f in pos];held=[f for f in fs if f]
                return (max(fs)*.9+sum(max(0,f-4)*2 for f in fs)
                        +len(held)*.25-sum(f==0 for f in fs)*.7+local*.5
                        +max(0,4-len(pos))*7-len(pos)*.8)
            return local
        repeated={key:min(options,key=lambda item:(cost(item),item[0]))[0] for key,options in available.items()}
        transitions=[];last=None
        for row in timeline:
            key=(row['root'],row['quality'],row['bass']) if row['root'] is not None else None
            if last is not None and key is not None and last!=key:transitions.append((last,key))
            last=key
        def movement(a,b):
            return sum(abs(f-dict(a).get(s,f)) for s,f in b)/len(b)
        for _ in range(3):
            changed=False
            for key in sorted(unique):
                def objective(item):
                    pos,_=item
                    travel=sum(movement(pos,repeated[b]) if a==key else movement(repeated[a],pos)
                               for a,b in transitions if a==key or b==key)
                    return cost(item)*float(weights[key])+.35*travel
                best=min(available[key],key=lambda item:(objective(item),item[0]))[0]
                changed|=best!=repeated[key];repeated[key]=best
            if not changed:break
        score=sum(weights[key]*next(cost(item) for item in available[key] if item[0]==repeated[key]) for key in unique)/max(.001,sum(weights.values()))
        result={};previous=None;travel=0;changes=0
        for i,row in enumerate(timeline):
            if row['root'] is None:previous=None;continue
            pos=repeated[(row['root'],row['quality'],row['bass'])];result[i]=pos
            if previous and previous!=pos:
                travel+=sum(abs(f-dict(previous).get(s,f)) for s,f in pos)/len(pos);changes+=1
            previous=pos
        score+=.2*travel/max(1,changes)+position*.08
        results.append((score,position,result))
    if not results:raise ValueError('部分和弦／低音無法找到可靠指型，請修正和弦或轉位後重試。')
    results.sort(key=lambda item:(item[0],item[1]))
    return results if ranked else results[0][1:]
