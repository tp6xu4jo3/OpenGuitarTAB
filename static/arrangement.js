let arrangementRange=null,arrangementDrag=null;
let repeatDetectionOn=false,repeatPlan=null,repeatTargets=[],measureAnchor=null;
const sectionNames={intro:"前奏",verse:"主歌",prechorus:"前副歌",interlude:"間奏",chorus:"副歌",bridge:"橋",outro:"尾奏"};
const snapBeat=x=>Math.round(x*8)/8;
function paintSectionBackground(ctx,canvas){if(repeatDetectionOn){const scale=period()*rollScale;for(const r of repeatTargets){ctx.fillStyle='#1ed76020';ctx.fillRect(42+r.start*scale,100,(r.end-r.start)*scale,canvas.height-100);}}if(arrangementRange){const scale=period()*rollScale;ctx.fillStyle='#1ed76012';ctx.fillRect(42+arrangementRange.start*scale,100,(arrangementRange.end-arrangementRange.start)*scale,canvas.height-100);}}
function selectedRange(){const notes=selectedNotes();return notes.length?{start:Math.min(...notes.map(n=>n.score_start)),end:Math.max(...notes.map(n=>n.original_score_end??n.score_end))}:null;}
function clearArrangementSelection(){arrangementRange=null;}
function jsonMeasurePreview(){
 const source=documentData.measures??[],result=[];let number=1;
 for(let i=0;i<source.length;){const m=source[i],[num,den]=m.meter.split('/').map(Number),length=num*4/den;let end=m.end_beat,count=1;
  if(documentData.guitar_half_time!==false&&!m.pickup&&Math.abs(end-m.start_beat-length)<1e-6){const next=source[i+1];if(next&&!next.pickup&&next.meter===m.meter&&Math.abs(next.end_beat-next.start_beat-length)<1e-6){end=next.end_beat;count=2;}}
  const sounding=documentData.quantized_notes.some(n=>n.enabled!==false&&!n.deleted&&n.role!=='accompaniment'&&n.score_start>=m.start_beat&&n.score_start<end);
  if(!m.pickup||sounding)result.push({...m,end_beat:end,number:number++});i+=count;
 }return result;
}
function chooseArrangement(start,end,section=null,additive=false){if(repeatDetectionOn&&additive){toggleRepeatTarget(start,end);return;}showSidebarPanel('editPanel');arrangementRange={start,end};if(!additive)selectedIds.clear();for(const n of visibleNotes())if(n.score_start>=start&&n.score_start<end)selectedIds.add(n.id);selected=[...selectedIds][0]??null;$('sectionStart').value=start;$('sectionEnd').value=end;$('segmentTools').open=true;renderNotes();drawRoll();$('rollViewport').scrollLeft=Math.max(0,start*period()*rollScale-100);}
function editableMeters(){return (documentData.meter_edits??documentData.settings.meter_map??[{start_beat:0,meter:documentData.settings.meter}]).map(m=>({...m}));}
function previewMeasures(timeline=editableMeters()){if(!timeline.length||timeline[0].start_beat>0)timeline.unshift({start_beat:0,meter:documentData.settings.meter});let list=[],number=timeline[0]?.pickup?0:1;const end=Math.max(4,...documentData.quantized_notes.map(n=>n.original_score_end??n.score_end));for(let i=0;i<timeline.length;i++){const change=timeline[i],next=timeline[i+1]?.start_beat??end,[num,den]=change.meter.split('/').map(Number),length=num*4/den;for(let start=change.start_beat;start<next-1e-8&&number<2000;){const finish=i+1<timeline.length?Math.min(start+length,next):start+length;list.push({number:number++,start_beat:start,end_beat:finish,meter:change.meter,pickup:!!change.pickup,grouping:change.grouping});start=finish;}}documentData.measures=list;documentData.settings.meter_map=timeline;}
function refreshArrangementControls(){
 const busy=saving||working||guitarExporting||projectSaving||projectOpening;
 for(const id of ['roleMelody','roleBass','roleAccompaniment'])$(id).disabled=busy||!documentData||!selectedIds.size;
 $('roleMelody').title='手動指定旋律會保留；同一32分起音格只保留一個旋律';
 const selectedGroups=(documentData?.arpeggios??[]).filter(g=>g.note_ids.some(id=>selectedIds.has(id)));
 $('markArpeggio').disabled=busy||!documentData||selectedIds.size<2&&!selectedGroups.length;
 $('markArpeggio').setAttribute('aria-pressed',String(selectedGroups.length>0));
 $('detectRepeat').disabled=busy||!documentData||!repeatDetectionOn&&!selectedIds.size;
 $('detectRepeat').setAttribute('aria-pressed',String(repeatDetectionOn));
 $('applyRepeat').disabled=busy||!repeatDetectionOn||!repeatTargets.length;
 for(const id of ['applyMeter','markSection','deleteSection','moveToFront'])$(id).disabled=busy||!documentData;
}
$('markArpeggio').onclick=()=>{
 if(!documentData||saving||guitarExporting)return;
 documentData.arpeggios??=[];
 const touched=documentData.arpeggios.filter(g=>g.note_ids.some(id=>selectedIds.has(id)));
 if(touched.length){documentData.arpeggios=documentData.arpeggios.filter(g=>!touched.includes(g));changed();updateScore();status('已取消琶音標記；對齊位置保留，可 Ctrl+Z 返回。');return;}
 const notes=selectedNotes();if(notes.length<2)return;
 const start=Math.min(...notes.map(n=>n.score_start));
 const lead=[...notes].sort((a,b)=>(b.role==='melody')-(a.role==='melody')||b.pitch-a.pitch)[0];
 documentData.role_edits??={};documentData.role_edits[lead.id]='melody';
 for(const note of notes){const length=(note.original_score_end??note.score_end)-note.score_start;
  note.score_start=start;note.original_score_end=start+length;note.score_end=fixed32()?start+.125:note.original_score_end;remember(note,true,false,false);}
 documentData.arpeggios.push({id:crypto.randomUUID(),note_ids:notes.map(n=>n.id),melody_id:lead.id,direction:'up'});
 stopRepeatDetection();changed();updateScore();status('已標記琶音並對齊最早起音；匯出保留主旋律並選擇最多五條不同弦。可 Ctrl+Z 返回。');
};
function renderArrangement(){
 if(!documentData)return;const range=arrangementRange??selectedRange();
 $('arrangeInfo').textContent=range?`已選 ${selectedIds.size} 音 · ${range.start.toFixed(3)}–${range.end.toFixed(3)} 拍`:'未選取片段';
 if(range){$('sectionStart').value=snapBeat(range.start);$('sectionEnd').value=snapBeat(range.end);}
 refreshArrangementControls();drawArrangement();
}
function drawArrangement(){
 if(!documentData||!$('arrangeLayer'))return;const container=$('arrangeBlocks');container.replaceChildren();const width=$('roll').width,scale=period()*rollScale;$('arrangeLayer').style.width=`${width}px`;
 const add=(start,end,label,lane,kind,data,color)=>{const button=document.createElement('button');button.className=`arrange-block ${kind}`;button.style.cssText=`left:${42+start*scale}px;top:${lane*25+2}px;width:${Math.max(3,(end-start)*scale)}px;background:${color}`;button.textContent=label;button.title=label+(kind==='meter'?' · 點選小節，Shift 點選另一小節選取範圍':kind==='section'?' · 點選編輯段落':'');button.dataset.kind=kind;button.dataset.start=start;button.dataset.end=end;button.onclick=e=>{if(kind==='meter'){if(e.shiftKey&&measureAnchor){chooseArrangement(Math.min(start,measureAnchor.start),Math.max(end,measureAnchor.end),null,e.shiftKey);}else{measureAnchor={start,end};chooseArrangement(start,end,null,e.shiftKey);}$('meterChoice').value=data.meter;}else{chooseArrangement(start,end,null,e.shiftKey);if(kind==='section')$('sectionKind').value=data.kind;}};container.append(button);};
 const sections=[...(documentData.manual_sections??[])].sort((a,b)=>a.start_beat-b.start_beat),counts={},seen={};for(const s of sections)counts[s.kind]=(counts[s.kind]??0)+1;
 for(const s of sections){seen[s.kind]=(seen[s.kind]??0)+1;add(s.start_beat,s.end_beat,sectionNames[s.kind]+(counts[s.kind]>1?seen[s.kind]:''),0,'section',s,'#30233f');const b=container.lastElementChild;if(repeatDetectionOn&&repeatTargets.some(r=>r.start<s.end_beat&&r.end>s.start_beat)){b.classList.add('applied-repeat');b.title+=' · 已標記套用';}}
 if(repeatDetectionOn)for(const [i,r] of repeatTargets.entries()){add(r.start,r.end,`標記 ${i+1}`,0,'repeat',r,'#235b36');const block=container.lastElementChild;block.classList.add('applied-repeat');block.title='Shift 點選取消此段標記';block.onclick=e=>{if(e.shiftKey)toggleRepeatTarget(r.start,r.end);else{measureAnchor={start:r.start,end:r.end};}};}
 for(const m of documentData.measures??[])add(m.start_beat,m.end_beat,`${m.pickup?'弱起':m.number} · ${m.meter}`,1,'meter',m,'#252e26');
 for(const m of jsonMeasurePreview())add(m.start_beat,m.end_beat,`JSON ${m.number}${documentData.guitar_half_time!==false?' · ÷2':''}`,2,'json',m,'#173b50');
 const range=arrangementRange,box=$('arrangeSelection');box.hidden=!range;if(range)box.style.cssText=`left:${42+range.start*scale}px;width:${Math.max(2,(range.end-range.start)*scale)}px`;
}
for(const [id,role] of [['roleMelody','melody'],['roleBass','bass'],['roleAccompaniment','accompaniment']])$(id).onclick=()=>{
 if(saving||!documentData)return;documentData.role_edits??={};applyRoleEdit(documentData.quantized_notes,selectedIds,role,documentData.role_edits);changed();updateScore();
};
$('applyMeter').onclick=()=>{
 if(saving||!documentData)return;
 const range=arrangementRange??selectedRange();if(!range){status('請先點選要更換拍號的小節。');return;}
 const result=resizeScoreMeters(documentData,range.start,range.end,$('meterChoice').value);
 if(result.error){status(result.error);return;}
 arrangementRange={start:range.start,end:result.end};stopRepeatDetection();measureAnchor=null;
 changed();updateScore();status(`已換拍；後續整體${result.delta>=0?'向後':'向前'}移 ${Math.abs(result.delta)} 拍，音長保留。`);
};
$('moveToFront').onclick=()=>{
 if(saving||!documentData)return;const result=shiftScoreToFront(documentData);
 if(result.error){status(result.error);return;}if(!result.delta){status('第一音已在最開頭。');return;}
 arrangementRange=null;timelineSelectionStart=null;measureAnchor=null;stopRepeatDetection();previewMeasures();
 changed();updateScore();$('rollViewport').scrollLeft=0;status(`全部聲部向前移 ${-result.delta} 拍，第一音已在第 0 拍。`);
};
const arrangementLayer=$('arrangeLayer');
arrangementLayer.addEventListener('pointerdown',e=>{
 if(!documentData||e.button!==0||saving)return;e.preventDefault();e.stopPropagation();
 const rect=arrangementLayer.getBoundingClientRect();arrangementDrag={id:e.pointerId,x:e.clientX,start:(e.clientX-rect.left-42)/(period()*rollScale),button:e.target.closest('.arrange-block'),moved:false,additive:e.shiftKey};arrangementLayer.setPointerCapture(e.pointerId);
});
arrangementLayer.addEventListener('pointermove',e=>{
 const drag=arrangementDrag;if(!drag||drag.id!==e.pointerId)return;if(Math.abs(e.clientX-drag.x)>4)drag.moved=true;if(!drag.moved)return;
 const view=$('rollViewport'),bounds=view.getBoundingClientRect();if(e.clientX>bounds.right-20)view.scrollLeft+=12;else if(e.clientX<bounds.left+20)view.scrollLeft-=12;
 const rect=arrangementLayer.getBoundingClientRect(),point=snapBeat((e.clientX-rect.left-42)/(period()*rollScale));arrangementRange={start:Math.max(0,Math.min(point,snapBeat(drag.start))),end:Math.min(3010,Math.max(0,point,snapBeat(drag.start)))};drawArrangement();
});
arrangementLayer.addEventListener('pointerup',e=>{
 const drag=arrangementDrag;if(!drag||drag.id!==e.pointerId)return;arrangementDrag=null;arrangementLayer.releasePointerCapture(e.pointerId);
 if(drag.moved&&arrangementRange.end>arrangementRange.start){e.preventDefault();chooseArrangement(arrangementRange.start,arrangementRange.end,null,drag.additive);}else if(!drag.moved)drag.button?.dispatchEvent(new MouseEvent('click',{shiftKey:drag.additive}));
});
function cancelArrangementDrag(){arrangementDrag=null;arrangementRange=null;drawRoll();}
arrangementLayer.addEventListener('pointercancel',cancelArrangementDrag);
if(documentData){renderArrangement();drawRoll();}

function stopRepeatDetection(){repeatDetectionOn=false;repeatPlan=null;repeatTargets=[];}
function resetArrangementState(){measureAnchor=null;arrangementRange=null;stopRepeatDetection();resetEditHistory();}
function toggleRepeatTarget(start,end){
 if(!repeatDetectionOn||saving||end<=start)return;
 if(start<repeatPlan.source.end&&end>repeatPlan.source.start){status('參照片段不能同時作為套用目標。');return;}
 const existing=repeatTargets.filter(r=>r.start<end-1e-8&&r.end>start+1e-8);
 if(existing.length)repeatTargets=repeatTargets.filter(r=>!existing.includes(r));
 else repeatTargets.push({start,end,manual:true});
 repeatTargets.sort((a,b)=>a.start-b.start);drawRoll();refreshArrangementControls();
 status(`已標記 ${repeatTargets.length} 個目標段落；Shift 選取可加入／取消，按套用才修改音符。`);
}
$('detectRepeat').onclick=()=>{
 if(saving||!documentData)return;
 if(repeatDetectionOn){stopRepeatDetection();drawRoll();refreshArrangementControls();status('偵測已關閉，沒有修改音符。');return;}
 const chosen=selectedNotes();if(!chosen.length)return;
 const range=arrangementRange??{start:Math.min(...chosen.map(n=>n.score_start)),end:Math.max(...chosen.map(n=>n.score_start+.125))};
 ensureScoreBaseline(documentData);const plan=detectRepeatedRoles(documentData,range);
 if(plan.error){status(plan.error);return;}
 repeatDetectionOn=true;repeatPlan=plan;repeatTargets=[...plan.matches];measureAnchor=null;
 drawRoll();refreshArrangementControls();status(`已偵測 ${repeatTargets.length} 個主旋律相似段落；Shift 選取可加入或取消標記，再按套用。`);
};
$('applyRepeat').onclick=()=>{
 if(saving||!documentData||!repeatDetectionOn||!repeatTargets.length)return;
 const result=applyRepeatedRoles(documentData,repeatPlan,repeatTargets);
 if(result.count){for(const id of selectedIds)if(!documentData.quantized_notes.some(n=>n.id===id))selectedIds.delete(id);changed();updateScore();}
 status(`已套用 ${result.count} 個音符修改${result.protectedCount?`；保留 ${result.protectedCount} 個目標原有手動修改`:''}${result.skipped?`；${result.skipped} 個音符無安全對應而略過`:''}。可 Ctrl+Z 返回；按套用修改儲存。`);
};
window.addEventListener('keydown',e=>{if(e.key==='Escape'&&arrangementDrag)cancelArrangementDrag();});

function editManualSection(remove=false){
 if(saving||!documentData)return;
 const start=Number($('sectionStart').value),end=Number($('sectionEnd').value),bars=documentData.measures??[];
 if(!Number.isFinite(start)||!Number.isFinite(end)||end<=start||!bars.some(m=>Math.abs(m.start_beat-start)<1e-6)||!bars.some(m=>Math.abs(m.end_beat-end)<1e-6)){status('請點小節，再按 Shift 點另一個小節，選取完整段落。');return;}
 const rows=[];for(const s of documentData.manual_sections??[]){if(s.end_beat<=start||s.start_beat>=end)rows.push(s);else{if(s.start_beat<start)rows.push({...s,end_beat:start});if(s.end_beat>end)rows.push({...s,start_beat:end});}}
 if(!remove)rows.push({kind:$('sectionKind').value,start_beat:start,end_beat:end});
 documentData.manual_sections=rows.sort((a,b)=>a.start_beat-b.start_beat);arrangementRange={start,end};changed();drawRoll();
}
$('markSection').onclick=()=>editManualSection();$('deleteSection').onclick=()=>editManualSection(true);
