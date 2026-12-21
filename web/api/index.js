import crypto from 'node:crypto';
import { googleConfigured, googleStart, googleCallback, googleSession, setGoogleSession, clearGoogleCookies } from '../server/google-auth.js';
import { PersonalLibrary, isPersonalId, preparePersonalLibrary } from '../server/personal-library.js';
import {
  songOwner,
  songWasPublished,
  songIsPublic,
  canEditSong,
  canUnlistSong,
  canDeleteSong
} from '../src/core/song-permissions.js';
import {
  aggregateCatalogWorks,
  createCatalogId,
  ensureArrangementIdentity,
  normalizeDifficulty
} from '../src/catalog/work-model.js';
import {
  enrichSongMedia,
  ensureArtistAlbumData,
  normalizeArtistMedia,
  removeArtistAlbumData,
  removeArtistProfileData
} from '../src/catalog/media.js';
import { isDocumentV3, normalizeDocumentV3 } from '../src/editor/model.js';
import { normalizeMelody, validateMidiBeatScale } from '../src/editor/melody-midi.js';

const readOnlyDrive = process.env.OGT_DESKTOP_READ_ONLY === '1';
const PUBLIC_FOLDER_ID = process.env.PUBLIC_DRIVE_FOLDER_ID?.trim();
// Google-only deployments no longer have a central legacy test-user folder.
const GOOGLE_ONLY = process.env.GOOGLE_AUTH_REQUIRED === '1';
const TEST_FOLDER_ID = GOOGLE_ONLY ? undefined : process.env.TEST_DRIVE_FOLDER_ID?.trim();
const PERMISSION_RECORDS_FOLDER_ID = process.env.PERMISSION_RECORDS_FOLDER_ID?.trim();
const SESSION_COOKIE = 'opentab_session';
const SESSION_TTL_SECONDS = 60 * 60 * 12;
const INDEX_FILE_NAME = 'index.json';
const ARTIST_MEDIA_FILE_NAME = 'artists.json';
const LEGACY_PERMISSIONS_FILE_NAME = 'permissions.json';
const RESERVED_JSON_NAMES = new Set([INDEX_FILE_NAME, ARTIST_MEDIA_FILE_NAME, LEGACY_PERMISSIONS_FILE_NAME]);
const DRIVE_READ_CONCURRENCY = 8;
const STANDARD_TUNING = 'standard';
const PERMISSION_FILE_PREFIX = 'permission-';
const SONG_FIELD_ORDER = [
  'id',
  'workId',
  'arrangementId',
  'arrangementName',
  'name',
  'tempo',
  'capo',
  'beatsPerMeasure',
  'meter',
  'tuning',
  'source', 'author',
  'playStyle',
  'midiBeatScale',
  'difficulty', 'difficultyScale',
  'createdAt',
  'updatedAt',
  'artist',
  'album',
  'melody',
  'document'
];

let driveTokenCache = null;

export async function settledMapWithConcurrency(items, limit, mapper) {
  const source = Array.isArray(items) ? items : [];
  if (!source.length) return [];
  const concurrency = Math.max(1, Math.trunc(Number(limit) || 1));
  const results = new Array(source.length);
  let nextIndex = 0;

  async function worker() {
    while (true) {
      const index = nextIndex++;
      if (index >= source.length) return;
      try {
        results[index] = { status: 'fulfilled', value: await mapper(source[index], index) };
      } catch (reason) {
        results[index] = { status: 'rejected', reason };
      }
    }
  }

  await Promise.all(Array.from({ length: Math.min(concurrency, source.length) }, () => worker()));
  return results;
}

function json(res, status, payload) {
  res.statusCode = status;
  res.setHeader('Content-Type', 'application/json; charset=utf-8');
  res.setHeader('Cache-Control', 'no-store');
  res.end(JSON.stringify(payload));
}

async function readBody(req) {
  if (req.body && typeof req.body === 'object') return req.body;
  let raw = '';
  for await (const chunk of req) raw += chunk;
  if (!raw) return {};
  try {
    return JSON.parse(raw);
  } catch {
    throw new Error('INVALID_JSON_BODY');
  }
}

function parseCookies(header = '') {
  const result = {};
  String(header).split(';').forEach(part => {
    const index = part.indexOf('=');
    if (index < 0) return;
    const key = part.slice(0, index).trim();
    const value = part.slice(index + 1).trim();
    if (key) result[key] = decodeURIComponent(value);
  });
  return result;
}

function base64url(value) {
  return Buffer.from(value).toString('base64url');
}

function signSession(payload) {
  const secret = process.env.SESSION_SECRET;
  if (!secret) throw new Error('SESSION_SECRET_MISSING');
  const encoded = base64url(JSON.stringify(payload));
  const signature = crypto.createHmac('sha256', secret).update(encoded).digest('base64url');
  return `${encoded}.${signature}`;
}

function verifySessionToken(token) {
  const secret = process.env.SESSION_SECRET;
  if (!secret || !token || !token.includes('.')) return null;
  const [encoded, signature] = token.split('.');
  const expected = crypto.createHmac('sha256', secret).update(encoded).digest('base64url');
  const a = Buffer.from(signature || '');
  const b = Buffer.from(expected);
  if (a.length !== b.length || !crypto.timingSafeEqual(a, b)) return null;
  try {
    const payload = JSON.parse(Buffer.from(encoded, 'base64url').toString('utf8'));
    if (!payload?.username || !payload?.role || Number(payload.exp) <= Date.now()) return null;
    return payload;
  } catch {
    return null;
  }
}

function currentSession(req) {
  return googleSession(req) || (!googleConfigured() && process.env.GOOGLE_AUTH_REQUIRED !== '1' ? verifySessionToken(parseCookies(req.headers.cookie)[SESSION_COOKIE]) : null);
}

function setSessionCookie(res, session) {
  const token = signSession(session);
  res.setHeader(
    'Set-Cookie',
    `${SESSION_COOKIE}=${encodeURIComponent(token)}; Path=/; HttpOnly; Secure; SameSite=Lax; Max-Age=${SESSION_TTL_SECONDS}`
  );
}

function clearSessionCookie(res) {
  res.setHeader('Set-Cookie', `${SESSION_COOKIE}=; Path=/; HttpOnly; Secure; SameSite=Lax; Max-Age=0`);
}

function verifyPbkdf2(password, encoded) {
  const parts = String(encoded || '').split('$');
  if (parts.length !== 4 || parts[0] !== 'pbkdf2-sha256') return false;
  const iterations = Number(parts[1]);
  if (!Number.isInteger(iterations) || iterations < 100000) return false;
  const salt = Buffer.from(parts[2], 'base64url');
  const expected = Buffer.from(parts[3], 'base64url');
  const actual = crypto.pbkdf2Sync(String(password), salt, iterations, expected.length, 'sha256');
  return actual.length === expected.length && crypto.timingSafeEqual(actual, expected);
}

function safeStringEqual(a, b) {
  const aa = Buffer.from(String(a ?? ''));
  const bb = Buffer.from(String(b ?? ''));
  if (aa.length !== bb.length) return false;
  return crypto.timingSafeEqual(aa, bb);
}

function userConfig(username) {
  if (username === 'admin') {
    return {
      username: 'admin',
      role: 'admin',
      passwordHash: process.env.ADMIN_PASSWORD_HASH,
      password: process.env.ADMIN_PASSWORD
    };
  }
  if (username === 'test') {
    return {
      username: 'test',
      role: 'test',
      passwordHash: process.env.TEST_PASSWORD_HASH,
      password: process.env.TEST_PASSWORD
    };
  }
  return null;
}

function verifyCredentials(username, password) {
  const user = userConfig(String(username || '').trim());
  if (!user) return null;
  const valid = user.passwordHash
    ? verifyPbkdf2(password, user.passwordHash)
    : user.password != null && safeStringEqual(password, user.password);
  return valid ? { username: user.username, role: user.role } : null;
}

function requireSession(req, res) {
  const session = currentSession(req);
  if (!session) {
    json(res, 401, { error: 'AUTH_REQUIRED' });
    return null;
  }
  return session;
}

function requireSameOrigin(req, res) {
  const origin = req.headers.origin;
  const host = req.headers.host;
  if (!origin || !host) return true;
  try {
    if (new URL(origin).host === host) return true;
  } catch {}
  json(res, 403, { error: 'ORIGIN_NOT_ALLOWED' });
  return false;
}

let pendingDriveToken = null;
function getDriveToken() {
  if (!pendingDriveToken) {
    pendingDriveToken = resolveDriveToken().finally(() => { pendingDriveToken = null; });
  }
  return pendingDriveToken;
}

async function resolveDriveToken() {
  const folders = GOOGLE_ONLY ? [PUBLIC_FOLDER_ID, PERMISSION_RECORDS_FOLDER_ID] : [PUBLIC_FOLDER_ID, TEST_FOLDER_ID, PERMISSION_RECORDS_FOLDER_ID];
  if (folders.some(id => !id || !/^[a-zA-Z0-9_-]+$/.test(id)) || new Set(folders).size !== folders.length) {
    throw new Error('DRIVE_FOLDERS_NOT_CONFIGURED');
  }
  if (driveTokenCache && driveTokenCache.expiresAt > Date.now() + 60_000) return driveTokenCache.token;
  const clientId = process.env.GOOGLE_CLIENT_ID;
  const clientSecret = process.env.GOOGLE_CLIENT_SECRET;
  const refreshToken = process.env.GOOGLE_REFRESH_TOKEN;
  if (!clientId || !clientSecret || !refreshToken) throw new Error('DRIVE_OAUTH_NOT_CONFIGURED');

  const response = await fetch('https://oauth2.googleapis.com/token', {
    method: 'POST',
    headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
    body: new URLSearchParams({
      client_id: clientId,
      client_secret: clientSecret,
      refresh_token: refreshToken,
      grant_type: 'refresh_token'
    })
  });
  const payload = await response.json().catch(() => ({}));
  if (!response.ok || !payload.access_token) {
    throw new Error(`DRIVE_TOKEN_FAILED:${payload.error || response.status}`);
  }
  driveTokenCache = {
    token: payload.access_token,
    expiresAt: Date.now() + Math.max(60, Number(payload.expires_in) || 3600) * 1000
  };
  return driveTokenCache.token;
}

async function driveFetch(path, { method = 'GET', headers = {}, body, upload = false } = {}) {
  if (readOnlyDrive && (method !== 'GET' || upload)) throw new Error('READ_ONLY_DRIVE');
  if (method !== 'GET') publicCatalogRead = null;
  const token = await getDriveToken();
  const base = upload ? 'https://www.googleapis.com/upload/drive/v3' : 'https://www.googleapis.com/drive/v3';
  const response = await fetch(`${base}${path}`, {
    method,
    headers: { Authorization: `Bearer ${token}`, ...headers },
    body
  });
  if (response.ok) return response;
  const detail = await response.text().catch(() => '');
  throw new Error(`DRIVE_${method}_${response.status}:${detail.slice(0, 300)}`);
}

async function listJsonFiles(folderId, { includeReserved = false } = {}) {
  const files = [];
  let pageToken = '';
  do {
    const params = new URLSearchParams({
      q: `'${folderId}' in parents and trashed = false and mimeType = 'application/json'`,
      fields: 'nextPageToken,files(id,name,mimeType,modifiedTime,size,parents)',
      orderBy: 'modifiedTime desc',
      pageSize: '1000'
    });
    if (pageToken) params.set('pageToken', pageToken);
    const payload = await (await driveFetch(`/files?${params}`)).json();
    files.push(...(payload.files || []));
    pageToken = payload.nextPageToken || '';
  } while (pageToken);
  return includeReserved ? files : files.filter(file => !RESERVED_JSON_NAMES.has(file.name));
}

async function findNamedJsonFile(folderId, name) {
  const safeName = String(name).replace(/'/g, "\\'");
  const params = new URLSearchParams({
    q: `'${folderId}' in parents and trashed = false and mimeType = 'application/json' and name = '${safeName}'`,
    fields: 'files(id,name,mimeType,modifiedTime,size,parents)',
    orderBy: 'modifiedTime desc',
    pageSize: '2'
  });
  const payload = await (await driveFetch(`/files?${params}`)).json();
  return (payload.files || [])[0] || null;
}

async function fileMetadata(fileId) {
  const params = new URLSearchParams({ fields: 'id,name,mimeType,trashed,parents,modifiedTime' });
  return (await driveFetch(`/files/${encodeURIComponent(fileId)}?${params}`)).json();
}

function folderForFile(file) {
  if (Array.isArray(file?.parents) && file.parents.includes(PUBLIC_FOLDER_ID)) return PUBLIC_FOLDER_ID;
  if (Array.isArray(file?.parents) && file.parents.includes(TEST_FOLDER_ID)) return TEST_FOLDER_ID;
  return '';
}

async function assertManagedFile(fileId) {
  const file = await fileMetadata(fileId);
  const folderId = folderForFile(file);
  if (file.trashed || file.mimeType !== 'application/json' || !folderId || RESERVED_JSON_NAMES.has(file.name)) {
    throw new Error('FILE_OUTSIDE_LIBRARY');
  }
  return { file, folderId };
}

async function readDriveJson(fileId, invalidCode = 'INVALID_SONG_JSON') {
  const response = await driveFetch(`/files/${encodeURIComponent(fileId)}?alt=media`);
  const text = (await response.text()).replace(/^\uFEFF/, '');
  let value;
  try {
    value = JSON.parse(text);
  } catch {
    throw new Error(invalidCode);
  }
  if (!value || typeof value !== 'object' || Array.isArray(value)) throw new Error(invalidCode);
  return value;
}

async function writeNamedJsonFile(folderId, name, value, existingFile = null) {
  const body = JSON.stringify(value, null, 2);
  const existing = existingFile || await findNamedJsonFile(folderId, name);
  if (existing) {
    const response = await driveFetch(
      `/files/${encodeURIComponent(existing.id)}?uploadType=media&fields=id,name,modifiedTime`,
      {
        method: 'PATCH',
        upload: true,
        headers: { 'Content-Type': 'application/json; charset=UTF-8' },
        body
      }
    );
    return response.json();
  }

  const boundary = `opentab_${crypto.randomBytes(12).toString('hex')}`;
  const metadata = JSON.stringify({ name, parents: [folderId] });
  const multipart = [
    `--${boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n${metadata}\r\n`,
    `--${boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n${body}\r\n`,
    `--${boundary}--`
  ].join('');
  const response = await driveFetch('/files?uploadType=multipart&fields=id,name,modifiedTime', {
    method: 'POST',
    upload: true,
    headers: { 'Content-Type': `multipart/related; boundary=${boundary}` },
    body: multipart
  });
  return response.json();
}

async function updateNamedJsonFile(fileId, name, value) {
  const boundary = `opentab_${crypto.randomBytes(12).toString('hex')}`;
  const metadata = JSON.stringify({ name });
  const media = JSON.stringify(value, null, 2);
  const body = [
    `--${boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n${metadata}\r\n`,
    `--${boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n${media}\r\n`,
    `--${boundary}--`
  ].join('');
  const response = await driveFetch(
    `/files/${encodeURIComponent(fileId)}?uploadType=multipart&fields=id,name,modifiedTime`,
    {
      method: 'PATCH',
      upload: true,
      headers: { 'Content-Type': `multipart/related; boundary=${boundary}` },
      body
    }
  );
  return response.json();
}

function normalizePermissionRecord(raw) {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return null;
  const owner = String(raw.owner || '').trim();
  if (!owner || typeof raw.public !== 'boolean') return null;
  const normalized = { owner, public: raw.public };
  for (const key of ['uploadedBy', 'updatedBy', 'sourcePublicFileId']) {
    const value = String(raw[key] || '').trim();
    if (value) normalized[key] = value;
  }
  if (raw.publishedAt !== undefined && raw.publishedAt !== null && raw.publishedAt !== '') {
    normalized.publishedAt = structuredClone(raw.publishedAt);
  }
  return normalized;
}

export function permissionRecordFileName(songFileId) {
  const id = String(songFileId || '').trim();
  if (!id) throw new Error('PERMISSION_FILE_ID_REQUIRED');
  return `${PERMISSION_FILE_PREFIX}${id}.json`;
}

export function normalizePermissionFile(raw) {
  if (!raw || Number(raw.version) !== 1) return null;
  const songFileId = String(raw.songFileId || '').trim();
  const permission = normalizePermissionRecord(raw);
  if (!songFileId || !permission) return null;
  return { version: 1, songFileId, ...permission };
}

function permissionFileValue(songFileId, permission) {
  const normalized = normalizePermissionRecord(permission);
  if (!normalized) throw new Error('INVALID_PERMISSION_RECORD');
  return { version: 1, songFileId: String(songFileId), ...normalized };
}

async function writePermissionRecord(songFileId, permission) {
  const id = String(songFileId || '').trim();
  if (!id) throw new Error('PERMISSION_FILE_ID_REQUIRED');
  const value = permissionFileValue(id, permission);
  await writeNamedJsonFile(PERMISSION_RECORDS_FOLDER_ID, permissionRecordFileName(id), value);
  return normalizePermissionRecord(value);
}

async function deletePermissionRecord(songFileId) {
  const file = await findNamedJsonFile(PERMISSION_RECORDS_FOLDER_ID, permissionRecordFileName(songFileId));
  if (!file) return;
  await driveFetch(`/files/${encodeURIComponent(file.id)}`, { method: 'DELETE' });
}

async function readPermissionRecord(songFileId) {
  const id = String(songFileId || '').trim();
  if (!id) return null;
  const file = await findNamedJsonFile(PERMISSION_RECORDS_FOLDER_ID, permissionRecordFileName(id));
  if (!file) return null;
  const value = normalizePermissionFile(await readDriveJson(file.id, 'INVALID_PERMISSION_RECORD'));
  if (!value || value.songFileId !== id) throw new Error('INVALID_PERMISSION_RECORD');
  return value;
}

async function readPermissions() {
  const files = (await listJsonFiles(PERMISSION_RECORDS_FOLDER_ID, { includeReserved: true }))
    .filter(file => String(file.name || '').startsWith(PERMISSION_FILE_PREFIX));
  const results = await settledMapWithConcurrency(files, DRIVE_READ_CONCURRENCY, async file => {
    const value = normalizePermissionFile(await readDriveJson(file.id, 'INVALID_PERMISSION_RECORD'));
    if (!value) throw new Error('INVALID_PERMISSION_RECORD');
    return value;
  });
  const failure = results.find(result => result.status === 'rejected');
  if (failure) throw failure.reason;
  const songs = {};
  for (const result of results) {
    const value = result.value;
    songs[value.songFileId] = normalizePermissionRecord(value);
  }
  return { version: 1, songs };
}

function permissionForFile(permissions, fileId) {
  return normalizePermissionRecord(permissions?.songs?.[String(fileId || '')]);
}

function authoritativeSong(song, file, permission) {
  const source = song && typeof song === 'object' && !Array.isArray(song) ? structuredClone(song) : {};
  delete source._opentab;
  const normalizedPermission = normalizePermissionRecord(permission);
  if (normalizedPermission) source._opentab = normalizedPermission;
  return ensureArrangementIdentity(source, { fileId: file.id });
}

function isManagedSong(song, folderId) {
  const owner = songOwner(song);
  if (!owner) return false;
  if (folderId === PUBLIC_FOLDER_ID) return owner === 'admin' || /^google:[A-Za-z0-9_-]+$/.test(owner);
  if (folderId === TEST_FOLDER_ID) return owner === 'test';
  return false;
}

function attachFileMeta(song, file) {
  return {
    ...song,
    _driveFileId: file.id,
    _driveFileName: file.name,
    _driveModifiedTime: file.modifiedTime || ''
  };
}

function catalogIndexSong(song, file) {
  const enriched = ensureArrangementIdentity(song, { fileId: file.id });
  return {
    songId: String(enriched.id || file.id),
    workId: enriched.workId,
    arrangementId: enriched.arrangementId,
    arrangementName: String(enriched.arrangementName || enriched.name || file.name.replace(/\.json$/i, '')),
    name: enriched.name || file.name.replace(/\.json$/i, ''),
    artist: String(enriched.artist || ''),
    album: String(enriched.album || ''),
    source: String(enriched.source || ''),
    author: String(enriched.author || ''),
    playStyle: enriched.playStyle === 'chord' ? 'chord' : enriched.playStyle === 'fingerstyle' ? 'fingerstyle' : '',
    difficulty: normalizeDifficulty(enriched),
    difficultyScale: 10,
    tempo: Number(enriched.tempo) || 120,
    capo: Number.isFinite(Number(enriched.capo)) ? Number(enriched.capo) : 0,
    beatsPerMeasure: Number(enriched.beatsPerMeasure) === 3 ? 3 : 4,
    driveFileId: String(file.id)
  };
}

function catalogApiMeta(record, file) {
  const normalized = ensureArrangementIdentity({
    ...record,
    id: record?.songId,
    _driveFileId: record?.driveFileId
  }, { fileId: record?.driveFileId || '' });
  return {
    id: String(normalized.id || ''),
    workId: String(normalized.workId || ''),
    arrangementId: String(normalized.arrangementId || ''),
    arrangementName: String(normalized.arrangementName || normalized.name || '未命名曲譜'),
    name: String(normalized.name || ''),
    artist: String(normalized.artist || ''),
    album: String(normalized.album || ''),
    source: String(normalized.source || ''),
    author: String(normalized.author || ''),
    playStyle: normalized.playStyle === 'chord' ? 'chord' : normalized.playStyle === 'fingerstyle' ? 'fingerstyle' : '',
    difficulty: normalizeDifficulty(normalized),
    difficultyScale: 10,
    tempo: Number(normalized.tempo) || 120,
    capo: Number.isFinite(Number(normalized.capo)) ? Number(normalized.capo) : 0,
    beatsPerMeasure: Number(normalized.beatsPerMeasure) === 3 ? 3 : 4,
    _driveFileId: String(normalized.driveFileId || normalized._driveFileId || ''),
    _driveFileName: String(file?.fileName || ''),
    _driveModifiedTime: String(file?.modifiedTime || '')
  };
}

function catalogApiSongs(index) {
  const filesById = new Map((index?.manifest || []).map(file => [String(file?.driveFileId || ''), file]));
  return (index?.songs || []).map(record => catalogApiMeta(record, filesById.get(String(record?.driveFileId || ''))));
}

function attachCatalogPermission(metadata, permission) {
  const normalized = normalizePermissionRecord(permission);
  if (!normalized) return null;
  return {
    ...metadata,
    owner: normalized.owner,
    uploadedBy: String(normalized.uploadedBy || normalized.owner || 'OpenGuitarTAB'),
    public: normalized.public,
    _opentab: structuredClone(normalized)
  };
}

export function cleanSongForWrite(song) {
  const input = ensureArrangementIdentity(song);
  if (!isDocumentV3(input.document)) throw new Error('V3_DOCUMENT_REQUIRED');
  const beatsPerMeasure = Number(input.beatsPerMeasure) === 3 ? 3 : 4;
  const defaults = {
    id: String(input.id || `song-${Date.now().toString(36)}`),
    workId: input.workId,
    arrangementId: input.arrangementId,
    arrangementName: String(input.arrangementName || input.name || '未命名曲譜'),
    name: String(input.name || '未命名曲目'),
    tempo: Number(input.tempo) || 120,
    capo: Number.isFinite(Number(input.capo)) ? Number(input.capo) : 0,
    beatsPerMeasure,
    meter: String(input.meter || `${beatsPerMeasure}/4`),
    tuning: input.tuning ?? STANDARD_TUNING,
    source: String(input.source || ''),
    author: String(input.author || ''),
    playStyle: input.playStyle === 'chord' ? 'chord' : input.playStyle === 'fingerstyle' ? 'fingerstyle' : '',
    midiBeatScale: validateMidiBeatScale(input.midiBeatScale),
    difficulty: normalizeDifficulty(input) ?? undefined,
    difficultyScale: normalizeDifficulty(input) === null ? undefined : 10,
    createdAt: Number(input.createdAt) || Date.now(),
    updatedAt: Number(input.updatedAt) || Date.now(),
    artist: String(input.artist || ''),
    album: String(input.album || ''),
    melody: normalizeMelody(input.melody),
    document: normalizeDocumentV3(input.document)
  };
  const persisted = {};
  for (const key of SONG_FIELD_ORDER) {
    if (defaults[key] !== undefined) persisted[key] = structuredClone(defaults[key]);
  }
  return persisted;
}

function driveFileNamePart(value, fallback, maxLength) {
  const normalized = String(value || fallback)
    .normalize('NFKC')
    .trim()
    .replace(/[\u0000-\u001f\u007f/\\]+/g, '-')
    .replace(/\s+/g, ' ')
    .replace(/[. ]+$/g, '');
  return [...(normalized || fallback)].slice(0, maxLength).join('');
}

export function songFileName(song) {
  const workName = driveFileNamePart(song?.name, '未命名曲目', 60);
  const arrangementName = driveFileNamePart(song?.arrangementName || song?.name, '未命名曲譜', 60);
  const arrangementId = driveFileNamePart(song?.arrangementId || song?.id, 'arrangement', 80).replace(/\s+/g, '-');
  return `${workName}_${arrangementName}_${arrangementId}.json`;
}

async function entriesFromFiles(folderId, files, permissions) {
  const sourceFiles = Array.isArray(files) ? files : [];
  const results = await settledMapWithConcurrency(sourceFiles, DRIVE_READ_CONCURRENCY, async file => {
    const permission = permissionForFile(permissions, file.id);
    if (!permission) return null;
    const song = authoritativeSong(await readDriveJson(file.id), file, permission);
    return isManagedSong(song, folderId) ? { file, folderId, song } : null;
  });
  const fatal = results.find(result =>
    result.status === 'rejected' && String(result.reason?.message || result.reason) !== 'INVALID_SONG_JSON'
  );
  if (fatal) throw fatal.reason;
  results.forEach((result, index) => {
    if (result.status === 'rejected') {
      console.warn('Skipping invalid Drive song JSON:', sourceFiles[index]?.id, sourceFiles[index]?.name);
    }
  });
  return results
    .filter(result => result.status === 'fulfilled' && result.value)
    .map(result => result.value);
}

function manifestEntry(file) {
  return {
    driveFileId: String(file?.driveFileId || file?.id || ''),
    fileName: String(file?.fileName || file?.name || ''),
    modifiedTime: String(file?.modifiedTime || '')
  };
}

function catalogFileManifest(files) {
  return (Array.isArray(files) ? files : [])
    .filter(file => file && typeof file === 'object' && !Array.isArray(file) && (file.driveFileId || file.id))
    .map(manifestEntry)
    .sort((left, right) => left.driveFileId.localeCompare(right.driveFileId));
}

function normalizeCatalogWork(item) {
  if (!item || typeof item !== 'object' || Array.isArray(item)) return null;
  const workId = String(item.workId || '').trim();
  if (!workId) return null;
  return {
    workId,
    name: String(item.name || ''),
    artist: String(item.artist || ''),
    album: String(item.album || '')
  };
}

function normalizeCatalogArrangement(item) {
  if (!item || typeof item !== 'object' || Array.isArray(item)) return null;
  return {
    songId: String(item.songId || ''),
    workId: String(item.workId || ''),
    arrangementId: String(item.arrangementId || ''),
    arrangementName: String(item.arrangementName || ''),
    source: String(item.source || ''),
    author: String(item.author || ''),
    playStyle: item.playStyle === 'chord' ? 'chord' : item.playStyle === 'fingerstyle' ? 'fingerstyle' : '',
    difficulty: normalizeDifficulty(item),
      difficultyScale: 10,
    tempo: Number(item.tempo) || 120,
    capo: Number.isFinite(Number(item.capo)) ? Number(item.capo) : 0,
    beatsPerMeasure: Number(item.beatsPerMeasure) === 3 ? 3 : 4,
    driveFileId: String(item.driveFileId || '')
  };
}

function attachTransientCatalogSongs(index, songs) {
  Object.defineProperty(index, 'songs', {
    value: songs,
    enumerable: false,
    configurable: false,
    writable: false
  });
  return index;
}

export function normalizeCatalogIndex(raw) {
  if (
    !raw || Number(raw.version) !== 3
    || !Array.isArray(raw.manifest)
    || !Array.isArray(raw.works)
    || !Array.isArray(raw.arrangements)
  ) return null;
  const manifest = catalogFileManifest(raw.manifest);
  const omittedDriveFileIds = Array.isArray(raw.omittedDriveFileIds)
    ? raw.omittedDriveFileIds.map(fileId => String(fileId || '').trim()).filter(Boolean).sort()
    : null;
  const works = raw.works.map(normalizeCatalogWork).filter(Boolean);
  const arrangements = raw.arrangements.map(normalizeCatalogArrangement).filter(Boolean);
  const workById = new Map(works.map(work => [work.workId, work]));
  const songs = arrangements.map(arrangement => {
    const work = workById.get(arrangement.workId) || {};
    return {
      ...arrangement,
      name: String(work.name || ''),
      artist: String(work.artist || ''),
      album: String(work.album || '')
    };
  });
  return attachTransientCatalogSongs({ version: 3, manifest, omittedDriveFileIds, works, arrangements }, songs);
}

function catalogManifestEntryMatches(left, right) {
  const a = manifestEntry(left);
  const b = manifestEntry(right);
  return (
    a.driveFileId === b.driveFileId &&
    a.fileName === b.fileName &&
    a.modifiedTime === b.modifiedTime
  );
}

function catalogIndexCoverageIsValid(index) {
  if (
    !index
    || !Array.isArray(index.manifest)
    || !Array.isArray(index.works)
    || !Array.isArray(index.arrangements)
    || !Array.isArray(index.songs)
    || !Array.isArray(index.omittedDriveFileIds)
  ) return false;

  const fileIds = new Set();
  for (const file of index.manifest) {
    const fileId = String(file?.driveFileId || '');
    if (!fileId || fileIds.has(fileId)) return false;
    fileIds.add(fileId);
  }

  const workIds = new Set();
  for (const work of index.works) {
    const workId = String(work?.workId || '');
    if (!workId || workIds.has(workId)) return false;
    workIds.add(workId);
  }

  if (index.songs.length !== index.arrangements.length) return false;
  const coveredFileIds = new Set();
  const referencedWorkIds = new Set();
  for (const song of index.songs) {
    const fileId = String(song?.driveFileId || '');
    const workId = String(song?.workId || '');
    if (!fileIds.has(fileId) || coveredFileIds.has(fileId) || !workIds.has(workId)) return false;
    coveredFileIds.add(fileId);
    referencedWorkIds.add(workId);
  }
  for (const rawFileId of index.omittedDriveFileIds) {
    const fileId = String(rawFileId || '');
    if (!fileIds.has(fileId) || coveredFileIds.has(fileId)) return false;
    coveredFileIds.add(fileId);
  }
  return coveredFileIds.size === fileIds.size && referencedWorkIds.size === workIds.size;
}

export function catalogIndexRefreshPlan(index, files) {
  const sourceFiles = Array.isArray(files) ? files : [];
  const manifest = catalogFileManifest(sourceFiles);
  const normalized = normalizeCatalogIndex(index);
  if (!catalogIndexCoverageIsValid(normalized)) {
    return {
      manifest,
      reusableSongs: [],
      retainedOmittedDriveFileIds: [],
      filesToRead: sourceFiles
    };
  }

  const indexedFiles = new Map(normalized.manifest.map(file => [file.driveFileId, file]));
  const cachedSongs = new Map(normalized.songs.map(song => [String(song?.driveFileId || ''), song]));
  const omittedFileIds = new Set(normalized.omittedDriveFileIds);
  const reusableSongs = [];
  const retainedOmittedDriveFileIds = [];
  const filesToRead = [];

  for (const file of sourceFiles) {
    const fileId = String(file?.id || '');
    const previousFile = indexedFiles.get(fileId);
    if (!previousFile || !catalogManifestEntryMatches(previousFile, file)) {
      filesToRead.push(file);
      continue;
    }

    const cachedSong = cachedSongs.get(fileId);
    if (cachedSong) {
      reusableSongs.push(cachedSong);
      continue;
    }
    if (omittedFileIds.has(fileId)) {
      retainedOmittedDriveFileIds.push(fileId);
      continue;
    }
    filesToRead.push(file);
  }

  return { manifest, reusableSongs, retainedOmittedDriveFileIds, filesToRead };
}

export function catalogIndexMatchesFiles(index, files) {
  const normalized = normalizeCatalogIndex(index);
  if (!catalogIndexCoverageIsValid(normalized)) return false;
  const currentFiles = catalogFileManifest(files);
  const indexedFiles = catalogFileManifest(normalized.manifest);
  if (currentFiles.length !== indexedFiles.length) return false;
  for (let indexPosition = 0; indexPosition < currentFiles.length; indexPosition += 1) {
    if (!catalogManifestEntryMatches(currentFiles[indexPosition], indexedFiles[indexPosition])) return false;
  }
  return true;
}

function catalogIndexFromSongs(sourceFiles, songs, omittedDriveFileIds = []) {
  const manifest = catalogFileManifest(sourceFiles);
  const modifiedTimeByFileId = new Map(manifest.map(file => [file.driveFileId, file.modifiedTime]));
  const normalizedSongs = (Array.isArray(songs) ? songs : [])
    .filter(song => song && typeof song === 'object' && !Array.isArray(song))
    .map(song => ({
      songId: String(song.songId || ''),
      workId: String(song.workId || ''),
      arrangementId: String(song.arrangementId || ''),
      arrangementName: String(song.arrangementName || song.name || ''),
      name: String(song.name || ''),
      artist: String(song.artist || ''),
      album: String(song.album || ''),
      source: String(song.source || ''),
    author: String(song.author || ''),
      playStyle: song.playStyle === 'chord' ? 'chord' : song.playStyle === 'fingerstyle' ? 'fingerstyle' : '',
      difficulty: normalizeDifficulty(song),
      difficultyScale: 10,
      tempo: Number(song.tempo) || 120,
      capo: Number.isFinite(Number(song.capo)) ? Number(song.capo) : 0,
      beatsPerMeasure: Number(song.beatsPerMeasure) === 3 ? 3 : 4,
      driveFileId: String(song.driveFileId || '')
    }));
  const workAuthority = [...normalizedSongs].sort((left, right) =>
    String(modifiedTimeByFileId.get(right.driveFileId) || '').localeCompare(String(modifiedTimeByFileId.get(left.driveFileId) || ''))
    || left.driveFileId.localeCompare(right.driveFileId)
  );
  const workMap = new Map();
  for (const song of workAuthority) {
    if (!song.workId || workMap.has(song.workId)) continue;
    workMap.set(song.workId, {
      workId: song.workId,
      name: song.name,
      artist: song.artist,
      album: song.album
    });
  }
  const works = [...workMap.values()].sort((left, right) => left.workId.localeCompare(right.workId));
  const arrangements = normalizedSongs
    .map(song => ({
      songId: song.songId,
      workId: song.workId,
      arrangementId: song.arrangementId,
      arrangementName: song.arrangementName,
      source: song.source,
      author: song.author,
      playStyle: song.playStyle,
      difficulty: song.difficulty,
      difficultyScale: 10,
      tempo: song.tempo,
      capo: song.capo,
      beatsPerMeasure: song.beatsPerMeasure,
      driveFileId: song.driveFileId
    }))
    .sort((left, right) => left.driveFileId.localeCompare(right.driveFileId));
  const index = {
    version: 3,
    manifest,
    omittedDriveFileIds: [...new Set(omittedDriveFileIds.map(fileId => String(fileId || '')).filter(Boolean))].sort(),
    works,
    arrangements
  };
  return attachTransientCatalogSongs(index, normalizedSongs);
}

function catalogIndexFromEntries(sourceFiles, entries) {
  const includedFileIds = new Set(entries.map(entry => String(entry.file.id)));
  const omittedDriveFileIds = sourceFiles
    .map(file => String(file?.id || ''))
    .filter(fileId => fileId && !includedFileIds.has(fileId));
  return catalogIndexFromSongs(
    sourceFiles,
    entries.map(entry => catalogIndexSong(entry.song, entry.file)),
    omittedDriveFileIds
  );
}

async function rebuildCatalogIndex(folderId, files = null, permissionsInput = null, existingFile = null) {
  const [sourceFiles, permissions] = await Promise.all([
    Array.isArray(files) ? Promise.resolve(files) : listJsonFiles(folderId),
    permissionsInput ? Promise.resolve(permissionsInput) : readPermissions()
  ]);
  const entries = await entriesFromFiles(folderId, sourceFiles, permissions);
  const index = catalogIndexFromEntries(sourceFiles, entries);
  if (!readOnlyDrive) await writeNamedJsonFile(folderId, INDEX_FILE_NAME, index, existingFile);
  return index;
}

async function refreshCatalogIndex(folderId, indexFile, index, files, permissionsInput = null) {
  const sourceFiles = Array.isArray(files) ? files : [];
  const plan = catalogIndexRefreshPlan(index, sourceFiles);
  const permissions = permissionsInput || await readPermissions();
  const refreshedEntries = await entriesFromFiles(folderId, plan.filesToRead, permissions);
  const refreshedFileIds = new Set(refreshedEntries.map(entry => String(entry.file.id)));
  const omittedDriveFileIds = new Set(plan.retainedOmittedDriveFileIds);
  for (const file of plan.filesToRead) {
    const fileId = String(file?.id || '');
    if (fileId && !refreshedFileIds.has(fileId)) omittedDriveFileIds.add(fileId);
  }

  const nextIndex = catalogIndexFromSongs(
    plan.manifest,
    [
      ...plan.reusableSongs,
      ...refreshedEntries.map(entry => catalogIndexSong(entry.song, entry.file))
    ],
    [...omittedDriveFileIds]
  );
  if (!readOnlyDrive) await writeNamedJsonFile(folderId, INDEX_FILE_NAME, nextIndex, indexFile);
  return nextIndex;
}

async function readCatalogIndex(folderId, permissionsInput = null) {
  const [file, listedFiles, permissions] = await Promise.all([
    findNamedJsonFile(folderId, INDEX_FILE_NAME),
    listJsonFiles(folderId),
    permissionsInput ? Promise.resolve(permissionsInput) : (GOOGLE_ONLY ? readPermissions() : Promise.resolve(null))
  ]);
  // The owner's private scores share this folder. Exclude files lacking an
  // authoritative public-library record before computing the manifest.
  const files = GOOGLE_ONLY ? listedFiles.filter(item => permissionForFile(permissions, item.id)) : listedFiles;
  if (!file) return rebuildCatalogIndex(folderId, files, permissions || permissionsInput);
  try {
    const normalized = normalizeCatalogIndex(await readDriveJson(file.id, 'INVALID_CATALOG_INDEX'));
    if (normalized && catalogIndexMatchesFiles(normalized, files)) return normalized;
    if (catalogIndexCoverageIsValid(normalized)) {
      return refreshCatalogIndex(folderId, file, normalized, files, permissions || permissionsInput);
    }
  } catch (error) {
    if (String(error?.message || error) !== 'INVALID_CATALOG_INDEX') throw error;
  }
  return rebuildCatalogIndex(folderId, files, permissions || permissionsInput, file);
}

async function readArtistMediaState() {
  const file = await findNamedJsonFile(PUBLIC_FOLDER_ID, ARTIST_MEDIA_FILE_NAME);
  const media = file
    ? normalizeArtistMedia(await readDriveJson(file.id, 'INVALID_ARTIST_MEDIA'))
    : normalizeArtistMedia({ version: 2, artists: {} });
  return { file, media };
}

async function readArtistMedia() {
  return (await readArtistMediaState()).media;
}

// Each account has its own record to avoid overwriting another user's profile.
let profileFolderRequest;
async function profileFolder(create = false) {
  const query = new URLSearchParams({ q: `'${PUBLIC_FOLDER_ID}' in parents and trashed = false and mimeType = 'application/vnd.google-apps.folder' and name = 'Users'`, fields: 'files(id)', pageSize: '100' });
  const find = async () => (await (await driveFetch(`/files?${query}`)).json()).files?.[0]?.id;
  if (!create) return find();
  if (!profileFolderRequest) profileFolderRequest = (async () => {
    const existing = await find();
    if (existing) return existing;
    const response = await driveFetch('/files?fields=id', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ name: 'Users', mimeType: 'application/vnd.google-apps.folder', parents: [PUBLIC_FOLDER_ID] }) });
    return (await response.json()).id;
  })().finally(() => { profileFolderRequest = null; });
  return profileFolderRequest;
}

function profileFileName(username) {
  const id = String(username || '').match(/^google:([A-Za-z0-9_-]+)$/)?.[1];
  return id ? `user-${id}.json` : null;
}

async function readPublicProfile(username, folder) {
  const name = profileFileName(username);
  if (!name) return null;
  const id = folder ?? await profileFolder();
  if (!id) return null;
  const file = await findNamedJsonFile(id, name);
  if (!file) return null;
  const record = await readDriveJson(file.id, 'INVALID_PROFILE');
  return record.username === username ? record : null;
}

function profileAvatarUrl(record) {
  return record?.avatar ? `/api?action=avatar&user=${encodeURIComponent(record.username)}&v=${encodeURIComponent(record.updatedAt || '')}` : '';
}

export function validateProfileAvatar(value) {
  if (value === '') return '';
  if (typeof value !== 'string' || value.length > 180000 || !/^data:image\/jpeg;base64,[A-Za-z0-9+/]+={0,2}$/.test(value)) throw new Error('INVALID_AVATAR');
  const bytes = Buffer.from(value.split(',')[1], 'base64');
  if (bytes.length < 4 || bytes[0] !== 255 || bytes[1] !== 216 || bytes.at(-2) !== 255 || bytes.at(-1) !== 217) throw new Error('INVALID_AVATAR');
  return value;
}

async function updatePublicProfile(session, displayName, avatar) {
  const name = profileFileName(session.username);
  if (!name) throw new Error('PROFILE_FORBIDDEN');
  const folder = await profileFolder(true);
  const previous = await readPublicProfile(session.username, folder);
  const record = { username: session.username, displayName, avatar: avatar === undefined ? previous?.avatar || '' : validateProfileAvatar(avatar), updatedAt: Date.now() };
  await writeNamedJsonFile(folder, name, record);
  return record;
}

async function ensureArtistMediaEntry(artistName, albumName = '') {
  const state = await readArtistMediaState();
  const ensured = ensureArtistAlbumData(state.media, artistName, albumName);
  if (!ensured.changed) return ensured.media;
  await writeNamedJsonFile(PUBLIC_FOLDER_ID, ARTIST_MEDIA_FILE_NAME, ensured.media, state.file);
  return ensured.media;
}

async function artistWorks(artistName) {
  const artist = String(artistName || '').trim();
  if (!artist) return [];
  const [publicIndex, testIndex] = await Promise.all([
    readCatalogIndex(PUBLIC_FOLDER_ID),
    TEST_FOLDER_ID ? readCatalogIndex(TEST_FOLDER_ID) : Promise.resolve(null)
  ]);
  return [...(publicIndex?.works || []), ...(testIndex?.works || [])]
    .filter(work => String(work?.artist || '').trim() === artist);
}

async function pruneArtistMediaIfUnused(artistName, albumName = '') {
  const artist = String(artistName || '').trim();
  const album = String(albumName || '').trim();
  if (!artist) return false;

  const works = await artistWorks(artist);
  const state = await readArtistMediaState();
  const next = works.length
    ? (album && !works.some(work => String(work?.album || '').trim() === album)
        ? removeArtistAlbumData(state.media, artist, album)
        : { media: state.media, changed: false })
    : removeArtistProfileData(state.media, artist);

  if (!next.changed) return false;
  await writeNamedJsonFile(PUBLIC_FOLDER_ID, ARTIST_MEDIA_FILE_NAME, next.media, state.file);
  return true;
}

async function createSongFile(folderId, song, permission) {
  const persisted = cleanSongForWrite(song);
  const normalizedPermission = normalizePermissionRecord(permission);
  if (!normalizedPermission) throw new Error('INVALID_PERMISSION_RECORD');
  if (persisted.artist.trim()) await ensureArtistMediaEntry(persisted.artist, persisted.album);

  const boundary = `opentab_${crypto.randomBytes(12).toString('hex')}`;
  const metadata = JSON.stringify({ name: songFileName(persisted), parents: [folderId] });
  const media = JSON.stringify(persisted, null, 2);
  const body = [
    `--${boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n${metadata}\r\n`,
    `--${boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n${media}\r\n`,
    `--${boundary}--`
  ].join('');
  const response = await driveFetch('/files?uploadType=multipart&fields=id,name,modifiedTime', {
    method: 'POST',
    upload: true,
    headers: { 'Content-Type': `multipart/related; boundary=${boundary}` },
    body
  });
  const file = await response.json();
  try {
    await writePermissionRecord(file.id, normalizedPermission);
  } catch (error) {
    await driveFetch(`/files/${encodeURIComponent(file.id)}`, { method: 'DELETE' }).catch(() => null);
    throw error;
  }
  return attachFileMeta(authoritativeSong(persisted, file, normalizedPermission), file);
}

async function updateSongFile(fileId, song, permission, previousSong = null) {
  const persisted = cleanSongForWrite(song);
  const previousArtist = String(previousSong?.artist || '').trim();
  const previousAlbum = String(previousSong?.album || '').trim();
  const nextArtist = persisted.artist.trim();
  const nextAlbum = persisted.album.trim();

  if (nextArtist) await ensureArtistMediaEntry(nextArtist, nextAlbum);
  const file = await updateNamedJsonFile(fileId, songFileName(persisted), persisted);
  if (previousArtist && (previousArtist !== nextArtist || previousAlbum !== nextAlbum)) {
    await pruneArtistMediaIfUnused(previousArtist, previousAlbum);
  }
  return attachFileMeta(authoritativeSong(persisted, file, permission), file);
}

async function readManagedEntry(fileId, permissionsInput = null) {
  const [{ file, folderId }, permissionValue] = await Promise.all([
    assertManagedFile(fileId),
    permissionsInput
      ? Promise.resolve(permissionForFile(permissionsInput, fileId))
      : readPermissionRecord(fileId).then(value => normalizePermissionRecord(value))
  ]);
  const permission = normalizePermissionRecord(permissionValue);
  if (!permission) throw new Error('PUBLIC_SONG_NOT_MANAGED');
  const raw = await readDriveJson(fileId);
  const song = authoritativeSong(raw, file, permission);
  if (!isManagedSong(song, folderId)) throw new Error('PUBLIC_SONG_NOT_MANAGED');
  return { file, folderId, song };
}

// Coalesce only overlapping anonymous catalog reads. Never retain a private library.
let publicCatalogRead = null;
async function managedPublicCatalog() {
  if (!publicCatalogRead) {
    const pending = buildPublicCatalog().finally(() => {
      if (publicCatalogRead === pending) publicCatalogRead = null;
    });
    publicCatalogRead = pending;
  }
  return publicCatalogRead;
}

async function buildPublicCatalog() {
  const permissions = await readPermissions();
  const [publicIndex, testIndex, media] = await Promise.all([
    readCatalogIndex(PUBLIC_FOLDER_ID, permissions),
    TEST_FOLDER_ID ? readCatalogIndex(TEST_FOLDER_ID, permissions) : Promise.resolve(null),
    readArtistMedia()
  ]);
  const songs = [...catalogApiSongs(publicIndex), ...catalogApiSongs(testIndex)]
    .map(item => attachCatalogPermission(item, permissionForFile(permissions, item?._driveFileId)))
    .filter(item => item?.public === true)
    .map(item => enrichSongMedia(item, media))
    .sort((a, b) => String(b._driveModifiedTime || '').localeCompare(String(a._driveModifiedTime || '')));
  const folder = await profileFolder();
  if (folder) {
    const owners = [...new Set(songs.map(songOwner).filter(profileFileName))];
    const profiles = new Map();
    for (let i = 0; i < owners.length; i += DRIVE_READ_CONCURRENCY) {
      await Promise.all(owners.slice(i, i + DRIVE_READ_CONCURRENCY).map(async owner => profiles.set(owner, await readPublicProfile(owner, folder))));
    }
    for (const song of songs) {
      const profile = profiles.get(songOwner(song));
      if (profile) Object.assign(song, { author: profile.displayName, authorAvatar: profileAvatarUrl(profile) });
    }
  }
  return { works: aggregateCatalogWorks(songs), songs };
}

function libraryMetadata(index, permissions, media) {
  return catalogApiSongs(index)
    .map(item => attachCatalogPermission(item, permissionForFile(permissions, item?._driveFileId)))
    .filter(Boolean)
    .map(item => enrichSongMedia(item, media));
}

async function userLibrary(session) {
  const [media, permissions] = await Promise.all([readArtistMedia(), readPermissions()]);
  if (session.role === 'admin') {
    const [publicIndex, testIndex] = await Promise.all([
      readCatalogIndex(PUBLIC_FOLDER_ID, permissions),
      readCatalogIndex(TEST_FOLDER_ID, permissions)
    ]);
    const publicSongs = libraryMetadata(publicIndex, permissions, media);
    const publishedUserSongs = libraryMetadata(testIndex, permissions, media).filter(song => songWasPublished(song));
    return [...publicSongs, ...publishedUserSongs]
      .sort((a, b) => String(b._driveModifiedTime || '').localeCompare(String(a._driveModifiedTime || '')));
  }
  const testIndex = await readCatalogIndex(TEST_FOLDER_ID, permissions);
  return libraryMetadata(testIndex, permissions, media)
    .filter(song => songOwner(song) === session.username)
    .sort((a, b) => String(b._driveModifiedTime || '').localeCompare(String(a._driveModifiedTime || '')));
}

function writeMeta(existingSong, session, patch = {}) {
  const owner = songOwner(existingSong);
  if (!owner) throw new Error('OWNER_REQUIRED');
  const existing = existingSong._opentab || {};
  const meta = {
    ...existing,
    ...patch,
    owner,
    updatedBy: session.username
  };
  if (meta.public === true || meta.publishedAt) meta.uploadedBy = owner;
  return normalizePermissionRecord(meta);
}

async function saveUserSong(session, song) {
  const fileId = String(song?._driveFileId || '').trim();
  if (!fileId) {
    const owner = session.username;
    const isAdmin = session.role === 'admin';
    const permission = {
      owner,
      public: isAdmin,
      ...(isAdmin ? { uploadedBy: owner, publishedAt: Date.now() } : {})
    };
    const folderId = isAdmin ? PUBLIC_FOLDER_ID : TEST_FOLDER_ID;
    return createSongFile(folderId, song, permission);
  }

  const entry = await readManagedEntry(fileId);
  if (!canEditSong(session, entry.song)) throw new Error('EDIT_FORBIDDEN');
  return updateSongFile(fileId, { ...song, name: entry.song.name, author: entry.song.author }, entry.song._opentab, entry.song);
}

async function renameSongArrangement(session, fileId, arrangementName) {
  const id = String(fileId || '').trim();
  const nextArrangementName = String(arrangementName || '').trim();
  if (!id) throw new Error('FILE_ID_REQUIRED');
  if (!nextArrangementName) throw new Error('ARRANGEMENT_NAME_REQUIRED');
  const entry = await readManagedEntry(id);
  if (!canEditSong(session, entry.song)) throw new Error('EDIT_FORBIDDEN');
  return updateSongFile(
    id,
    { ...entry.song, arrangementName: nextArrangementName, updatedAt: Date.now() },
    entry.song._opentab,
    entry.song
  );
}

async function publishSong(session, song) {
  const name = String(song?.name || '').trim();
  const arrangementName = String(song?.arrangementName || '').trim();
  const artist = String(song?.artist || '').trim();
  if (!name) throw new Error('NAME_REQUIRED');
  if (!arrangementName) throw new Error('ARRANGEMENT_NAME_REQUIRED');
  if (!artist) throw new Error('ARTIST_REQUIRED');
  const fileId = String(song?._driveFileId || '').trim();
  if (!fileId) throw new Error('SAVE_BEFORE_PUBLISH');
  const entry = await readManagedEntry(fileId);
  if (!canEditSong(session, entry.song)) throw new Error('EDIT_FORBIDDEN');
  const permission = writeMeta(entry.song, session, {
    public: true,
    publishedAt: entry.song?._opentab?.publishedAt || Date.now()
  });
  const saved = await updateSongFile(fileId, { ...song, name, arrangementName, artist, author: entry.song.author }, permission, entry.song);
  await writePermissionRecord(fileId, permission);
  return saved;
}

async function setPublicState(session, fileId, isPublic) {
  const entry = await readManagedEntry(fileId);
  if (!canUnlistSong(session, entry.song)) throw new Error('VISIBILITY_FORBIDDEN');
  const patch = { public: Boolean(isPublic) };
  if (patch.public) patch.publishedAt = entry.song?._opentab?.publishedAt || Date.now();
  const permission = writeMeta(entry.song, session, patch);
  await writePermissionRecord(fileId, permission);
  return attachFileMeta(authoritativeSong(entry.song, entry.file, permission), entry.file);
}

async function deleteUserSong(session, fileId) {
  const entry = await readManagedEntry(fileId);
  if (!canDeleteSong(session, entry.song)) throw new Error('DELETE_FORBIDDEN');
  const artist = String(entry.song?.artist || '').trim();
  const album = String(entry.song?.album || '').trim();
  await driveFetch(`/files/${encodeURIComponent(fileId)}`, { method: 'DELETE' });
  await deletePermissionRecord(fileId).catch(error => {
    console.error('Failed to delete permission record after score delete', error);
  });
  if (artist) await pruneArtistMediaIfUnused(artist, album);
}

async function clonePublicToTest(fileId, session) {
  if (session.role === 'admin') throw new Error('ADMIN_LIBRARY_IS_PUBLIC_LIBRARY');
  const entry = await readManagedEntry(fileId);
  if (!songIsPublic(entry.song)) throw new Error('PUBLIC_SONG_NOT_AVAILABLE');
  const copy = structuredClone(entry.song);
  delete copy._opentab;
  delete copy._driveFileId;
  delete copy._driveFileName;
  delete copy._driveModifiedTime;
  delete copy.cover;
  delete copy.artistImage;
  copy.id = `song-${Date.now().toString(36)}-${crypto.randomBytes(3).toString('hex')}`;
  copy.arrangementId = createCatalogId('arr');
  copy.createdAt = Date.now();
  copy.updatedAt = Date.now();
  return createSongFile(TEST_FOLDER_ID, copy, {
    owner: session.username,
    public: false,
    sourcePublicFileId: fileId
  });
}

// Personal links are saved in Drive descriptions, not trusted ACL records. A stale
// link may be replaced, but must never grant ownership of another public file.
export async function resolveOwnedPublicLink(fileId, username, {
  readPermission = readPermissionRecord,
  readFile = fileMetadata,
  readSong = readDriveJson,
  publicFolderId = PUBLIC_FOLDER_ID
} = {}) {
  if (!fileId) return null;
  if (!/^[A-Za-z0-9_-]+$/.test(fileId)) throw new Error('PUBLIC_LINK_FORBIDDEN');
  const permission = await readPermission(fileId);
  if (permission && permission.owner !== username) throw new Error('PUBLIC_LINK_FORBIDDEN');

  let file;
  try {
    file = await readFile(fileId);
  } catch (error) {
    if (String(error?.message || error).split(':')[0] === 'DRIVE_GET_404') return null;
    throw error;
  }
  if (file.trashed) return null;
  if (file.id !== fileId || file.mimeType !== 'application/json'
      || !file.parents?.includes(publicFolderId) || RESERVED_JSON_NAMES.has(file.name)) {
    throw new Error('PUBLIC_LINK_FORBIDDEN');
  }
  // No authoritative sidecar: do not modify an unregistered public file on the
  // basis of a user-editable description. A separate, verified copy is safe.
  if (!permission) return null;
  const song = authoritativeSong(await readSong(fileId), file, permission);
  return { file, folderId: publicFolderId, song };
}

export async function publishPersonalSong({ personal, input, id, owned, session, sharedOwnerFolder }, {
  resolveLink = resolveOwnedPublicLink,
  assertFile = assertManagedFile,
  readPermission = readPermissionRecord,
  writePermission = writePermissionRecord,
  createPublic = createSongFile,
  updatePublic = updateSongFile,
  ensureMedia = ensureArtistMediaEntry,
  publicFolderId = PUBLIC_FOLDER_ID
} = {}) {
  for (const key of ['name','arrangementName','artist']) {
    if (!String(input?.[key] || '').trim()) throw new Error(key.toUpperCase()+'_REQUIRED');
  }
  // The handler obtained owned via personal.read(id), which verifies the Google
  // account, parent folder and appProperties. Bind the input to that exact file.
  if (!isPersonalId(id) || owned?._driveFileId !== id || songOwner(owned) !== session.username
      || (input._driveFileId && input._driveFileId !== id)) throw new Error('PERSONAL_FILE_FORBIDDEN');
  const link = owned._opentab || {};
  const raw = id.slice(9);
  const publishedAt = link.publishedAt || Date.now();
  const permission = { owner:session.username, public:true, uploadedBy:session.username, updatedBy:session.username, publishedAt };

  if (sharedOwnerFolder) {
    // Admin's private and public score are the SAME file. A missing sidecar
    // should not prevent registration of an already authenticated personal file.
    if (!session.isOwner || session.folderId !== publicFolderId) throw new Error('PUBLIC_LINK_FORBIDDEN');
    if (link.publicFileId && link.publicFileId !== raw) {
      // Never overwrite a different, still valid public link.
      if (await resolveLink(link.publicFileId, session.username)) throw new Error('PUBLIC_LINK_FORBIDDEN');
    }
    const { file, folderId } = await assertFile(raw);
    if (file.id !== raw || folderId !== publicFolderId) throw new Error('PUBLIC_LINK_FORBIDDEN');
    const existingPermission = await readPermission(raw);
    if (existingPermission && existingPermission.owner !== session.username) throw new Error('PUBLIC_LINK_FORBIDDEN');

    const privateSong = await personal.save({ ...input, _driveFileId:id });
    if (privateSong.artist) await ensureMedia(privateSong.artist, privateSong.album);
    await writePermission(raw, permission);
    const updated = await personal.save(privateSong, { link:{ public:true, publicFileId:raw, publishedAt } });
    return { song:{ ...updated, _driveFileId:raw }, privateSong:updated };
  }

  // Ordinary user: only update a public file with an authoritative, matching
  // owner. Missing and deleted links get a new copy, not a permission takeover.
  const entry = await resolveLink(link.publicFileId, session.username);
  const privateSong = await personal.save({ ...input, _driveFileId:id });
  const publicSong = entry
    ? await updatePublic(entry.file.id, privateSong, permission, entry.song)
    : await createPublic(publicFolderId, privateSong, permission);
  if (entry) await writePermission(entry.file.id, permission);
  const updated = await personal.save(privateSong, { link:{ public:true, publicFileId:publicSong._driveFileId, publishedAt } });
  return { song:publicSong, privateSong:updated };
}

async function handleGoogleLibrary(req, res, action, session) {
  const personal = new PersonalLibrary(session, cleanSongForWrite, songFileName);
  const sharedOwnerFolder = session.isOwner === true && session.folderId === PUBLIC_FOLDER_ID;
  const reply = value => { json(res, 200, value); return true; };
  const enrich = async song => enrichSongMedia(song, await readArtistMedia());
  if (action === 'library' && req.method === 'GET') {
    const [songs, media] = await Promise.all([personal.list(), readArtistMedia()]);
    return reply({ songs: songs.map(song => enrichSongMedia(song, media)) });
  }
  if (req.method !== 'POST' || !['profile','save','delete','rename','visibility','hide','publish','clone'].includes(action)) return false;
  const body = await readBody(req);
  // Legacy central operations still require their existing ACLs.
  req.body = body;
  let id = String(body.fileId || body.song?._driveFileId || '');
  // Public catalog carries the raw Drive ID. Use the Google-authenticated
  // personal-file ownership check instead of requiring a sidecar that may be missing.
  if (sharedOwnerFolder && id && !isPersonalId(id) && ['save','rename','delete','visibility','hide','publish'].includes(action)) {
    let verifiedPersonal = false;
    try {
      await personal.file('personal:' + id);
      verifiedPersonal = true;
    } catch (error) {
      if (!['PERSONAL_FILE_FORBIDDEN','PERSONAL_FILE_NOT_AVAILABLE','PERSONAL_DRIVE_403'].includes(error?.message)) throw error;
    }
    if (verifiedPersonal) {
      id = 'personal:' + id;
      if (body.song) body.song = { ...body.song, _driveFileId:id };
      if (body.fileId) body.fileId = id;
    }
    // Other users' public files still follow the original, authoritative ACL path.
  }
  if (action === 'profile') {
    if (body.avatar !== undefined) validateProfileAvatar(body.avatar);
    const displayName = await personal.profile(body.displayName);
    const profile = await updatePublicProfile(session, displayName, body.avatar);
    const next = { ...session, displayName };
    setGoogleSession(res, next);
    return reply({ user: { ...publicSession(next), avatar: profileAvatarUrl(profile) } });
  }
  if (action === 'clone') {
    const entry = await readManagedEntry(id);
    if (!songIsPublic(entry.song)) throw new Error('PUBLIC_SONG_NOT_AVAILABLE');
    const copy = { ...entry.song, id: createCatalogId('song'), arrangementId: createCatalogId('arr'), createdAt: Date.now() };
    return reply({ song: await enrich(await personal.save(copy, { create:true, link:{ sourcePublicFileId:id, sourceAuthor:entry.song.author || entry.song._opentab?.uploadedBy || '' } })) });
  }
  if (action === 'save' && (!id || isPersonalId(id))) return reply({ song: await enrich(await personal.save(body.song)) });
  if (!isPersonalId(id)) { if (action === 'publish' && !id) throw new Error('SAVE_BEFORE_PUBLISH'); return false; }
  const owned = await personal.read(id);
  const link = owned._opentab;
  async function linkedPublic() {
    if (!link.publicFileId) return null;
    const entry = await readManagedEntry(link.publicFileId);
    if (entry.folderId !== PUBLIC_FOLDER_ID || songOwner(entry.song) !== session.username) throw new Error('PUBLIC_LINK_FORBIDDEN');
    return entry;
  }
  if (action === 'rename') return reply({ song: await enrich(await personal.rename(id, body.arrangementName)) });
  if (action === 'delete') {
    const entry = await linkedPublic();
    if (entry) await setPublicState(session, entry.file.id, false);
    await personal.remove(id);
    if (entry && sharedOwnerFolder && entry.file.id === id.slice(9)) await deletePermissionRecord(entry.file.id);
    return reply({ ok: true });
  }
  if (action === 'visibility' || action === 'hide') {
    const visible = action === 'visibility' ? Boolean(body.public) : !body.hidden;
    const entry = await linkedPublic();
    if (!entry) throw new Error('PUBLISH_REQUIRED');
    await setPublicState(session, entry.file.id, visible);
    return reply({ song: await enrich(await personal.save(owned, { link:{ public:visible } })) });
  }
  if (action === 'publish') {
    const result = await publishPersonalSong({ personal, input:body.song, id, owned, session, sharedOwnerFolder });
    const [song, privateSong] = await Promise.all([enrich(result.song), enrich(result.privateSong)]);
    return reply({ song, privateSong });
  }
  return false;
}

function publicSession(session) {
  return session ? { username: session.username, role: session.role, ...(session.provider === 'google' ? { provider: 'google', displayName: session.displayName, isOwner: session.isOwner === true } : {}) } : null;
}

export default async function handler(req, res) {
  try {
    const requestUrl = new URL(req.url, `https://${req.headers.host || 'localhost'}`);
    const action = requestUrl.searchParams.get('action') || 'session';

    if (req.method === 'OPTIONS') return json(res, 204, {});
    if (!['GET', 'HEAD'].includes(req.method) && !requireSameOrigin(req, res)) return;

    if (req.method === 'GET' && action === 'session' && (requestUrl.searchParams.has('code') || requestUrl.searchParams.has('error'))) {
      return googleCallback(req, res, requestUrl, preparePersonalLibrary);
    }
    if (action === 'google-start' && req.method === 'GET') return googleStart(req, res);
    if (action === 'session' && req.method === 'GET') {
      const session = currentSession(req);
      const user = publicSession(session);
      if (session?.provider === 'google') {
        const profile = await readPublicProfile(session.username).catch(error => { console.error('Profile lookup failed', error); return null; });
        if (profile) Object.assign(user, { displayName: profile.displayName, avatar: profileAvatarUrl(profile) });
      }
      return json(res, 200, { user, googleOAuthEnabled: googleConfigured(), legacyLoginEnabled: !googleConfigured() && process.env.GOOGLE_AUTH_REQUIRED !== '1' });
    }

    if (action === 'avatar' && req.method === 'GET') {
      const profile = await readPublicProfile(requestUrl.searchParams.get('user'));
      if (!profile?.avatar) return json(res, 404, { error: 'AVATAR_NOT_AVAILABLE' });
      const data = validateProfileAvatar(profile.avatar);
      res.statusCode = 200;
      res.setHeader('Content-Type', 'image/jpeg');
      res.setHeader('X-Content-Type-Options', 'nosniff');
      res.setHeader('Cache-Control', 'public, max-age=300');
      return res.end(Buffer.from(data.split(',')[1], 'base64'));
    }

    if (action === 'login' && req.method === 'POST') {
      if (googleConfigured() || process.env.GOOGLE_AUTH_REQUIRED === '1') return json(res, 403, { error: 'GOOGLE_LOGIN_REQUIRED' });
      const body = await readBody(req);
      const user = verifyCredentials(body.username, body.password);
      if (!user) return json(res, 401, { error: 'INVALID_CREDENTIALS' });
      const session = { ...user, exp: Date.now() + SESSION_TTL_SECONDS * 1000 };
      setSessionCookie(res, session);
      return json(res, 200, { user: publicSession(session) });
    }

    if (action === 'logout' && req.method === 'POST') {
      clearSessionCookie(res);
      clearGoogleCookies(res);
      return json(res, 200, { ok: true });
    }

    if (action === 'catalog' && req.method === 'GET') {
      return json(res, 200, await managedPublicCatalog());
    }

    if (action === 'catalog-song' && req.method === 'GET') {
      const fileId = requestUrl.searchParams.get('fileId');
      if (!fileId) return json(res, 400, { error: 'FILE_ID_REQUIRED' });
      if (isPersonalId(fileId)) {
        const session = requireSession(req, res);
        if (!session) return;
        if (session.provider !== 'google') return json(res, 403, { error: 'PERSONAL_FILE_FORBIDDEN' });
        const [song, media] = await Promise.all([new PersonalLibrary(session, cleanSongForWrite, songFileName).read(fileId), readArtistMedia()]);
        return json(res, 200, { song: enrichSongMedia(song, media) });
      }
      const [entry, media] = await Promise.all([readManagedEntry(fileId), readArtistMedia()]);
      const session = currentSession(req);
      if (!songIsPublic(entry.song) && !canEditSong(session, entry.song)) {
        return json(res, 404, { error: 'PUBLIC_SONG_NOT_AVAILABLE' });
      }
      return json(res, 200, {
        song: enrichSongMedia(attachFileMeta(entry.song, entry.file), media)
      });
    }

    const session = requireSession(req, res);
    if (!session) return;
    if (session.provider === 'google') {
      const handled = await handleGoogleLibrary(req, res, action, session);
      if (handled) return;
    }

    if (action === 'library' && req.method === 'GET') {
      return json(res, 200, { songs: await userLibrary(session) });
    }

    if (action === 'save' && req.method === 'POST') {
      const body = await readBody(req);
      const saved = await saveUserSong(session, body.song);
      return json(res, 200, { song: enrichSongMedia(saved, await readArtistMedia()) });
    }

    if (action === 'delete' && req.method === 'POST') {
      const body = await readBody(req);
      if (!body.fileId) return json(res, 400, { error: 'FILE_ID_REQUIRED' });
      await deleteUserSong(session, body.fileId);
      return json(res, 200, { ok: true });
    }

    if (action === 'rename' && req.method === 'POST') {
      const body = await readBody(req);
      const saved = await renameSongArrangement(session, body.fileId, body.arrangementName);
      return json(res, 200, { song: enrichSongMedia(saved, await readArtistMedia()) });
    }

    if (action === 'visibility' && req.method === 'POST') {
      const body = await readBody(req);
      if (!body.fileId) return json(res, 400, { error: 'FILE_ID_REQUIRED' });
      const saved = await setPublicState(session, body.fileId, body.public);
      return json(res, 200, { song: enrichSongMedia(saved, await readArtistMedia()) });
    }

    if (action === 'hide' && req.method === 'POST') {
      const body = await readBody(req);
      if (!body.fileId) return json(res, 400, { error: 'FILE_ID_REQUIRED' });
      const saved = await setPublicState(session, body.fileId, !body.hidden);
      return json(res, 200, { song: enrichSongMedia(saved, await readArtistMedia()) });
    }

    if (action === 'publish' && req.method === 'POST') {
      const body = await readBody(req);
      const saved = await publishSong(session, body.song);
      return json(res, 200, { song: enrichSongMedia(saved, await readArtistMedia()) });
    }

    if (action === 'clone' && req.method === 'POST') {
      const body = await readBody(req);
      if (!body.fileId) return json(res, 400, { error: 'FILE_ID_REQUIRED' });
      const saved = await clonePublicToTest(body.fileId, session);
      return json(res, 200, { song: enrichSongMedia(saved, await readArtistMedia()) });
    }

    return json(res, 404, { error: 'NOT_FOUND' });
  } catch (error) {
    const message = String(error?.message || error || 'UNKNOWN_ERROR');
    const forbidden = message.includes('_FORBIDDEN') || message.includes('OUTSIDE_LIBRARY');
    const notFound = message.includes('NOT_AVAILABLE') || message.includes('NOT_MANAGED');
    const badRequest = message.includes('_REQUIRED') || message.includes('INVALID_');
    const status = message === 'GOOGLE_REAUTH_REQUIRED' ? 401 : forbidden
      ? 403
      : notFound
        ? 404
        : badRequest
          ? 400
          : message === 'ADMIN_LIBRARY_IS_PUBLIC_LIBRARY'
            ? 409
            : 500;
    if (status >= 500) console.error(error);
    return json(res, status, { error: message.split(':')[0] });
  }
}
