import crypto from 'node:crypto';

const COOKIE = 'opentab_google';
const STATE_COOKIE = 'opentab_oauth';
const SESSION_MS = 12 * 3600_000;
const SCOPE = 'openid email profile https://www.googleapis.com/auth/drive.file';
const random = () => crypto.randomBytes(32).toString('base64url');
const digest = value => crypto.createHash('sha256').update(value).digest('base64url');

export function googleConfigured() {
  const { GOOGLE_WEB_CLIENT_ID: id, GOOGLE_WEB_CLIENT_SECRET: secret, GOOGLE_WEB_REDIRECT_URI: uri, SESSION_SECRET: sessionSecret } = process.env;
  if (!id || !secret || !uri || !sessionSecret) return false;
  try { const url = new URL(uri); return url.pathname === '/api' && !url.search && !url.hash && (url.protocol === 'https:' || (url.protocol === 'http:' && url.hostname === '127.0.0.1')); }
  catch { return false; }
}

function key() {
  if (!process.env.SESSION_SECRET) throw new Error('SESSION_SECRET_MISSING');
  return crypto.createHash('sha256').update('opentab-google-v1:' + process.env.SESSION_SECRET).digest();
}

export function seal(value, purpose) {
  const iv = crypto.randomBytes(12);
  const cipher = crypto.createCipheriv('aes-256-gcm', key(), iv);
  cipher.setAAD(Buffer.from(purpose));
  const data = Buffer.concat([cipher.update(JSON.stringify(value), 'utf8'), cipher.final()]);
  return [iv, data, cipher.getAuthTag()].map(x => x.toString('base64url')).join('.');
}

export function unseal(value, purpose) {
  try {
    const [iv, data, tag, extra] = String(value || '').split('.');
    if (!iv || !data || !tag || extra) return null;
    const decipher = crypto.createDecipheriv('aes-256-gcm', key(), Buffer.from(iv, 'base64url'));
    decipher.setAAD(Buffer.from(purpose));
    decipher.setAuthTag(Buffer.from(tag, 'base64url'));
    const payload = JSON.parse(Buffer.concat([decipher.update(Buffer.from(data, 'base64url')), decipher.final()]).toString('utf8'));
    return Number(payload.exp) > Date.now() ? payload : null;
  } catch { return null; }
}

function cookie(req, name) {
  return String(req.headers.cookie || '').split(';').map(x => x.trim()).find(x => x.startsWith(name + '='))?.slice(name.length + 1) || '';
}

function setCookie(res, name, value, age) {
  const secure = !process.env.GOOGLE_WEB_REDIRECT_URI?.startsWith('http://127.0.0.1:');
  const previous = res.getHeader('Set-Cookie') || [];
  res.setHeader('Set-Cookie', [...(Array.isArray(previous) ? previous : [previous]), name + '=' + value + '; Path=/; HttpOnly; SameSite=Lax; Max-Age=' + age + (secure ? '; Secure' : '')]);
}
export function clearGoogleCookies(res) { setCookie(res, COOKIE, '', 0); setCookie(res, STATE_COOKIE, '', 0); }
const redirect = (res, location) => { res.statusCode = 303; res.setHeader('Location',location); res.setHeader('Cache-Control','no-store'); res.setHeader('Referrer-Policy','no-referrer'); res.end(); };

export function googleSession(req) {
  if (!googleConfigured()) return null;
  const value = unseal(cookie(req, COOKIE), COOKIE);
  if (!value || !/^google:[A-Za-z0-9_-]+$/.test(value.username) || !value.refreshToken || !value.folderId) return null;
  // Re-evaluate privilege from the verified identity and server-only configuration.
  return { ...value, ...identityFromVerifiedProfile({ sub: value.sub, email: value.email, email_verified:true }), displayName:value.displayName };
}
export function setGoogleSession(res, session) {
  setCookie(res, COOKIE, seal(session, COOKIE), Math.max(0,Math.floor((session.exp-Date.now())/1000)));
}

export function identityFromVerifiedProfile(profile, ownerEmail=process.env.GOOGLE_OWNER_EMAIL) {
  const sub = String(profile?.sub || '');
  const email = String(profile?.email || '').trim().toLowerCase();
  if (!/^[A-Za-z0-9_-]{1,128}$/.test(sub) || !email.includes('@') || profile?.email_verified !== true) throw new Error('GOOGLE_IDENTITY_UNVERIFIED');
  const owner = Boolean(ownerEmail && email === ownerEmail.trim().toLowerCase());
  return { provider:'google', sub, username:'google:'+sub, email, displayName:email.split('@')[0].slice(0,80), role:owner?'admin':'user', isOwner:owner };
}

export function googleStart(req,res) {
  if (!googleConfigured()) throw new Error('GOOGLE_OAUTH_NOT_CONFIGURED');
  const state=random(), verifier=random();
  setCookie(res,STATE_COOKIE,seal({state,verifier,exp:Date.now()+600_000},STATE_COOKIE),600);
  const url=new URL('https://accounts.google.com/o/oauth2/v2/auth');
  url.search=new URLSearchParams({client_id:process.env.GOOGLE_WEB_CLIENT_ID,redirect_uri:process.env.GOOGLE_WEB_REDIRECT_URI,response_type:'code',scope:SCOPE,access_type:'offline',prompt:'consent select_account',state,code_challenge:digest(verifier),code_challenge_method:'S256'}).toString();
  redirect(res,url.toString());
}

async function tokenRequest(params, fetchImpl=fetch) {
  const res=await fetchImpl('https://oauth2.googleapis.com/token',{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded'},body:new URLSearchParams({client_id:process.env.GOOGLE_WEB_CLIENT_ID,client_secret:process.env.GOOGLE_WEB_CLIENT_SECRET,...params})});
  const data=await res.json().catch(()=>({}));
  if (!res.ok || !data.access_token) throw new Error(data.error==='invalid_grant'?'GOOGLE_REAUTH_REQUIRED':'GOOGLE_TOKEN_FAILED');
  return data;
}

export async function googleCallback(req,res,url,prepareLibrary,fetchImpl=fetch) {
  const saved=unseal(cookie(req,STATE_COOKIE),STATE_COOKIE);
  setCookie(res,STATE_COOKIE,'',0);
  try {
    const code=url.searchParams.get('code');
    if (!saved || !code || saved.state!==url.searchParams.get('state')) throw new Error('GOOGLE_INVALID_STATE');
    const token=await tokenRequest({code,code_verifier:saved.verifier,grant_type:'authorization_code',redirect_uri:process.env.GOOGLE_WEB_REDIRECT_URI},fetchImpl);
    if (!token.refresh_token || !String(token.scope||'').split(' ').includes('https://www.googleapis.com/auth/drive.file')) throw new Error('GOOGLE_DRIVE_CONSENT_REQUIRED');
    // The access token comes directly from Google's token endpoint, not from the browser.
    const response=await fetchImpl('https://openidconnect.googleapis.com/v1/userinfo',{headers:{Authorization:'Bearer '+token.access_token}});
    if (!response.ok) throw new Error('GOOGLE_IDENTITY_UNVERIFIED');
    const identity=identityFromVerifiedProfile(await response.json());
    const folder=await prepareLibrary(identity,token.access_token);
    const session={...identity,displayName:folder.displayName||identity.displayName,folderId:folder.id,refreshToken:token.refresh_token,exp:Date.now()+SESSION_MS};
    cacheToken(session,token);
    setGoogleSession(res,session);
    redirect(res,'/#/library');
  } catch(error) {
    // No authorization code, credential, or upstream response is logged.
    console.warn('Google login failed:',String(error?.message||'UNKNOWN').split(':')[0]);
    redirect(res,'/?google_error=1#/catalog');
  }
}

const accessCache=new Map();
function cacheKey(session) { return digest(session.refreshToken); }
function cacheToken(session, token) {
  if(accessCache.size>=128) accessCache.delete(accessCache.keys().next().value);
  accessCache.set(cacheKey(session),{token:token.access_token,exp:Date.now()+Math.max(60,Number(token.expires_in)||3600)*1000});
}
export async function googleAccessToken(session) {
  const id=cacheKey(session), cached=accessCache.get(id);
  if(cached?.token && cached.exp>Date.now()+60_000) return cached.token;
  if(cached?.pending) return cached.pending;
  const pending=tokenRequest({refresh_token:session.refreshToken,grant_type:'refresh_token'}).then(token=>{cacheToken(session,token);return token.access_token;}).catch(error=>{accessCache.delete(id);throw error;});
  accessCache.set(id,{pending});
  return pending;
}
