from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from threading import Lock, Event
import json
import logging
import uuid
import shutil
import subprocess
from subprocess import Popen
import sys
import os
import math
import re
import asyncio
from time import monotonic
from contextlib import asynccontextmanager
from typing import Literal
from fastapi import FastAPI, UploadFile, File, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.background import BackgroundTask
from pydantic import BaseModel, Field, model_validator, field_validator
from piano import SESSION_ROOT, cleanup_session
from piano import ai_runtime
from piano.job_worker import write_state, read_state
from piano.export import export_all, export_snapshot, export_melody_midi
from piano.project import pack as pack_project, unpack as unpack_project, MAX_UPLOAD
from piano.guitar import (arrange as arrange_guitar, range_preview as guitar_range_preview, half_time as guitar_half_time,
                         normalize_guitar_rhythm, thirty_second_groups, timeline_measures,
                         half_measure_specs, trim_empty_pickups, complete_first_measure, validate_canonical, VERSION as GUITAR_VERSION)
from piano.melody import assign as assign_melody
import hashlib
from piano.song_metadata import ensure as ensure_song_metadata, required_name, export_filename
from piano.score_library import ScoreLibrary, LibraryError, LIBRARY_DIRNAME
from buildinfo import fingerprint as build_fingerprint
from piano.presence import Presence
import appenv

ROOT = appenv.RESOURCES
DATA = SESSION_ROOT / 'jobs'
DATA.mkdir(exist_ok=True)
library_root = appenv.library_dir()
legacy_root = ROOT / '曲譜庫'
if not appenv.FROZEN and not library_root.exists() and legacy_root.is_dir():
    try:
        legacy_root.rename(library_root)
    except OSError:
        library_root = legacy_root
library_root.mkdir(parents=True, exist_ok=True)
library = ScoreLibrary(library_root)
# 啟動當下的程式版本，供啟動器比對；EXE 用版本號
BUILD = appenv.VERSION if appenv.FROZEN else build_fingerprint()


@asynccontextmanager
async def lifespan(application):
    try:
        yield
    finally:
        # Finish cancellation before removing files used by a worker.
        with lock:
            for event in cancel_events.values():
                event.set()
        await asyncio.to_thread(executor.shutdown, wait=True)
        cleanup_session()


app = FastAPI(title='Piano Notes', lifespan=lifespan)
# Only public resources are shared with the desktop application.
for folder in ('src', 'styles', 'assets'):
    app.mount(f'/static/ogt/{folder}', StaticFiles(directory=ROOT / 'web' / folder), name=f'ogt-{folder}')
app.mount('/static', StaticFiles(directory=ROOT / 'static'), name='static')
jobs = {}
cancel_events = {}
executor = ThreadPoolExecutor(max_workers=1)
lock = Lock()
@app.post('/api/shutdown', status_code=202)
async def shutdown_server(request: Request):
    # A custom header prevents a cross-site form from stopping this local service.
    if request.headers.get('X-Piano-Control') != 'shutdown':
        raise HTTPException(403, '請使用程式內的關閉按鈕')
    shutdown = getattr(app.state, 'shutdown_callback', None)
    if shutdown is None:
        raise HTTPException(503, '此啟動方式不支援關閉，請關閉伺服器視窗')

    return JSONResponse({'stopping': True}, status_code=202,
                        background=BackgroundTask(stop_server))


def stop_server():
    shutdown = getattr(app.state, 'shutdown_callback', None)
    if shutdown is None:
        return
    with lock:
        for event in cancel_events.values():
            event.set()
    shutdown()


# 所有分頁（樂譜庫、AI 編譜）都關閉後自動關閉伺服器；只在由 run_server 啟動時啟用。
presence = Presence(stop_server)


async def presence_client(request: Request):
    # sendBeacon 以 text/plain 送出，避免跨來源預檢；內容就是頁面的 client id。
    return (await request.body()).decode('utf-8', 'ignore').strip()


@app.post('/api/presence', status_code=204)
async def presence_beat(request: Request):
    if getattr(app.state, 'shutdown_callback', None) is not None:
        presence.beat(await presence_client(request))
        presence.start()


@app.post('/api/presence/leave', status_code=204)
async def presence_leave(request: Request):
    presence.leave(await presence_client(request))


@app.middleware('http')
async def local_only(request: Request, call_next):
    # Browser-driven writes must originate from our localhost page.
    from urllib.parse import urlparse
    host = request.headers.get('host', '').split(':')[0]
    origin = request.headers.get('origin')
    if host not in ('127.0.0.1', 'localhost', 'testserver'):
        from fastapi.responses import JSONResponse
        return JSONResponse({'detail': '僅允許本機連線'}, status_code=403)
    if origin and urlparse(origin).netloc != request.headers.get('host'):
        from fastapi.responses import JSONResponse
        return JSONResponse({'detail': '不允許跨網站請求'}, status_code=403)
    # 視窗版：只有程式自己的視窗（持有本次啟動的金鑰）能使用本機服務
    token = getattr(app.state, 'desktop_token', None)
    if token:
        import hmac
        from fastapi.responses import JSONResponse, RedirectResponse
        given = request.query_params.get('ogt')
        if given is not None and hmac.compare_digest(given, token):
            response = RedirectResponse(request.url.path or '/', status_code=303)
            response.set_cookie('ogt_desktop', token, httponly=True, samesite='lax')
            return response
        if not hmac.compare_digest(request.cookies.get('ogt_desktop', ''), token):
            return JSONResponse({'detail': '請從 OpenGuitarTAB 視窗開啟'}, status_code=403)
    response = await call_next(request)
    if request.url.path.startswith('/static/'):
        response.headers['Cache-Control'] = 'no-cache'
    return response


class Settings(BaseModel):
    bpm: float = Field(ge=30, le=300, allow_inf_nan=False)
    meter: Literal['2/4','3/4','4/4','5/4','7/4','3/8','4/8','5/8','6/8','7/8']
    anchor: float = Field(ge=0, le=600, allow_inf_nan=False)
    grid: Literal[8, 16, 32]
    tolerance_ms: float = Field(ge=0, le=250, allow_inf_nan=False)


class Note(BaseModel):
    id: str = Field(max_length=80)
    pitch: int = Field(ge=21, le=108)
    onset: float = Field(ge=0, le=600, allow_inf_nan=False)
    offset: float = Field(gt=0, le=600, allow_inf_nan=False)
    velocity: int = Field(ge=1, le=127)
    enabled: bool = True

    @model_validator(mode='after')
    def order(self):
        if self.offset <= self.onset:
            raise ValueError('結束時間必須晚於起始時間')
        return self


class Edit(BaseModel):
    settings: Settings
    notes: list[Note] = Field(max_length=30000)


class Correction(BaseModel):
    start_beat: float = Field(ge=0, le=3010, allow_inf_nan=False)
    end_beat: float = Field(gt=0, le=3010, allow_inf_nan=False)
    confirmed: bool = False
    deleted: bool = False
    follow_melody_id: str | None = Field(default=None,max_length=80)

    @model_validator(mode='after')
    def order(self):
        if self.end_beat <= self.start_beat:
            raise ValueError('結束必須晚於開始')
        if any(abs(value * 8 - round(value * 8)) > 1e-6 for value in (self.start_beat, self.end_beat)):
            raise ValueError('起止位置必須對齊十六分或三十二分格線')
        return self


class MeterChange(BaseModel):
    start_beat: float = Field(ge=0,le=3010,allow_inf_nan=False)
    meter: Literal['2/4','3/4','4/4','5/4','7/4','3/8','4/8','5/8','6/8','7/8']

    @model_validator(mode='after')
    def grid(self):
        if abs(self.start_beat*8-round(self.start_beat*8))>1e-6:raise ValueError('拍號起點須在32分格線')
        return self


class ManualSection(BaseModel):
    kind: Literal['intro','verse','prechorus','interlude','chorus','bridge','outro']
    start_beat: float = Field(ge=0,le=3010,allow_inf_nan=False)
    end_beat: float = Field(gt=0,le=3010,allow_inf_nan=False)

    @model_validator(mode='after')
    def bounds(self):
        if self.end_beat <= self.start_beat or any(abs(x*8-round(x*8))>1e-6 for x in (self.start_beat,self.end_beat)):
            raise ValueError('段落起止須依32分格線且結束晚於開始')
        return self


class ChordOverride(BaseModel):
    start_beat: float = Field(ge=0,le=3010,allow_inf_nan=False)
    end_beat: float = Field(gt=0,le=3010,allow_inf_nan=False)
    root: int | None = Field(default=None,ge=0,le=11)
    quality: Literal['','m','7','maj7','m7','dim','sus2','sus4'] = ''
    bass: int | None = Field(default=None,ge=0,le=11)

    @model_validator(mode='after')
    def bounds(self):
        if self.end_beat <= self.start_beat or any(abs(x*8-round(x*8))>1e-6 for x in (self.start_beat,self.end_beat)):
            raise ValueError('和弦區間須依32分格線且結束晚於開始')
        if self.root is None and self.bass is not None:
            raise ValueError('N.C. 不可指定轉位低音')
        if self.root is not None and self.bass is not None:
            from piano.harmony import QUALITIES
            if (self.bass-self.root)%12 not in QUALITIES[self.quality]:
                raise ValueError('目前只支援和弦內音的轉位低音')
        return self


class NameFields(BaseModel):
    guitar_score_type: Literal['fingerstyle','chord'] | None = None
    guitar_chord_mode: Literal['singing','chords'] | None = None
    guitar_pattern: Literal['auto','strum','fingerpick','bass+chord','sparse'] | None = None
    chord_overrides: list[ChordOverride] | None = Field(default=None,max_length=2000)
    name: str | None = Field(default=None,max_length=300)
    arrangementName: str | None = Field(default=None,max_length=300)

    @field_validator('name','arrangementName')
    @classmethod
    def names_required(cls, value, info):
        return required_name(value, '曲名' if info.field_name=='name' else '譜名') if value is not None else value


class SnapshotNote(Note):
    score_start: float = Field(ge=0, le=3010, allow_inf_nan=False)
    score_end: float = Field(gt=0, le=3011, allow_inf_nan=False)
    original_score_end: float = Field(gt=0, le=3010, allow_inf_nan=False)
    role: Literal['melody', 'bass', 'accompaniment'] = 'accompaniment'
    review: bool = False

    @model_validator(mode='after')
    def score_order(self):
        if self.score_end <= self.score_start or self.original_score_end <= self.score_start:
            raise ValueError('專案音符起止位置無效')
        return self


class ArpeggioGroup(BaseModel):
    id: str = Field(min_length=1,max_length=100)
    note_ids: list[str] = Field(min_length=2,max_length=30000)
    melody_id: str
    direction: Literal['up'] = 'up'

    @field_validator('direction',mode='before')
    @classmethod
    def upward(cls,value):
        return 'up' if value=='down' else value


def validate_arpeggios(groups, ids):
    seen=set();names=set()
    for group in groups or []:
        members=set(group.note_ids)
        if (group.id in names or len(members)!=len(group.note_ids) or not members.issubset(ids)
                or group.melody_id not in members or seen&members):
            raise ValueError('琶音群組重複、重疊或引用不存在的音符。')
        seen.update(members);names.add(group.id)


class Corrections(NameFields):
    arpeggios: list[ArpeggioGroup] | None = Field(default=None,max_length=3000)
    score_baseline: dict[str, Correction] | None = Field(default=None, max_length=30000)
    manual_sections: list[ManualSection] | None = Field(default=None,max_length=1000)
    edits: dict[str, Correction] = Field(max_length=30000)
    score_notes: list[SnapshotNote] | None = Field(default=None, max_length=30000)
    duration_mode: Literal['original', 'fixed32'] = 'original'
    meter_edits: list[MeterChange] | None = Field(default=None,max_length=1000)
    role_edits: dict[str,Literal['melody','bass','accompaniment']] | None = Field(default=None,max_length=30000)
    follow_melody: bool = True
    artist: str | None = Field(default=None,max_length=200)
    album: str | None = Field(default=None,max_length=200)
    guitar_half_time: bool | None = None
    guitar_first_attack_only: bool | None = None
    guitar_lower_register: bool | None = None
    guitar_bass_mode: Literal['full','simple'] | None = None

    @model_validator(mode='after')
    def timeline(self):
        if self.manual_sections is not None and any(b.start_beat<a.end_beat for a,b in zip(self.manual_sections,self.manual_sections[1:])):
            raise ValueError('手動段落須依起點排列且不可重疊')
        if self.meter_edits is not None and any(b.start_beat<=a.start_beat for a,b in zip(self.meter_edits,self.meter_edits[1:])):
            raise ValueError('拍號時間軸須依起點排列且不可重複')
        return self


class SongMetadata(NameFields):
    artist: str = Field(default='',max_length=200)
    album: str = Field(default='',max_length=200)
    guitar_half_time: bool | None = None
    guitar_first_attack_only: bool | None = None
    guitar_lower_register: bool | None = None
    guitar_bass_mode: Literal['full','simple'] | None = None


class ProjectView(BaseModel):
    volume: int = Field(default=100, ge=0, le=400)
    note_view: Literal['all', 'melody'] = 'all'
    play_voice: Literal['all', 'melody'] = 'all'
    roll_zoom: float = Field(default=150, ge=60, le=600, allow_inf_nan=False)
    pitch_zoom: float = Field(default=1, ge=.5, le=3, allow_inf_nan=False)
    fit_pitch: bool = False
    scroll_left: float = Field(default=0, ge=0, le=10_000_000, allow_inf_nan=False)
    scroll_top: float = Field(default=0, ge=0, le=10_000_000, allow_inf_nan=False)


def validate_project(document, folder):
    if not isinstance(document, dict) or document.get('export_schema') != 2:
        raise ValueError('專案格式不符')
    # Reject non-finite values even in preserved analysis metadata.
    json.dumps(document, allow_nan=False)
    model = Edit.model_validate(document)
    originals = {n.id: n for n in model.notes}
    if len(originals) != len(model.notes):
        raise ValueError('專案音符 ID 重複')
    changes = Corrections.model_validate({**document, 'edits': document.get('score_edits', {})})
    ids = set(originals)
    validate_arpeggios(changes.arpeggios,ids)
    if not set(changes.edits).issubset(ids) or not set(changes.role_edits or {}).issubset(ids):
        raise ValueError('專案修改引用不存在的音符')
    for key, edit in changes.edits.items():
        if edit.follow_melody_id is not None and (edit.follow_melody_id not in ids or edit.follow_melody_id == key):
            raise ValueError('專案伴奏連結無效')
    quantized = document.get('quantized_notes')
    if not isinstance(quantized, list) or len(quantized) > 30000:
        raise ValueError('專案音符數量無效')
    seen = set()
    for raw in quantized:
        note = SnapshotNote.model_validate(raw)
        if note.id not in originals or note.id in seen or note.pitch != originals[note.id].pitch:
            raise ValueError('專案音符資料不一致')
        seen.add(note.id)
    settings = document['settings']
    meters = set(MeterChange.model_fields['meter'].annotation.__args__)
    for row in settings.get('meter_map', []):
        if row.get('meter') not in meters or not isinstance(row.get('start_beat'), (int, float)) or not 0 <= row['start_beat'] <= 3010:
            raise ValueError('專案拍號無效')
    if document.get('measures') is not None:
        timeline_measures(document)
    mapping = settings.get('beat_map')
    if mapping:
        times, positions = mapping['times'], mapping['positions']
        if not 2 <= len(times) == len(positions) <= 10000 or any(b <= a for values in (times, positions) for a, b in zip(values, values[1:])):
            raise ValueError('專案節拍格線無效')
    for key in ('beat_times',):
        if len(settings.get(key, [])) > 10000:
            raise ValueError('專案節拍資料過大')
    for pedal in document.get('pedals', []):
        if not 0 <= pedal['onset_time'] < pedal['offset_time'] <= 600:
            raise ValueError('專案踏板資料無效')
    title = document.get('title')
    if not isinstance(title, str) or not 1 <= len(title) <= 300:
        raise ValueError('專案曲名無效')
    duration = document.get('duration')
    if not isinstance(duration, (int, float)) or not math.isfinite(duration) or not .25 <= duration <= 600:
        raise ValueError('專案音訊長度無效')
    import soundfile as sf
    audio = sf.info(folder / 'audio.wav')
    if audio.format != 'WAV' or audio.samplerate != 16000 or audio.channels != 1 or abs(audio.duration - duration) > .02:
        raise ValueError('專案原始音源不符')
    if any(n.offset > duration + .001 for n in model.notes):
        raise ValueError('專案音符超過音訊長度')


@app.post('/api/jobs/{job_id}/project')
def project_download(job_id: str, view: ProjectView):
    folder = folder_for(job_id)
    if not (folder / 'debug.json').exists() or not (folder / 'audio.wav').exists():
        raise HTTPException(409, '專案尚未就緒')
    archive = folder / f'project-{uuid.uuid4()}.zip'
    try:
        with lock:
            document = pack_project(folder, archive, view.model_dump())
        return FileResponse(archive, filename=export_filename(document,'ogtab'),
                            media_type='application/zip', background=BackgroundTask(archive.unlink, missing_ok=True))
    except BaseException:
        archive.unlink(missing_ok=True)
        raise


class SaveProject(BaseModel):
    view: ProjectView
    relative: str = Field(min_length=1, max_length=512)
    overwrite: bool = False


def project_destination(relative):
    parts = relative.split('/')
    for part in parts:
        if (not part or part.startswith('.') or part.endswith((' ', '.'))
                or re.search(r'[<>:"\\|?*\x00-\x1f]', part)
                or Path(part).is_reserved()):
            raise HTTPException(400, '資料夾或檔名無效')
    root = library.root.resolve()
    target = root.joinpath(*parts)
    if target.suffix.lower() != '.ogtab' or target.resolve() != target or not target.resolve().is_relative_to(root):
        raise HTTPException(400, '請選擇樂譜庫內的 .ogtab 路徑')
    return target


@app.post('/api/jobs/{job_id}/save-project')
def save_project(job_id: str, data: SaveProject):
    target = project_destination(data.relative)
    folder = folder_for(job_id)
    if not all((folder / name).is_file() for name in ('debug.json', 'audio.wav')):
        raise HTTPException(409, '專案尚未就緒')
    temp = target.with_name(f'.{uuid.uuid4().hex}.tmp')
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        with lock:
            if target.exists() and not data.overwrite:
                raise HTTPException(409, '同名專案已存在')
            pack_project(folder, temp, data.view.model_dump())
            if data.overwrite:
                temp.replace(target)
            else:
                if os.name == 'nt':
                    temp.rename(target)
                else:
                    os.link(temp, target)
        return {'relative': data.relative}
    except OSError as exc:
        raise HTTPException(400, '無法寫入指定位置，請檢查檔名或權限') from exc
    finally:
        temp.unlink(missing_ok=True)


@app.post('/api/projects/open')
async def project_open(file: UploadFile = File(...)):
    if not (file.filename or '').lower().endswith(('.ogtab', '.pianoproject')):
        await file.close()
        raise HTTPException(400, '請選擇 .ogtab 專案檔（也支援舊 .pianoproject）')
    job_id = str(uuid.uuid4())
    with lock:
        busy = any(j['status'] in ('queued', 'running', 'uploading', 'cancelling', 'importing') for j in jobs.values())
        if not busy:
            jobs[job_id] = {'status': 'importing', 'message': '開啟專案', 'progress': 0}
    if busy:
        await file.close()
        raise HTTPException(409, '請先完成或取消目前轉譜')
    folder = DATA / job_id
    source = folder / 'project.zip'
    try:
        folder.mkdir()
        total = 0
        with source.open('wb') as writer:
            while chunk := await file.read(1024 * 1024):
                total += len(chunk)
                if total > MAX_UPLOAD:
                    raise HTTPException(413, '專案檔上限 128 MB')
                writer.write(chunk)
        if total == 0:
            raise HTTPException(422, '專案檔是空檔（0 bytes），請重新另存完整專案')
        def restore():
            document, view = unpack_project(source, folder)
            ensure_song_metadata(document)
            validate_project(document, folder)
            view = ProjectView.model_validate(view).model_dump()
            export_snapshot(folder, document)
            return document, view
        document, view = await asyncio.to_thread(restore)
        state = {'status': 'done', 'message': '專案已開啟', 'progress': 100}
        with lock:
            jobs[job_id] = state
        write_state(folder, state, 'job-status.json')
        source.unlink()
        return {'id': job_id, 'document': document, 'view': view}
    except BaseException as error:
        with lock:
            jobs.pop(job_id, None)
        if folder.resolve().parent == DATA.resolve():
            shutil.rmtree(folder, ignore_errors=True)
        if isinstance(error, HTTPException):
            raise
        if isinstance(error, (KeyboardInterrupt, SystemExit, asyncio.CancelledError)):
            raise
        raise HTTPException(422, '無法開啟專案：檔案損壞、版本不符或資料無效') from error
    finally:
        await file.close()


def folder_for(job_id):
    try:
        if str(uuid.UUID(job_id)) != job_id:
            raise ValueError()
    except ValueError:
        raise HTTPException(404, '找不到轉譜')
    folder = DATA / job_id
    if not folder.is_dir():
        raise HTTPException(404, '找不到轉譜')
    return folder


def execute(job_id, source, folder, title):
    event = cancel_events[job_id]
    process = None
    state = {'status': 'error', 'message': '轉譜意外中斷', 'progress': 0}
    try:
        if not event.is_set():
            with (folder / 'worker.log').open('wb') as log:
                process = Popen(ai_runtime.worker_command(str(source), str(folder), title), cwd=ROOT,
                                           env=ai_runtime.worker_env(), stdout=log, stderr=log,
                                           creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
                while True:
                    if event.is_set():
                        stop_worker(process)
                        break
                    path = folder / 'worker-status.json'
                    if path.exists():
                        state = read_state(folder)
                        # Only the controller publishes terminal states after process exit.
                        if state['status'] == 'running':
                            with lock:
                                if not event.is_set():
                                    jobs[job_id] = state
                    if process.poll() is not None:
                        break
                    event.wait(.2)
                if not event.is_set() and process.returncode != 0 and state['status'] != 'error':
                    state = {'status': 'error', 'message': '辨識程序失敗，請重新轉譜', 'progress': 0}
                if not event.is_set() and process.returncode == 0:
                    state = read_state(folder)
    except Exception as error:
        logging.exception('Transcription failed')
        if process and process.poll() is None:
            stop_worker(process)
        state = {'status': 'error', 'message': str(error), 'progress': 0}
    finally:
        with lock:
            if event.is_set():
                state = {'status': 'cancelled', 'message': '已取消轉譜', 'progress': jobs[job_id].get('progress', 0)}
                for name in ('performance.mid', 'score.mid', 'score-32.mid', 'score-melody.mid', 'score-melody-32.mid', 'debug.json'):
                    (folder / name).unlink(missing_ok=True)
            jobs[job_id] = state
            write_state(folder, state, 'job-status.json')
            cancel_events.pop(job_id, None)


def stop_worker(process):
    if process.poll() is not None:
        return
    if os.name == 'nt':
        # Also stop a currently decoding FFmpeg child on Windows.
        try:
            subprocess.run(['taskkill', '/PID', str(process.pid), '/T', '/F'],
                           capture_output=True, timeout=10, creationflags=subprocess.CREATE_NO_WINDOW)
        except subprocess.TimeoutExpired:
            pass
    if process.poll() is None:
        process.kill()
    process.wait(timeout=10)


@app.get('/OpenGuitarTABicon.ico')
def library_icon():
    return FileResponse(ROOT / 'OpenGuitarTABicon.ico', media_type='image/x-icon')


# 線上區是網站的鏡像：直接開啟 openguitartab.vercel.app（登入與 Google Drive 都由網站處理）
ONLINE_PAGES = {'online': '/#/catalog', 'mine': '/#/library'}


def desktop_page(source, page):
    studio = page == 'studio'
    nav = (ROOT / 'static' / 'navigation.html').read_text(encoding='utf-8')
    nav = nav.replace('{logo}', '/static/ogt/OpenGuitarTABAI.png' if studio else '/OpenGuitarTABicon.ico')
    nav = nav.replace('{brand}', 'OpenGuitarTAB AI' if studio else 'OpenGuitarTAB')
    nav = nav.replace('{close}', '<button id="closeTools" class="secondary icon-button mobile-only" data-icon="x">關閉工具</button>' if studio else '')
    nav = nav.replace(f'data-page="{page}"', f'data-page="{page}" aria-current="page" id="catalogNavButton"')
    nav = nav.replace('href="/online#/catalog"', f'href="{appenv.WEBSITE_URL}{ONLINE_PAGES["online"]}"')
    nav = nav.replace('href="/my-library"', f'href="{appenv.WEBSITE_URL}{ONLINE_PAGES["mine"]}"')
    source = source.replace('<!-- desktop-navigation -->', nav)
    return source.replace('</body>', '<script type="module" src="/static/ogt/src/shared-navigation.js"></script></body>')


@app.get('/about')
def about_page():
    import html
    source = (ROOT / 'static' / 'about.html').read_text(encoding='utf-8')
    source = source.replace('{version}', appenv.VERSION).replace('{website}', appenv.WEBSITE_URL)
    source = source.replace('{library}', html.escape(str(library.root)))
    return HTMLResponse(desktop_page(source, 'about'), headers={'Cache-Control': 'no-store'})


@app.get('/privacy.html')
def privacy_page():
    # 與網站共用的隱私權政策（web/privacy.html）
    return FileResponse(ROOT / 'web' / 'privacy.html', media_type='text/html', headers={'Cache-Control': 'no-store'})


@app.get('/api/desktop')
def desktop_config():
    return {'website': appenv.WEBSITE_URL, 'library': str(library.root), 'version': appenv.VERSION,
            'desktop': bool(getattr(app.state, 'desktop_token', None))}


@app.get('/my-library')
@app.get('/online')
def online_mirror(request: Request):
    from fastapi.responses import RedirectResponse
    page = 'online' if request.url.path == '/online' else 'mine'
    return RedirectResponse(appenv.WEBSITE_URL + ONLINE_PAGES[page], status_code=302)


@app.get('/')
def library_index():
    source = (ROOT / 'static' / 'ogt' / 'index.html').read_text(encoding='utf-8')
    source = source.replace('{libraryRoot}', library.root.name)
    return HTMLResponse(desktop_page(source, 'local'), headers={'Cache-Control': 'no-store'})


def library_call(action, *args):
    try:
        return action(*args)
    except LibraryError as error:
        raise HTTPException(error.status, str(error))


@app.get('/api/library')
def library_list():
    return {'songs': library_call(library.list)}


@app.get('/api/library/projects/{project_id}')
def library_project(project_id: str):
    path = library_call(library.project_path, project_id)
    from urllib.parse import quote
    return FileResponse(path, filename=path.name, media_type='application/octet-stream',
                        headers={'X-Project-Path': quote(path.relative_to(library.root).as_posix())})


@app.get('/api/library/{file_id}')
def library_load(file_id: str):
    return {'song': library_call(library.load, file_id)}


@app.put('/api/library/{file_id}')
async def library_save(file_id: str, request: Request):
    return {'song': library_call(library.save, file_id, await request.json())}


@app.post('/api/library')
async def library_create(request: Request):
    body = await request.json()
    if not isinstance(body, dict) or not isinstance(body.get('song'), dict):
        raise HTTPException(422, '缺少曲譜')
    return {'song': library_call(library.create, body['song'], bool(body.get('overwrite')))}


@app.delete('/api/library/{file_id}')
def library_delete(file_id: str):
    return library_call(library.delete, file_id)


@app.get('/studio')
def index():
    # A browser may cache each classic script independently. Content versions
    # ensure app.js never loads with an older melody-edit.js after an update.
    source = (ROOT / 'static' / 'index.html').read_text(encoding='utf-8')
    source = desktop_page(source, 'studio')
    def asset(match):
        url = match.group(0)
        digest = hashlib.sha256((ROOT / url.lstrip('/')).read_bytes()).hexdigest()[:12]
        return f'{url}?v={digest}'
    source = re.sub(r'/static/[\w.-]+\.(?:js|css)(?=["\'])', asset, source)
    return HTMLResponse(source, headers={'Cache-Control': 'no-store'})


@app.get('/api/health')
def health():
    device = ai_runtime.device()
    return {'model_ready': ai_runtime.ready(), 'ai_install': ai_runtime.state(), 'ai_progress': ai_runtime.progress(), 'gpu_upgrade': ai_runtime.gpu_upgrade(),
            'ffmpeg_ready': bool(appenv.ffmpeg()), 'engine': 'ByteDance piano / ' + ('GPU' if device['kind'] == 'cuda' else 'CPU'),
            'device': device['name'], 'app': 'OpenGuitarTAB AI', 'editing_version': 7, 'build': BUILD}


@app.get('/api/ai/plan')
def ai_plan(refresh: bool = False):
    # 列出每一項要下載什麼、本機已有什麼、能否套用（會執行偵測，需數秒）
    return ai_runtime.plan(refresh)


@app.get('/api/ai/status')
def ai_status():
    return ai_runtime.status()


@app.post('/api/ai/install')
async def install_ai(request: Request):
    if (request.headers.get('origin') != 'http://127.0.0.1:' + str(request.url.port)
            or request.url.hostname != '127.0.0.1' or request.headers.get('x-ogt-install') != '1'):
        raise HTTPException(403, '僅允許從本機編譜頁面安裝')
    try:
        body = await request.json()
    except ValueError:
        body = {}
    choices = body.get('choices') if isinstance(body, dict) else None
    if choices is not None and not (isinstance(choices, dict) and all(isinstance(k, str) and isinstance(v, str) for k, v in choices.items())):
        raise HTTPException(422, '安裝選項格式不正確')
    # 只接受安裝清單中列出的選項，避免頁面指定任意路徑
    allowed = {item['id']: {option['value'] for option in item['options']} for item in ai_runtime.plan()['items']}
    for key, value in (choices or {}).items():
        if value not in allowed.get(key, set()):
            raise HTTPException(422, f'不支援的安裝選項：{key}')
    return ai_runtime.install(choices)


@app.post('/api/transcribe')
async def transcribe(file: UploadFile = File(...)):
    suffix = Path(file.filename or '').suffix.lower()
    if suffix not in ('.wav', '.mp3', '.m4a', '.flac', '.ogg', '.aac'):
        raise HTTPException(400, '支援 WAV、MP3、M4A、FLAC、OGG、AAC')
    if not health()['model_ready']:
        raise HTTPException(503, '請先執行安裝程式，下載鋼琴模型。')
    with lock:
        if any(j['status'] in ('queued', 'running', 'uploading', 'cancelling', 'importing') for j in jobs.values()):
            raise HTTPException(409, '已有一份音訊正在轉譜，請完成後再試。')
        job_id = str(uuid.uuid4())
        jobs[job_id] = {'status': 'uploading', 'message': '讀取音訊', 'progress': 0}
        cancel_events[job_id] = Event()
    folder = DATA / job_id
    folder.mkdir()
    source = folder / ('input' + suffix)
    total = 0
    try:
        with source.open('wb') as target:
            while chunk := await file.read(1024 * 1024):
                total += len(chunk)
                if total > 100 * 1024 * 1024:
                    raise HTTPException(413, '檔案上限 100 MB')
                target.write(chunk)
        if not total:
            raise HTTPException(400, '音訊是空檔案')
    except BaseException:
        with lock:
            jobs.pop(job_id, None)
            cancel_events.pop(job_id, None)
        shutil.rmtree(folder)
        raise
    finally:
        await file.close()
    title = Path(file.filename or 'Piano').stem
    with lock:
        jobs[job_id] = {'status': 'queued', 'message': '準備轉譜', 'progress': 0}
    executor.submit(execute, job_id, source, folder, title)
    return {'id': job_id, 'title': title}


@app.get('/api/jobs/{job_id}')
def status(job_id: str):
    folder = folder_for(job_id)
    with lock:
        state = jobs.get(job_id)
    if state:
        return state
    if (folder / 'job-status.json').exists():
        return read_state(folder, 'job-status.json')
    return {'status': 'done' if (folder / 'debug.json').exists() else 'error',
            'message': '已保存結果' if (folder / 'debug.json').exists() else '上次轉譜中斷，請重新匯入',
            'progress': 100 if (folder / 'debug.json').exists() else 0}


@app.post('/api/jobs/{job_id}/cancel')
def cancel(job_id: str):
    folder_for(job_id)
    with lock:
        event = cancel_events.get(job_id)
        if event:
            event.set()
            state = {**jobs[job_id], 'status': 'cancelling', 'message': '正在取消轉譜…'}
            jobs[job_id] = state
            return state
    return status(job_id)


@app.get('/api/jobs/{job_id}/result')
def result(job_id: str):
    path = folder_for(job_id) / 'debug.json'
    if not path.exists():
        raise HTTPException(409, '結果尚未就緒')
    document = json.loads(path.read_text(encoding='utf-8'))
    document['melody_analysis'] = assign_melody(document['quantized_notes'], document.get('role_edits'))
    return document


def save_document(folder, document, snapshot=False):
    ensure_song_metadata(document)
    staging = folder / 'staging'
    staging.mkdir(exist_ok=True)
    try:
        (export_snapshot if snapshot else export_all)(staging, document)
        for name in ('performance.mid', 'score.mid', 'score-32.mid', 'score-melody.mid', 'score-melody-32.mid', 'debug.json'):
            (staging / name).replace(folder / name)
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    return document


@app.put('/api/jobs/{job_id}/corrections')
def corrections(job_id: str, changes: Corrections):
    folder = folder_for(job_id)
    path = folder / 'debug.json'
    if not path.exists():
        raise HTTPException(409, '結果尚未就緒')
    with lock:
        document = json.loads(path.read_text(encoding='utf-8'))
        ids = {n['id'] for n in document['notes'] if n.get('enabled', True)}
        if changes.arpeggios is not None:
            try:validate_arpeggios(changes.arpeggios,ids)
            except ValueError as error:raise HTTPException(422,str(error)) from error
            document['arpeggios']=[group.model_dump() for group in changes.arpeggios]
        if changes.score_baseline is not None and not set(changes.score_baseline).issubset(ids):
            raise HTTPException(422, '旋律比對資料引用不存在的音符')
        if changes.score_baseline is not None:
            document['score_baseline'] = {key: value.model_dump() for key, value in changes.score_baseline.items()}
        if not set(changes.edits).issubset(ids):
            raise HTTPException(422, '音符不存在')
        document['score_edits'] = {key: value.model_dump() for key, value in changes.edits.items()}
        if any(c.follow_melody_id is not None and (c.follow_melody_id not in ids or c.follow_melody_id==key) for key,c in changes.edits.items()):raise HTTPException(422,'伴奏連結不存在或指向自身')
        document['duration_mode'] = changes.duration_mode
        for key in ('name','arrangementName','artist','album','guitar_half_time','guitar_first_attack_only','guitar_lower_register','guitar_bass_mode','guitar_score_type','guitar_chord_mode','guitar_pattern','chord_overrides'):
            if key in changes.model_fields_set and getattr(changes,key) is not None:
                document[key] = changes.model_dump()[key]
        if changes.role_edits is not None and not set(changes.role_edits).issubset(ids):raise HTTPException(422,'聲部音符不存在')
        for key in ('meter_edits','role_edits','follow_melody','manual_sections'):
            if key in changes.model_fields_set:
                value=getattr(changes,key)
                document[key]=[x.model_dump() for x in value] if key in ('meter_edits','manual_sections') and value is not None else value
        # Save exactly the editor's positions; applying never re-detects beats.
        originals = {n['id']: n for n in document['notes']}
        if changes.score_notes is not None:
            seen = set()
            previous = {n['id']: n for n in document['quantized_notes']}
            quantized = []
            for note in changes.score_notes:
                original = originals.get(note.id)
                if original is None or note.id in seen or note.pitch != original['pitch']:
                    raise HTTPException(422, '音符資料不一致')
                if note.onset != original['onset'] or note.offset != original['offset']:
                    raise HTTPException(422, '原始音訊位置不可修改')
                if changes.edits.get(note.id) and changes.edits[note.id].deleted:
                    raise HTTPException(422, '已刪除音符不可同時保留')
                seen.add(note.id)
                quantized.append({**previous.get(note.id, original), **note.model_dump()})
            enabled = {n['id'] for n in document['notes'] if n.get('enabled', True)}
            deleted = {identity for identity, edit in changes.edits.items() if edit.deleted}
            if seen != enabled - deleted:
                raise HTTPException(422, '音符清單不完整，請重新套用')
            document['quantized_notes'] = quantized
        else:
            # Older open pages lack a snapshot. Patch stored positions in place;
            # do not re-quantize the rest of an in-progress score.
            previous = {n['id']: n for n in document['quantized_notes']}
            quantized = []
            for raw in document['notes']:
                if not raw.get('enabled', True):
                    continue
                correction = document['score_edits'].get(raw['id'])
                if correction and correction.get('deleted'):
                    continue
                note = dict(previous.get(raw['id'], raw))
                if correction:
                    note.update(score_start=correction['start_beat'],
                                original_score_end=correction['end_beat'])
                    note['review'] = False
                elif 'score_start' not in note:
                    from piano.rhythm import prepare
                    prepared, _ = prepare([raw], document['settings'])
                    note = prepared[0]
                    note['original_score_end'] = note['score_end']
                note.setdefault('original_score_end', note.get('score_end'))
                note['score_end'] = (note['score_start'] + .125 if changes.duration_mode == 'fixed32'
                                     else note['original_score_end'])
                quantized.append(note)
            document['quantized_notes'] = quantized
        if changes.meter_edits is not None:
            from piano.metrical import measures
            timeline = [row.model_dump() for row in changes.meter_edits]
            if not timeline or timeline[0]['start_beat'] != 0:
                raise HTTPException(422, '拍號時間軸必須從第 0 拍開始')
            document['settings']['meter'] = timeline[0]['meter']
            document['settings']['meter_map'] = timeline
            document['measures'] = measures(timeline, max((n['original_score_end'] for n in document['quantized_notes']), default=4))
        return save_document(folder, document, snapshot=True)


@app.get('/api/jobs/{job_id}/waveform')
def waveform(job_id: str):
    import numpy as np
    import soundfile as sf
    path = folder_for(job_id) / 'audio.wav'
    if not path.exists():
        raise HTTPException(404, '音訊尚未就緒')
    with sf.SoundFile(path) as audio:
        size = max(1, int(np.ceil(len(audio) / 1000)))
        peaks = [float(np.max(np.abs(block))) for block in audio.blocks(blocksize=size) if len(block)]
    return {'peaks': peaks}


@app.put('/api/jobs/{job_id}/result')
def edit(job_id: str, changes: Edit):
    folder = folder_for(job_id)
    path = folder / 'debug.json'
    if not path.exists():
        raise HTTPException(409, '結果尚未就緒')
    with lock:
        document = json.loads(path.read_text(encoding='utf-8'))
        document['settings'].update(changes.settings.model_dump())
        document['notes'] = [n.model_dump() for n in changes.notes]
        if any(n['offset'] > document['duration'] + .001 for n in document['notes']):
            raise HTTPException(422, '音符超過音訊長度')
        if len({n['id'] for n in document['notes']}) != len(document['notes']):
            raise HTTPException(422, '音符 ID 重複')
        save_document(folder, document)
    return document


@app.get('/api/jobs/{job_id}/files/{filename}')
def download(job_id: str, filename: str):
    if filename not in ('performance.mid', 'score.mid', 'score-32.mid', 'score-melody.mid', 'score-melody-32.mid', 'debug.json', 'audio.wav'):
        raise HTTPException(404, '找不到檔案')
    path = folder_for(job_id) / filename
    if filename in ('score-melody.mid', 'score-melody-32.mid'):
        with lock:
            document_path = path.parent / 'debug.json'
            if not path.exists() and document_path.exists():
                export_melody_midi(path.parent, json.loads(document_path.read_text(encoding='utf-8')))
    if not path.exists():
        raise HTTPException(404, '檔案尚未產生')
    exported=filename
    if filename.endswith('.mid') and (path.parent/'debug.json').exists():
        exported=export_filename(json.loads((path.parent/'debug.json').read_text(encoding='utf-8')),'mid')
    return FileResponse(path, filename=exported)


@app.get('/api/jobs/{job_id}/midi')
def midi_export(job_id: str, voice: Literal['all','melody']='all',
                duration: Literal['original','fixed32']='original',
                key: Literal['original','json']='original'):
    import io
    import mido
    from fastapi.responses import Response
    folder=folder_for(job_id)
    filename='score'+('-melody' if voice=='melody' else '')+('-32' if duration=='fixed32' else '')+'.mid'
    with lock:
        path=folder/'debug.json'
        if not path.exists():raise HTTPException(409,'結果尚未就緒')
        document=json.loads(path.read_bytes())
        if document.get('export_schema')!=2:raise HTTPException(409,'請先套用目前轉譜結果。')
        transpose=shared_guitar_results(folder,document,job_id)['simple']['report']['transpose_semitones'] if key=='json' else 0
        source=folder/filename
        if not source.exists() and voice=='melody':export_melody_midi(folder,document)
        if not source.exists():raise HTTPException(404,'MIDI 尚未產生')
        raw=source.read_bytes()
        if transpose:
            score=mido.MidiFile(file=io.BytesIO(raw))
            for track in score.tracks:
                for message in track:
                    if message.type in ('note_on','note_off','polytouch'):
                        pitch=message.note+transpose
                        if not 0<=pitch<=127:raise HTTPException(422,'降調後部分音符超出 MIDI 音域；請選原調或校對音域。')
                        message.note=pitch
            output=io.BytesIO();score.save(file=output);raw=output.getvalue()
    from urllib.parse import quote
    exported=export_filename(document,'mid')
    return Response(raw,media_type='audio/midi',headers={
        'Content-Disposition':f"attachment; filename*=UTF-8''{quote(exported)}",
        'X-MIDI-Transpose':str(transpose),'Cache-Control':'no-store'})


@app.put('/api/jobs/{job_id}/metadata')
def save_metadata(job_id: str, changes: SongMetadata):
    folder = folder_for(job_id)
    path = folder / 'debug.json'
    with lock:
        if not path.exists():
            raise HTTPException(409, '結果尚未就緒')
        document = json.loads(path.read_text(encoding='utf-8'))
        document.update(changes.model_dump(exclude_none=True))
        ensure_song_metadata(document)
        temporary = folder / 'metadata.tmp'
        temporary.write_text(json.dumps(document,ensure_ascii=False,indent=2),encoding='utf-8')
        temporary.replace(path)
    return document


@app.get('/api/jobs/{job_id}/guitar-preview')
def guitar_preview(job_id: str, half_time: bool | None = None, bass_mode: Literal['full','simple'] | None = None):
    folder = folder_for(job_id)
    with lock:
        path = folder / 'debug.json'
        if not path.exists():
            raise HTTPException(409, '結果尚未就緒')
        document = json.loads(path.read_bytes())
    if document.get('export_schema') != 2:
        raise HTTPException(409, '請先套用目前轉譜結果。')
    # Estimate the melody range without running the export optimizer.
    document['guitar_lower_register'] = False
    if half_time is not None:
        document['guitar_half_time'] = half_time
    if bass_mode is not None:
        document['guitar_bass_mode'] = bass_mode
    for key in ('artist', 'album', 'guitar_first_attack_only'):
        document.pop(key, None)
    # Original melody range is shared by every export mode and metadata choice.
    preview_source = {key: document.get(key) for key in ('quantized_notes', 'role_edits')}
    fingerprint = hashlib.sha256(json.dumps(preview_source, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    cache = folder / 'guitar-preview-cache.json'
    with lock:
        cached = json.loads(cache.read_bytes()) if cache.exists() else None
    if cached and cached.get('fingerprint') == fingerprint and cached.get('version') == GUITAR_VERSION:
        return cached['preview']
    try:
        preview = guitar_range_preview(document)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    with lock:
        temporary = folder / 'guitar-preview-cache.tmp'
        temporary.write_text(json.dumps(dict(fingerprint=fingerprint, version=GUITAR_VERSION, preview=preview)), encoding='utf-8')
        temporary.replace(cache)
    return preview


def shared_guitar_results(folder, document, job_id):
    """Caller holds the job lock; JSON and shifted MIDI reuse one decision."""
    from piano.shared_guitar import arrange as arrange_shared, VERSION as SHARED_VERSION
    # A mode switch selects another result from the same song-wide decision.
    common = {key:value for key,value in document.items() if key not in
              ('guitar_score_type','guitar_bass_mode','guitar_chord_mode','guitar_pattern','guitar_first_attack_only')}
    try:ensure_song_metadata(common)
    except ValueError as error:raise HTTPException(422,str(error)) from error
    # Only musical inputs invalidate the shared voicings. Renaming a score,
    # switching variants or showing arcs must reuse the same four results.
    musical={key:common[key] for key in ('quantized_notes','role_edits','arpeggios',
             'manual_sections','chord_overrides','measures','settings',
             'guitar_half_time','guitar_lower_register') if key in common}
    fingerprint = hashlib.sha256(json.dumps(musical,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
    cache = folder / 'shared-guitar-cache.json'
    value = json.loads(cache.read_text(encoding='utf-8')) if cache.exists() else None
    if not value or value.get('fingerprint') != fingerprint or value.get('version') != list(SHARED_VERSION):
        try:
            results = arrange_shared(common, job_id)
        except ValueError as error:
            raise HTTPException(422, str(error)) from error
        value = dict(fingerprint=fingerprint, version=list(SHARED_VERSION), results=results)
        temporary = folder / 'shared-guitar-cache.tmp'
        temporary.write_text(json.dumps(value, ensure_ascii=False), encoding='utf-8')
        temporary.replace(cache)
    # A cached score still exports the current song and arrangement names.
    for result in value['results'].values():
        for key in ('song','original','fixed32'):
            if key in result:
                result[key].update({field:common.get(field,'') for field in
                                    ('name','arrangementName','artist','album')})
    return value['results']


@app.get('/api/jobs/{job_id}/guitar/{mode}')
def guitar_export(job_id: str, mode: Literal['original', 'fixed32']):
    folder = folder_for(job_id)
    path = folder / 'debug.json'
    if not path.exists():
        raise HTTPException(409, '結果尚未就緒')
    with lock:
        raw = path.read_bytes()
        document = json.loads(raw)
        ensure_song_metadata(document)
        updated = json.dumps(document,ensure_ascii=False,indent=2).encode('utf-8')
        if updated != raw:
            temporary = folder / 'metadata-export.tmp'
            temporary.write_bytes(updated)
            temporary.replace(path)
            raw = updated
        if document.get('export_schema') != 2:
            raise HTTPException(409, '請先套用目前轉譜結果。')
        results = shared_guitar_results(folder, document, job_id)
        if document.get('guitar_score_type') == 'chord':
            from piano.arcs import finalize_connections
            result=results[document.get('guitar_chord_mode','singing')]
            song=finalize_connections(result['song'],document,results['simple']['report']);validate_canonical(song)
            return {**result,'song':song}
        result = results[document.get('guitar_bass_mode') or 'full']
        report = dict(result['report'])
        try:
            specs = result['fixed_measures'] if mode == 'fixed32' else result['measures']
            if document.get('guitar_half_time', True):
                specs = half_measure_specs(specs)
                song = guitar_half_time(result[mode], specs=specs)
            else:
                song = result[mode]
            song=normalize_guitar_rhythm(song,first_only=True, specs=specs)
            report['quantization_omitted_accompaniment_count']=len(song.pop('_quantization_omissions',[]))
            song=thirty_second_groups(song)
            song, removed_count, removed_beats = trim_empty_pickups(song, specs)
            song, padding = complete_first_measure(song, specs[removed_count:])
            from piano.arcs import finalize_connections
            song=finalize_connections(song,document,report,time_offset=padding-removed_beats)
            validate_canonical(song)
            if report.get('lower_register') and any(song['capo']+int(n['fret']) > 15
                    for bar in song['document']['measures'] for event in bar['events'] for n in event['notes']):
                raise ValueError('吉他編配超過實際第15品，已停止匯出。')
            report.update(removed_empty_pickup_count=removed_count, removed_leading_beats=float(removed_beats),
                          leading_rest_beats=float(padding),
                          partial_measure_count=sum(
                              index > 0 and fraction_row['end_beat'] - fraction_row['start_beat'] <
                              int(fraction_row['meter'].split('/')[0]) * 4 / int(fraction_row['meter'].split('/')[1]) - 1e-7
                              for index, fraction_row in enumerate(specs[removed_count:])))
        except ValueError as error:
            raise HTTPException(422, str(error)) from error
        return dict(song=song, report={key: report[key] for key in
                    ('capo', 'fingering_metrics', 'key_preserved', 'melody_source', 'melody_retained', 'octave_changes', 'shortened_melody_ids', 'partial_measure_count',
                     'manual_melody_count', 'removed_empty_pickup_count', 'removed_leading_beats', 'leading_rest_beats',
                     'quantization_omitted_accompaniment_count', 'lower_register', 'transpose_semitones',
                     'register_phrases', 'bass_local_repairs', 'melody_mean_fret_threshold', 'melody_register_averages', 'max_physical_fret', 'bass_mode', 'bass_source', 'bass_selected', 'bass_retained')})


def remove_stale_sessions(port):
    """Delete session folders left behind when an earlier run was force-closed.

    Runs only in the main server (never in job workers, which also import
    `piano`), and is skipped when another instance is listening on the port.
    """
    import socket
    with socket.socket() as probe:
        probe.settimeout(.5)
        if probe.connect_ex(('127.0.0.1', port)) == 0:
            return
    for folder in SESSION_ROOT.parent.glob('PianoNotes-*'):
        if folder.is_dir() and folder.resolve() != SESSION_ROOT.resolve():
            shutil.rmtree(folder, ignore_errors=True)


def run_server(port=4180):
    import uvicorn
    remove_stale_sessions(port)
    server = uvicorn.Server(uvicorn.Config(app, host='127.0.0.1', port=port, timeout_graceful_shutdown=5))
    app.state.shutdown_callback = lambda: setattr(server, 'should_exit', True)
    server.run()


if __name__ == '__main__':
    run_server()
