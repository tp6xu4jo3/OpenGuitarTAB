from pathlib import Path
import json
import mido
from .rhythm import prepare
from .metrical import measures
from .beatgrid import build_map
from .melody import assign as assign_melody


def clear_retired_analysis(document):
    for key in ('downbeat_analysis', 'downbeat_edit', 'meter_analysis', 'structure',
                'align_accompaniment', 'timeline_alignment'):
        document.pop(key, None)
    document['settings'].pop('neural_downbeats', None)



def midi(path, notes, bpm, pedals=None, quantized=False, meter_map=None):
    mid = mido.MidiFile(ticks_per_beat=480)
    track = mido.MidiTrack()
    mid.tracks.append(track)
    track.append(mido.MetaMessage('set_tempo', tempo=mido.bpm2tempo(bpm), time=0))
    track.append(mido.Message('program_change', program=0, time=0))
    events = []
    for change in meter_map or []:
        num,den=map(int,change['meter'].split('/'))
        events.append((round(change['start_beat']*480),-1,mido.MetaMessage('time_signature',numerator=num,denominator=den,
                       clocks_per_click=24 if den==4 else 12,notated_32nd_notes_per_beat=8)))
    for n in notes:
        if not n.get('enabled', True):
            continue
        start = n['score_start'] if quantized else n['onset'] * bpm / 60
        end = n['score_end'] if quantized else n['offset'] * bpm / 60
        events.extend([(round(start * 480), 1, mido.Message('note_on', note=n['pitch'], velocity=n['velocity'])),
                       (round(end * 480), 0, mido.Message('note_off', note=n['pitch'], velocity=0))])
    for pedal in pedals or []:
        for key, value in [('onset_time', 127), ('offset_time', 0)]:
            events.append((round(pedal[key] * bpm / 60 * 480), 0,
                           mido.Message('control_change', control=64, value=value)))
    previous = 0
    for tick, _, msg in sorted(events, key=lambda x: (x[0], x[1])):
        msg.time = max(0, tick - previous)
        previous = tick
        track.append(msg)
    mid.save(str(path))


def export_snapshot(folder, document):
    """Rebuild output files from saved positions, without re-detecting the rhythm."""
    folder = Path(folder)
    settings = document['settings']
    for group in document.get('arpeggios') or []:group['direction']='up'
    clear_retired_analysis(document)
    document.pop('pending_exports', None)
    document.pop('hand_analysis', None)
    for collection in ('notes', 'quantized_notes'):
        for item in document.get(collection, []):
            item.pop('hand', None)
    document.setdefault('duration_mode', 'fixed32')
    document['melody_analysis'] = assign_melody(document['quantized_notes'], document.get('role_edits'))
    prepared = [{**n, 'score_end': n.get('original_score_end', n['score_end'])}
                for n in document['quantized_notes']]
    short = [{**n, 'score_end': n['score_start'] + .125, 'rhythm': '32nd'} for n in prepared]
    document['quantized_notes'] = short if document['duration_mode'] == 'fixed32' else prepared
    midi(folder / 'performance.mid', document['notes'], settings['bpm'], document.get('pedals'))
    for suffix, notes in [('', prepared), ('-32', short)]:
        midi(folder / f'score{suffix}.mid', notes, settings['bpm'], quantized=True,
             meter_map=settings.get('meter_map'))
    export_melody_midi(folder, document)
    document['export_schema'] = 2
    (folder / 'debug.json').write_text(json.dumps(document, ensure_ascii=False, indent=2), encoding='utf-8')
    return document


def export_melody_midi(folder, document):
    """Use saved score positions and final voice assignments, with original lengths."""
    melody = [{**n, 'score_end': n.get('original_score_end', n['score_end'])}
              for n in document['quantized_notes'] if n.get('role') == 'melody']
    settings = document['settings']
    midi(Path(folder) / 'score-melody.mid', melody, settings['bpm'], quantized=True,
         meter_map=settings.get('meter_map'))
    short = [{**n, 'score_end': n['score_start'] + .125} for n in melody]
    midi(Path(folder) / 'score-melody-32.mid', short, settings['bpm'], quantized=True,
         meter_map=settings.get('meter_map'))


def export_all(folder, document):
    """Quantize a fresh transcription without inferring a musical first beat.

    Existing documents retain their audio/score coordinate system. Manual score
    corrections use export_snapshot instead, so applying cannot move other notes.
    """
    settings = document['settings']
    clear_retired_analysis(document)
    settings.setdefault('estimated_bpm', settings['bpm'])
    settings['bpm'] = max(30, min(300, int(round(settings['bpm']))))
    settings['grid'] = 16
    if 'beat_map' not in settings:
        settings['beat_map'] = build_map(settings, document['notes'])
    settings.setdefault('locked_score_origin', document.get('score_origin_beats', 0))
    prepared, origin = prepare(document['notes'], settings, document.get('score_edits'))
    document['score_origin_beats'] = origin
    for note in prepared:
        note['original_score_end'] = note['score_end']
    document['quantized_notes'] = prepared
    timeline = document.get('meter_edits') or [{'start_beat': 0, 'meter': settings['meter']}]
    settings['meter_map'] = timeline
    document['measures'] = measures(timeline, max((n['score_end'] for n in prepared), default=4))
    return export_snapshot(folder, document)
