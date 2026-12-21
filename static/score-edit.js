// Musical edits are independent of the audio clock and of the current note view.
class ScoreHistory {
 constructor(limit=10){this.limit=limit;this.reset(null);}
 reset(value){this.steps=[];this.current=structuredClone(value);this.group=null;this.time=0;}
 sync(value){this.current=structuredClone(value);}
 record(value,group=null){
  if(JSON.stringify(value)===JSON.stringify(this.current))return;
  if(this.current!==null&&!(group&&group===this.group&&Date.now()-this.time<600)){
   this.steps.push(this.current);if(this.steps.length>this.limit)this.steps.shift();
  }
  this.sync(value);this.group=group;this.time=Date.now();
 }
 undo(){if(!this.steps.length)return null;this.current=this.steps.pop();this.group=null;return structuredClone(this.current);}
}
const meterLength=meter=>{const [n,d]=meter.split('/').map(Number);return n*4/d;};
function saveNotePosition(document,n){
 const old=document.score_edits?.[n.id]??{};
 document.score_edits??={};document.score_edits[n.id]={...old,start_beat:n.score_start,end_beat:n.original_score_end??n.score_end,confirmed:!n.review,deleted:false};
}
function mapScoreMetadata(document,map){
 document.manual_sections=(document.manual_sections??[]).map(s=>({...s,start_beat:map(s.start_beat),end_beat:map(s.end_beat)})).filter(s=>s.end_beat>s.start_beat);
 document.chord_overrides=(document.chord_overrides??[]).map(s=>({...s,start_beat:map(s.start_beat),end_beat:map(s.end_beat)})).filter(s=>s.end_beat>s.start_beat);
}
function shiftScoreToFront(document){
 const active=document.quantized_notes.filter(n=>n.enabled!==false&&!n.deleted);
 if(!active.length)return {error:'沒有可移動的音符。'};
 const first=Math.min(...active.map(n=>n.score_start));if(first<=1e-8)return {delta:0};
 const map=x=>Math.max(0,Math.round((x-first)*8)/8);
 for(const n of document.quantized_notes){n.score_start=map(n.score_start);n.original_score_end=map(n.original_score_end??n.score_end);n.score_end=document.duration_mode==='fixed32'?n.score_start+.125:n.original_score_end;saveNotePosition(document,n);}
 // Preserve the meter sounding at the new origin and rebase future changes.
 const timeline=document.meter_edits??document.settings.meter_map??[{start_beat:0,meter:document.settings.meter}];
 const initial=[...timeline].reverse().find(m=>m.start_beat<=first)??timeline[0];
 document.meter_edits=[{start_beat:0,meter:initial.meter},...timeline.filter(m=>m.start_beat>first).map(m=>({start_beat:map(m.start_beat),meter:m.meter}))];
 document.settings.meter=document.meter_edits[0].meter;
 for(const edit of Object.values(document.score_edits??{}))if(edit.deleted){const length=edit.end_beat-edit.start_beat;edit.start_beat=map(edit.start_beat);edit.end_beat=edit.start_beat+length;}
 for(const base of Object.values(document.score_baseline??{})){const length=base.end_beat-base.start_beat;base.start_beat=map(base.start_beat);base.end_beat=base.start_beat+length;}
 mapScoreMetadata(document,map);return {delta:-first};
}
function resizeScoreMeters(document,start,end,meter){
 const bars=document.measures??[],chosen=bars.filter(b=>b.start_beat>=start-1e-8&&b.end_beat<=end+1e-8);
 if(!chosen.length||Math.abs(chosen[0].start_beat-start)>1e-6||Math.abs(chosen.at(-1).end_beat-end)>1e-6)return {error:'請點選小節，或 Shift 點選另一小節，選取完整小節。'};
 const length=meterLength(meter),boundaries=[];let shift=0;
 const updated=bars.map(b=>{const selected=chosen.includes(b),next={...b,start_beat:b.start_beat+shift,end_beat:b.end_beat+shift};
  if(selected){next.meter=meter;next.end_beat=next.start_beat+length;next.partial=false;next.pickup=false;shift+=length-(b.end_beat-b.start_beat);}
  boundaries.push({old:b.start_beat,delta:next.start_beat-b.start_beat});return next;
 });
 const map=x=>{const point=boundaries.findLast(b=>b.old<=x+1e-8);return x>=bars.at(-1).end_beat-1e-8?x+shift:x+(point?.delta??0);};
 const positions=document.quantized_notes.map(n=>{const delta=map(n.score_start)-n.score_start;return {n,start:n.score_start+delta,end:(n.original_score_end??n.score_end)+delta};});
 if(positions.some(p=>p.start<0||p.end>3010))return {error:'換拍後音符超出可編輯範圍，未修改譜面。'};
 for(const p of positions){p.n.score_start=p.start;p.n.original_score_end=p.end;p.n.score_end=document.duration_mode==='fixed32'?p.start+.125:p.end;saveNotePosition(document,p.n);}
 // Deleted notes remain deleted, but their positions follow the resized bars too.
 for(const edit of Object.values(document.score_edits??{}))if(edit.deleted){const delta=map(edit.start_beat)-edit.start_beat;edit.start_beat+=delta;edit.end_beat+=delta;}
 document.measures=updated;document.meter_edits=[];
 for(const b of updated)if(!document.meter_edits.length||document.meter_edits.at(-1).meter!==b.meter)document.meter_edits.push({start_beat:b.start_beat,meter:b.meter});
 document.settings.meter=document.meter_edits[0].meter;document.settings.meter_map=structuredClone(document.meter_edits);
 for(const base of Object.values(document.score_baseline??{})){const delta=map(base.start_beat)-base.start_beat;base.start_beat+=delta;base.end_beat+=delta;}
 mapScoreMetadata(document,map);
 return {delta:shift,end:start+chosen.length*length};
}
if(typeof module!=='undefined')module.exports={ScoreHistory,meterLength,saveNotePosition,shiftScoreToFront,resizeScoreMeters};
