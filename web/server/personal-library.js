import crypto from 'node:crypto';
import { googleAccessToken } from './google-auth.js';
const FOLDER_MIME='application/vnd.google-apps.folder';
const FIELDS='id,name,description,appProperties,parents,mimeType,trashed,modifiedTime';
const META_KEYS=['id','workId','arrangementId','arrangementName','name','artist','author','album','source','playStyle','difficulty','difficultyScale','tempo','capo','beatsPerMeasure','createdAt','updatedAt'];
const safeId=id=>/^[A-Za-z0-9_-]+$/.test(String(id||''));
export const isPersonalId=id=>String(id||'').startsWith('personal:');
const rawId=id=>{const value=String(id||'').slice(9);if(!isPersonalId(id)||!safeId(value))throw new Error('INVALID_PERSONAL_FILE_ID');return value;};
const parse=value=>{try{return JSON.parse(value||'{}');}catch{return {};}};
const metadata=song=>Object.fromEntries(META_KEYS.filter(k=>song[k]!==undefined).map(k=>[k,song[k]]));
const request=async(token,path,{method='GET',body,upload=false,headers={}}={})=>{
 const base=upload?'https://www.googleapis.com/upload/drive/v3':'https://www.googleapis.com/drive/v3';
 const response=await fetch(base+path,{method,headers:{Authorization:'Bearer '+token,...headers},body});
 if(!response.ok)throw new Error(response.status===404?'PERSONAL_FILE_NOT_AVAILABLE':'PERSONAL_DRIVE_'+response.status);
 return response;
};
const list=async(token,q)=>{
 const rows=[];let pageToken;
 do{const p=new URLSearchParams({q,fields:'nextPageToken,files('+FIELDS+')',pageSize:'1000',orderBy:'createdTime asc'});if(pageToken)p.set('pageToken',pageToken);
 const r=await(await request(token,'/files?'+p)).json();rows.push(...(r.files||[]));pageToken=r.nextPageToken;}while(pageToken);
 return rows;
};
const jsonWrite=(token,path,method,value)=>request(token,path,{method,headers:{'Content-Type':'application/json'},body:JSON.stringify(value)}).then(r=>r.json());
const folderQuery=sub=>"trashed=false and mimeType='"+FOLDER_MIME+"' and appProperties has { key='ogtLibrary' and value='"+sub+"' }";
const pendingFolders=new Map();
export async function preparePersonalLibrary(identity,token){
 const sub=identity.sub;
 if(!safeId(sub))throw new Error('INVALID_GOOGLE_SUB');
 if(pendingFolders.has(sub))return pendingFolders.get(sub);
 const pending=(async()=>{
 const rows=await list(token,folderQuery(sub));
 const folder=rows[0]||await jsonWrite(token,'/files?fields='+encodeURIComponent(FIELDS),'POST',{name:'OpenGuitarTAB',mimeType:FOLDER_MIME,appProperties:{ogtLibrary:sub}});
 return {id:folder.id,displayName:String(parse(folder.description).displayName||identity.displayName).slice(0,80)};
 })().finally(()=>pendingFolders.delete(sub));
 pendingFolders.set(sub,pending);return pending;
}
export class PersonalLibrary {
 constructor(session,clean,filename){this.session=session;this.clean=clean;this.filename=filename;}
 token(){return googleAccessToken(this.session);}
 async file(id){
  const token=await this.token(), key=rawId(id);
  const file=await(await request(token,'/files/'+key+'?fields='+encodeURIComponent(FIELDS))).json();
  if(file.trashed||file.mimeType!=='application/json'||!file.parents?.includes(this.session.folderId)||file.appProperties?.ogtScore!==this.session.sub)throw new Error('PERSONAL_FILE_FORBIDDEN');
  return {file,token};
 }
 attach(song,file,link={}){
  return {...song,owner:this.session.username,public:Boolean(link.public),_driveFileId:'personal:'+file.id,_driveFileName:file.name,_driveModifiedTime:file.modifiedTime||'',_opentab:{owner:this.session.username,public:Boolean(link.public),...(link.publicFileId?{publicFileId:link.publicFileId,publishedAt:link.publishedAt||1}:{}),...(link.sourcePublicFileId?{sourcePublicFileId:link.sourcePublicFileId,sourceAuthor:link.sourceAuthor||''}:{})}};
 }
 async list(){
  const token=await this.token();
  if(!safeId(this.session.folderId))throw new Error('INVALID_PERSONAL_FOLDER');
  const rows=await list(token,"'"+this.session.folderId+"' in parents and trashed=false and mimeType='application/json' and appProperties has { key='ogtScore' and value='"+this.session.sub+"' }");
  return rows.map(file=>{const d=parse(file.description);return this.attach(d.song||{id:file.id,name:file.name.replace(/\.json$/,''),arrangementName:file.name.replace(/\.json$/,'')},file,d.link);}).sort((a,b)=>b._driveModifiedTime.localeCompare(a._driveModifiedTime));
 }
 async read(id){
  const {file,token}=await this.file(id);
  const song=await(await request(token,'/files/'+file.id+'?alt=media')).json();
  return this.attach(this.clean(song),file,parse(file.description).link);
 }
 async save(song,{link:patch,create=false}={}){
  const existing=!create&&song?._driveFileId?await this.file(song._driveFileId):null;
  const previous=existing?parse(existing.file.description):{};
  const oldLink=previous.link||{};
  const link={...oldLink,...patch};
  const token=existing?.token||await this.token();
  // New files always get a fresh arrangement identity; edits retain the stored identity.
  const arrangementId=existing?(previous.song?.arrangementId||'arr-drive-'+existing.file.id):'arr-'+crypto.randomUUID();
  const persisted=this.clean({...song,arrangementId,author:this.session.displayName,updatedAt:Date.now()});
  const filename=this.filename(persisted);
  const info={name:filename,description:JSON.stringify({song:metadata(persisted),link}),...(existing?{}:{parents:[this.session.folderId],appProperties:{ogtScore:this.session.sub}})};
  const boundary='ogt_'+crypto.randomBytes(12).toString('hex');
  const body=['--'+boundary+'\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n'+JSON.stringify(info),'--'+boundary+'\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n'+JSON.stringify(persisted),'--'+boundary+'--'].join('\r\n');
  const file=await(await request(token,'/files'+(existing?'/'+existing.file.id:'')+'?uploadType=multipart&fields='+encodeURIComponent(FIELDS),{method:existing?'PATCH':'POST',upload:true,body,headers:{'Content-Type':'multipart/related; boundary='+boundary}})).json();
  return this.attach(persisted,file,link);
 }
 async rename(id,name){if(!String(name||'').trim())throw new Error('ARRANGEMENT_NAME_REQUIRED');return this.save({...await this.read(id),arrangementName:String(name).trim()});}
 async remove(id){const {file,token}=await this.file(id);await jsonWrite(token,'/files/'+file.id,'PATCH',{trashed:true});}
 async profile(name){
  const displayName=String(name||'').trim();
  if(!displayName||displayName.length>80)throw new Error('INVALID_DISPLAY_NAME');
  const token=await this.token();
  const folder=await(await request(token,'/files/'+this.session.folderId+'?fields='+encodeURIComponent(FIELDS))).json();
  if(folder.trashed||folder.appProperties?.ogtLibrary!==this.session.sub)throw new Error('PERSONAL_FOLDER_FORBIDDEN');
  await jsonWrite(token,'/files/'+folder.id,'PATCH',{description:JSON.stringify({displayName})});
  return displayName;
 }
}
