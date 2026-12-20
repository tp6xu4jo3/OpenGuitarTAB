# Editor V3 Architecture

Editor V3 uses the V3 document as the authoritative music model. Rendering, playback, persistence, tools, and responsive layout all read from that document; DOM state is never promoted back into music data.

## Data model

`Song -> document -> measures -> events -> notes`

- `model.js` — schema, fractions, IDs, normalization, and document indexes.
- `migrate-v2.js` — one-way loading of older row-based songs into V3. Once a song enters the V3 Store, legacy `rows`, `rhythmRows`, and `rowMeasureCounts` are removed from the live song object.
- `store.js` — owns the current V3 document and emits typed `ChangeSet` updates.
- `commands.js` — pure music-data commands.
- `structure-commands.js` — pure system/measure structure commands.

V2 migration happens when an older song without a V3 document enters a `ScoreStore`. Generic metadata changes such as rename or publish must never reconstruct the V3 document from legacy row data.

## Controllers

- `controller.js` — composition root plus editor interaction coordination for Store, Clipboard, Tools, chord placement, technique selection, renderers, and ribbon integration.
- `tool-session.js` — click-only tool state machine and target-selection state.
- `technique-rules.js` — pure guitar-domain validation before Commands are dispatched.
- `rhythm-grid.js` — pure fractional-time transforms for triplet and 32nd-note regions plus the canonical editable-time projection.
- `structure-controller.js` — system/measure selection, menus, insertion, deletion, and structure drag/drop.
- `view-state.js` — the single owner of edit/score mode and presentation-only density state.
- `playback-controller.js` — playback UI state, lazy playback-index lifetime, playhead/progress, and event scheduling.
- `song-actions.js` — Save and Publish actions.

The production write path remains:

`UI -> Command -> Store -> ChangeSet -> Renderer`

Controller code may coordinate interactions, but it must not create a second data flow or mutate the document outside Commands/Store commits.

## Production rendering

- `renderer.js` — the production `SparseScoreRenderer`. It renders sparse V3 events directly, owns the visible TAB grid, adaptive visual rows, local measure updates, and a document-derived navigation index.
- `notation-renderer.js` — notation/technique/chord overlay rendering. It maintains the V3 document index incrementally from ChangeSets and shares that index with relation rendering.
- `relation-renderer.js` — SVG slide/tie/slur rendering. Relations are Note-ID based and use continuation segments when endpoints cross visual grids/systems.
- `layout.js` — shared adaptive layout for edit and score views. Normal layout wraps source systems responsively; compact score mode packs source-system segments by available width and notation complexity.

Sparse V3 is the only production renderer. The removed Dense Grid modules are not compatibility surfaces and must not be recreated.

Rendering is projection only. Tool targets may read stable IDs and fractional-time attributes emitted by the renderer, but Commands always resolve those targets against the Store document.

## ChangeSet invalidation scopes

`ChangeSet` separates music-data changes from visual-layout changes:

- `measures` — locally re-render the affected measure content and notation.
- `playback` — playback/music content changed. The controller marks the playback index dirty; the renderer does not decide playback invalidation.
- `layoutKind: metrics` — notation spacing complexity changed without changing editable time positions. Adaptive widths may be recomputed for the affected source system.
- `layoutKind: grid` — editable time positions changed, for example triplet or 32nd-note subdivision. The affected source system may need rebuilt visual rows and the navigation/playback timeline topology is dirty.
- `layoutKind: structure` — measure/system structure changed and a broader render is allowed.
- `document` — whole-document replacement/full invalidation.

Ordinary fret entry does not request `metrics` layout work unless the measure's actual spacing complexity changes. For example, changing one ordinary single-digit fret to another is a local measure + playback content update; a change that creates or removes a close pair of multi-digit frets can change layout metrics.

`layoutFrom` is a measure anchor. Notation uses it to identify the affected source system and redraws only that system's current visual segments rather than treating it as a full-document flag.

## Navigation

Keyboard navigation is derived from:

`document.measures -> editableTimesForMeasure()`

The renderer builds an ordered navigation index when grid/document structure changes. Arrow-key movement then uses that index directly; it must not rescan and sort every `.v3-column-target` in the DOM on each key press.

## Playback and audio

- `playback-index.js` — builds the playable timeline directly from V3 fractions and editable times.
- `playback-controller.js` — owns playback-index invalidation/rebuild policy, scheduling, progress, and playhead state.
- `audio-engine.js` — Web Audio scheduling and guitar playback backed by the recorded M4A sample bank with same-string pitch shifting.

Playback invalidation is driven by `ChangeSet.playback`, not render completion. Playback-index rebuilding is lazy: ordinary note-content edits may keep the existing timeline topology for navigation/progress until playback actually needs fresh event/note data, while grid/structure changes mark the timeline topology dirty immediately.

Playback reads V3 Events only; it never reads legacy slots or editor input DOM values.

### Chord-chart melody MIDI timing

A chord arrangement stores one optional `melody` (lightweight MIDI note events) and one optional
`midiBeatScale` directly in the same `song.json`. This scale means *score beats per
source MIDI quarter-note beat*: `0.5` for half-measure/half-time score notation,
`1` for normal timing, or `2` for double notation length. For example:

```json
{ "tempo": 60, "playStyle": "chord", "midiBeatScale": 0.5 }
```

The MIDI importer checks this marker **before** consulting BPM values. If no marker
exists, it reads MIDI tempo metadata (or the SMF standard's implicit 120 BPM) and
automatically chooses `0.5` for MIDI ≈ 2× score BPM, `1` for equal BPM,
or `2` for MIDI ≈ ½ score BPM (within 3.5%). Ambiguous comparisons require
an explicit selection. Variable-tempo MIDIs must first be exported as fixed-BPM
melody tracks because the score playback clock has one BPM.

The importer converts MIDI note `beat` and `duration` **once** to score beats,
then stores them under `melody.notes`; `midiBeatScale` is the persistent
annotation for repeat imports, **not a second runtime multiplier**. Playback
always uses the existing score-BPM clock. If the user changes score BPM from 60
to 61 with `midiBeatScale: 0.5`, the effective melody BPM changes from 120 to
122 automatically, without changing saved note positions, MIDI data, or the
marker. Do not re-detect this ratio on ordinary BPM edits.

## Tools and notation ownership

- `tools.js` — Tool Registry metadata and command factories.
- `tool-session.js` — interaction state only; it never writes song data.
- Note-local behavior belongs in `note.techniques`.
Chord root auditing covers all 12 pitch classes and 18 qualities; the library's
default low-position voicings preserve actual notes rather than fabricating open
strings. For example, C♯ major (C♯, E♯/F, G♯) has no matching open string in
standard EADGBE tuning, so it cannot correctly start at fret 0.

The chord ribbon includes one X/Y composer immediately after the chord
continuous toggle. Drag an existing chord button into X, then drag a root button
(or chord button, using its root) into Y. The completed chip supports the same
click-to-place and pointer-drag-to-score workflow as ordinary chords. Clicking
the chip also opens a compact editor with typed X chord and Y bass note;
both fields also accept chords/root buttons dropped with the existing pointer
drag mechanism, and dragging X retains the chosen library voicing until Apply.
ASCII `#`/`b` and musical accidental spellings are accepted. A slash chord is
stored as `event.chord = {symbol, voicingId, bassRoot}`; the existing
`chord/apply` command creates ordinary six-string `event.notes` with the
selected bass as the real lowest pitch. A requested bass that cannot be
represented using the original voicing while preserving its essential tones is
rejected clearly instead of saving a label that does not match playback.
Normal chords still use the previous `{symbol, voicingId}` representation.

- Event-local notation belongs in `event.marks`.

Strum marks store their direction and **one canonical sounding strength** directly
under the owning event in `song.json`:

```json
{ "id": "mk-1", "type": "strum", "direction": "down", "strength": "strong", "velocity": 104 }
```

`strength` is one of `strong` (強刷), `normal` (一般), `weak` (輕刷), mapped
deterministically to `velocity` 104, 84, 64. An old strum with neither field
normalizes to `normal / 84`. `strength` remains authoritative if the two
stored fields disagree. The editor defaults to normal; right-click a strum
technique marker to change strength. The playback schedule carries the chosen
velocity into the recorded-guitar gain stage; velocity 84 preserves the
historic normal loudness, and rhythm, string order and other techniques stay
unchanged. Arpeggio marks do not get strum-strength fields.
- Grouped rhythm belongs in `measure.groups`.
- Note-to-note notation such as slide/tie/slur belongs in `document.relations`.

A regular up/down arc is both the visual slur and the recorded-guitar articulation;
there are no separate hammer-on/pull-off tools or H/P marks. For an arc whose
target position contains a note on the same string: higher
pitch produces a hammer-on, lower pitch a pull-off, and equal sounding pitch
a tie. An arc ending on an empty position on that string
remains visual-only. Chained arcs schedule their pitch and articulation
envelopes on the first recorded string voice, so the connected notes never
re-trigger the full recorded pick attack. Hammer-ons and pull-offs both start
at the recorded 500 ms body. Hammer-ons retain a rounder tone and a 24 ms
attack; pull-offs retain a brighter 6 ms attack. Ordinary attacks still start
at 20 ms. All anchors and bodies use one shared median-bank RMS reference,
measured after attack and adjusted for constant pitch-shift playback rate;
compensation is bounded at 30 dB and a 0.95 remaining-segment peak.
Slides keep discrete fret steps with half-level motion and full-level target
arrival. Each crossed fret crossfades into its own 500 ms body; missing recorded
frets use only their nearest anchor's constant pitch shift. Crossfades and
attacks shorten to fit rapid fret steps. No single starting recording is
retuned through the entire slide. The last segment retains all 2.5 recorded
seconds of natural tail (shorter in wall time when pitch-shifted upward);
there is no added 600 ms release envelope. A later true same-string attack
or manual stop still takes precedence over that tail.
Explicit slides retain precedence
on overlapping note pairs, and unconnected notes remain normally plucked.
Adding or deleting an arc invalidates the playback index immediately.
The original 42 recorded three-second guitar samples remain the single guitar
sound source; the native sample decay is not artificially extended.

Artificial harmonics keep the actual fretted note in `note.fret`; harmonic metadata stores its own `touchFret`. Sweep symbols derive their span from the event's real notes. Fractional rhythm is authoritative in V3 and is scheduled directly by playback.

## Auto chord labels and simulation balance

Hand-entered fret positions are projected to pitch classes in `chord-library.js`;
the notation renderer derives a label only if the sounding set exactly matches
**one** library chord definition. Octave duplication and fingering position do
not affect the label. An inversion appends its actual lowest note, e.g.
`C/G` or `C♯/G♯`. Ambiguous sets such as C6/Am7 remain unlabelled rather
than guessing. This is a view-only derivation from `event.notes`: it does
not write new song JSON fields or override explicit `event.chord.symbol`
chosen through the existing palette and X/Y composer.

Recorded guitar simulation is permanently set to -8 dB at the independent
guitar bus, whether melody is on or off. A single guitar-only high-shelf EQ
(-3 dB above roughly 3 kHz) and a gentle 10.5 kHz note lowpass tame the
recorded sample's brittle edge without altering its source or the MIDI synth.
The MIDI melody's own +10 dB base gain, low-note compensation, and the master
chain remain unchanged.

For ordinary 4/4 rhythmic notation, adjacent attacks on the beat and the
following eighth-note offbeat display as a beamed eighth pair even when the
offbeat stroke's stored sustain is longer. This display-only interpretation
keeps the 11011100 strum pattern grouped as 11 | 01 | 11 | 00; stored
event durations and playback timing remain unchanged, as do explicit
tuplet/subdivision group rules.

## Migration boundary

The only legacy direction is:

`older stored song -> migrate-v2 -> V3 Store`

After Store creation, there is no production V3-to-Dense-Grid compatibility projection and no legacy grid renderer. DOM or legacy row structures must never silently overwrite the V3 Store.

## Structural rule

Do not add runtime monkey patches, wrapper overrides, duplicate renderer/data paths, or modules named as emergency interception layers. Fix the owning module and preserve a single clear flow. In particular, removed Dense Grid modules such as `grid-renderer.js`, `grid-geometry.js`, `grid-navigation.js`, `input-controller.js`, `legacy-grid-compat.js`, and `presentation.js` must stay removed.

Avoid new cross-module `window.*` APIs when a direct module dependency fits. Existing global bridges are transition/application integration surfaces only and must not become a second source of truth.
