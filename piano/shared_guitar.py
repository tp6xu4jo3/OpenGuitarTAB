"""Choose one playable capo and key for all four exports, from the full song."""
from copy import deepcopy
from .guitar import arrange as fingerstyle, VERSION as GUITAR_VERSION
from .singing import _arrange as chords, VERSION as SINGING_VERSION, harmony_plan

VERSION = (5, GUITAR_VERSION, SINGING_VERSION)


def melody_pitches(result):
    return {row['source_id']:row['pitch'] for row in result['report']['mapping']
            if row['attack'] and row['role']=='melody'}


def common_fingerstyle(document, identity, capo, transpose):
    """Prefer the simple melody register, provided both arrangements can play it."""
    simple=fingerstyle({**document,'guitar_bass_mode':'simple'},identity,capo=capo,transpose=transpose)
    leader=simple
    try:
        full=fingerstyle({**document,'guitar_bass_mode':'full'},identity,capo=capo,
                         transpose=transpose,melody_pitches=melody_pitches(simple))
    except ValueError:
        # A dense voicing may need another whole-phrase octave. Accept that
        # alternative only if simple can also play exactly the same melody.
        full=fingerstyle({**document,'guitar_bass_mode':'full'},identity,capo=capo,transpose=transpose)
        simple=fingerstyle({**document,'guitar_bass_mode':'simple'},identity,capo=capo,
                           transpose=transpose,melody_pitches=melody_pitches(full))
        leader=full
    if melody_pitches(full)!=melody_pitches(simple):
        raise ValueError('完整與簡單譜的主旋律音域不一致。')
    for value in (full,simple):
        value['report'].update(register_phrases=deepcopy(leader['report']['register_phrases']),
                               shared_melody_register=True)
    return full,simple


def arrange(document, identity='local'):
    document={**document,'guitar_first_attack_only':True}
    candidates=[];checks=[]
    limited=document.get('guitar_lower_register') is not False
    for down in range(12) if limited else [0]:
        trial=deepcopy(document)
        for note in trial['quantized_notes']:note['pitch']-=down
        for chord in trial.get('chord_overrides') or []:
            for key in ('root','bass'):
                if chord.get(key) is not None:chord[key]=(chord[key]-down)%12
        plan=harmony_plan(trial)
        for capo in range(8):
            try:
                full,simple=common_fingerstyle(document,identity,capo,-down)
                variants={}
                for mode in ('singing','chords'):
                    result=chords({**trial,'guitar_chord_mode':mode,'guitar_pattern':'auto'},identity,simple,plan=plan)
                    result['report'].update({key:simple['report'][key] for key in
                        ('lower_register','key_preserved','transpose_semitones','octave_changes','register_phrases','shared_melody_register')})
                    result['report']['instrumental_base']='simple-fingerstyle'
                    variants[mode]=result
                for value in (full,simple):
                    if value['report']['melody_retained']!=value['report']['melody_source']:
                        raise ValueError('主旋律未完整保留。')
                # Hand shape first: position shifts and fret height of both
                # fingerstyle scores, then full-score bass loss. Simple drops
                # off-beat source bass on purpose, so its loss is not counted.
                full_loss=(full['report']['bass_source']-full['report']['bass_retained'])/max(1,full['report']['bass_source'])
                rank=(sum(value['report']['fingering_metrics']['window_shifts']*2
                          +value['report']['fingering_metrics']['mean_fret']*8 for value in (full,simple))
                      +full_loss*40,capo)
                candidates.append((rank,dict(full=full,simple=simple,**variants)))
                checks.append(dict(capo=capo,transpose_semitones=-down,playable=True))
            except ValueError as error:
                checks.append(dict(capo=capo,transpose_semitones=-down,playable=False,reason=str(error)))
        if candidates:break
    if not candidates:raise ValueError('四種譜無法共用可彈的 Capo 與調性並完整保留旋律；請校對聲部、音域或手動和弦。')
    result=min(candidates,key=lambda row:row[0])[1]
    for value in result.values():
        value['report'].update(shared_capo=True,shared_capo_checks=checks)
    return result
