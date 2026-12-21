"""Small ergonomic estimate; internal finger numbers never enter the score."""
from functools import lru_cache
from itertools import product


@lru_cache(maxsize=8192)
def candidates(positions):
    """Return (hand position, fingers, stretch, barre extras, local cost).

    One-fret deviations are allowed, but reversed finger order is not. A
    shared finger must cover consecutive sounding strings at the same fret.
    None means an all-open chord: keep the preceding hand position in DP.
    """
    pressed = [f for _, f in positions if f]
    if not pressed:
        return ((None, (0,) * len(positions), 0, 0, 0),)
    result = []
    for hand in range(max(1, max(pressed)-4), min(pressed)+2):
        options = [tuple(i for i in range(1, 5) if abs(f-(hand+i-1)) <= 1)
                   if f else (0,) for _, f in positions]
        for fingers in product(*options):
            contacts = [(s, f, i) for (s, f), i in zip(positions, fingers) if i]
            if any(f < g and i >= j for _, f, i in contacts for _, g, j in contacts):
                continue
            valid = True
            for finger in set(fingers)-{0}:
                shared = [(s, f) for s, f, i in contacts if i == finger]
                strings = sorted(s for s, _ in shared)
                if len({f for _, f in shared}) > 1 or strings[-1]-strings[0]+1 != len(strings):
                    valid = False
                    break
            if not valid:
                continue
            count = len(set(fingers)-{0})
            stretch = sum(abs(f-(hand+i-1)) for _, f, i in contacts)
            barre = len(contacts)-count
            cost = count*2 + stretch*4 + barre*3 + max(0, count-2)*3
            result.append((hand, fingers, stretch, barre, cost))
    # DP keeps alternative finger choices until transition costs are known.
    result.sort(key=lambda x: (x[4], x[0], x[1]))
    return tuple(result)


@lru_cache(maxsize=65536)
def transition(previous, current):
    """State: (hand position, ((string, fret, finger), ...), stretch, barre)."""
    hand, contacts, stretch, barre = current
    old_hand, old_contacts, old_stretch, old_barre = previous
    shift = abs(hand-old_hand) if hand is not None and old_hand is not None else 0
    old = {i: frozenset((s, f) for s, f, j in old_contacts if i == j)
           for _, _, i in old_contacts}
    new = {i: frozenset((s, f) for s, f, j in contacts if i == j)
           for _, _, i in contacts}
    moved = sum(old.get(i) != new.get(i) for i in old.keys() | new.keys())
    retained = sum(bool(old[i] & new[i]) for i in old.keys() & new.keys())
    reset = int(len(old) >= 2 and len(new) >= 2 and not retained and moved >= 2)
    travel = sum(min(abs(s-t)+abs(f-g) for s, f in old[i] for t, g in new[i])
                 for i in old.keys() & new.keys())
    cost = shift*8 + reset*8 + moved*2 + travel + abs(stretch-old_stretch)*2 + abs(barre-old_barre)*2
    return cost, shift, reset, moved, retained


def state(positions, candidate, previous_hand=None):
    hand, fingers, stretch, barre, _ = candidate
    return (hand if hand is not None else previous_hand,
            tuple((s, f, i) for (s, f), i in zip(positions, fingers) if i), stretch, barre)
