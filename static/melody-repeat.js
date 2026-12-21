// Detection uses melody pitch/order/rhythm only. Bass and harmony do not score.
function repeatSourceNotes(document,start,end){
 const visible=new Map(document.quantized_notes.map(n=>[n.id,n]));
 return document.notes.map(raw=>{
  const current=visible.get(raw.id),base=document.score_baseline?.[raw.id];
  if(!base)return null;
  return {...raw,...current,baseStart:base.start_beat,baseEnd:base.end_beat,removed:!current&&document.score_edits?.[raw.id]?.deleted};
 }).filter(n=>n&&(n.baseStart>=start&&n.baseStart<end||n.score_start>=start&&n.score_start<end));
}
function matchMelody(source,target,start,targetStart){
 const melody=source.filter(n=>!n.removed&&n.role==='melody').sort((a,b)=>a.baseStart-b.baseStart||a.pitch-b.pitch);
 if(!melody.length)return null;
 const explicit=target.filter(n=>n.role==='melody');
 // Missing target role labels fall back to the highest attack, not harmonic support.
 const upper=explicit.length?explicit:target.filter(n=>highestVoiceIds(target).has(n.id));
 const expected=targetStart+melody[0].baseStart-start;
 const seeds=upper.filter(n=>Math.abs(n.score_start-expected)<=.5+1e-8&&Math.abs(n.pitch-melody[0].pitch)<=24);
 let best=null;
 for(const seed of seeds){
  const transpose=seed.pitch-melody[0].pitch,phase=seed.score_start-expected,used=new Set(),pairs=[];
  for(const n of melody){const desired=targetStart+n.baseStart-start+phase;
   const choices=upper.filter(t=>!used.has(t.id)&&t.pitch===n.pitch+transpose&&Math.abs(t.score_start-desired)<=.25+1e-8).sort((a,b)=>Math.abs(a.score_start-desired)-Math.abs(b.score_start-desired));
   const t=choices[0];if(t){used.add(t.id);pairs.push({sourceId:n.id,targetId:t.id,error:Math.abs(t.score_start-desired)});}
  }
  const coverage=pairs.length/melody.length,precision=pairs.length/Math.max(1,upper.length),error=pairs.reduce((v,p)=>v+p.error,0)/Math.max(1,pairs.length);
  if(coverage<.9||precision<.8||error>.125)continue;
  const score=.65*coverage+.25*precision+.1*(1-error/.25);
  if(!best||score>best.score)best={transpose,phase,score,pairs};
 }
 return best;
}
function detectRepeatedRoles(document,range){
 const bars=document.measures??[],sourceBars=bars.filter(b=>b.start_beat<range.end-1e-8&&b.end_beat>range.start+1e-8);
 if(!sourceBars.length)return {error:'請選取有旋律的區域。'};
 const start=sourceBars[0].start_beat,end=sourceBars.at(-1).end_beat,source=repeatSourceNotes(document,start,end);
 if(!source.some(n=>!n.removed&&n.role==='melody'))return {error:'選取區域沒有主旋律，請先指定旋律聲部。'};
 const matches=[];let lastEnd=-Infinity;
 const active=document.quantized_notes.filter(n=>n.enabled!==false&&!n.deleted);
 for(let i=0;i+sourceBars.length<=bars.length;i++){
  const first=bars[i],last=bars[i+sourceBars.length-1];
  if(first.start_beat<end&&last.end_beat>start||first.start_beat<lastEnd)continue;
  if(Math.abs(last.end_beat-first.start_beat-(end-start))>1e-6)continue;
  const target=active.filter(n=>n.score_start>=first.start_beat&&n.score_start<last.end_beat);
  const match=matchMelody(source,target,start,first.start_beat);
  if(match){matches.push({...match,start:first.start_beat,end:last.end_beat});lastEnd=last.end_beat;}
 }
 return {source:{start,end},matches};
}
function applyRepeatedRoles(document,plan,targets){
 const source=repeatSourceNotes(document,plan.source.start,plan.source.end),byId=new Map(document.quantized_notes.map(n=>[n.id,n]));
 const proposals=new Map(),protectedIds=new Set();let skipped=0;
 for(const region of targets){
  const target=document.quantized_notes.filter(n=>n.score_start>=region.start&&n.score_start<region.end);
  const inferred=matchMelody(source,target,plan.source.start,region.start);
  // Manually added targets use the same coordinates; no pitch substitution.
  const transpose=region.transpose??inferred?.transpose??0,phase=region.phase??inferred?.phase??0,used=new Set();
  for(const n of source){
   const edited=document.score_edits?.[n.id],role=document.role_edits?.[n.id];
   if(!edited&&role===undefined)continue;
   const desired=region.start+n.baseStart-plan.source.start+phase;
   const candidates=target.filter(t=>!used.has(t.id)&&t.pitch===n.pitch+transpose&&Math.abs(t.score_start-desired)<=.25+1e-8).sort((a,b)=>Math.abs(a.score_start-desired)-Math.abs(b.score_start-desired));
   const t=candidates[0];if(!t){skipped++;continue;}used.add(t.id);
   if(document.score_edits?.[t.id]||Object.hasOwn(document.role_edits??{},t.id)){protectedIds.add(t.id);continue;}
   const start=edited?region.start+edited.start_beat-plan.source.start+phase:t.score_start;
   const end=edited?start+edited.end_beat-edited.start_beat:t.original_score_end??t.score_end;
   if(start<0||end>3010||end<=start){skipped++;continue;}
   proposals.set(t.id,{id:t.id,start,end,deleted:!!edited?.deleted,role});
  }
 }
 document.role_edits??={};document.score_edits??={};
 for(const change of proposals.values()){
  const n=byId.get(change.id);n.score_start=change.start;n.original_score_end=change.end;n.score_end=document.duration_mode==='fixed32'?change.start+.125:change.end;n.review=false;
  document.score_edits[n.id]={start_beat:change.start,end_beat:change.end,confirmed:true,deleted:change.deleted};
  if(change.role!==undefined)document.role_edits[n.id]=change.role;
 }
 document.quantized_notes=document.quantized_notes.filter(n=>!proposals.get(n.id)?.deleted);
 resolveRoles(document.quantized_notes,document.role_edits);
 return {count:proposals.size,protectedCount:protectedIds.size,skipped};
}
if(typeof module!=='undefined'){
 const edit=require('./melody-edit.js');
 var highestVoiceIds=edit.highestVoiceIds,resolveRoles=edit.resolveRoles;
 module.exports={detectRepeatedRoles,applyRepeatedRoles,matchMelody,repeatSourceNotes};
}
