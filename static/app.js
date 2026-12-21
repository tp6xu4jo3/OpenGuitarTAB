const $=id=>document.getElementById(id);
function exportFilename(song,extension){
 const clean=value=>String(value).trim().replace(/[<>:"/\\|?*\x00-\x1f]/g,'_').replace(/^[ .]+|[ .]+$/g,'')||'OpenGuitarTAB';
 const name=song?.name||song?.title||'OpenGuitarTAB';
 const label=extension==='ogtab'?(song?.artist?.trim()||'未填作者'):(song?.arrangementName||name);
 return `${clean(name)}-${clean(label)}.${extension}`;
}
let documentData=null,jobId=null,chosenFile=null,ready=false,working=false,selected=null,peaks=[];
let activeJob=null,cancelRequested=false,pollTimer;
let revision=0,savedRevision=0,saving=false,rollScale=1,rollNotes=[],rollMin=21,rollMax=108;
let guitarExporting=false;
let guitarPreviewKey=null,guitarPreviewDocument=null,guitarPreviewTimer=null,guitarPreviewController=null,guitarPreviewGeneration=0;
let metadataOnly=false;
let closingStudio=false;
let projectPath=null;
let projectDirty=false,projectWasSaved=false,projectSaving=false,projectOpening=false;
let rollZoom=150,pitchZoom=1,fitPitch=false;
const selectedIds=new Set();
const selectedNotes=()=>documentData.quantized_notes.filter(n=>selectedIds.has(n.id));
const editHistory=new ScoreHistory(10);
let timelineSelectionStart=null;
const visibleNotes=()=>documentData.quantized_notes.filter(n=>$('noteView').value!=='melody'||n.role==='melody');
function loadMidi(){midi.load(documentData.quantized_notes.filter(n=>$('playVoice').value!=='melody'||n.role==='melody'),documentData.settings.bpm);}
const fixed32=()=>documentData?.duration_mode==='fixed32';
const dirty=()=>revision!==savedRevision;
const period=()=>60/documentData.settings.bpm;
const clock=t=>`${Math.floor(t/60)}:${String(Math.floor(t%60)).padStart(2,'0')}`;
const midi=new MidiPlayer((position,duration,playing)=>{$('midiSeek').max=duration;$('midiSeek').value=position;$('midiTime').textContent=`${clock(position)} / ${clock(duration)}`;const x=42+position*rollScale;$('midiCursor').style.left=`${x}px`;const view=$('rollViewport');if(playing&&(x>view.scrollLeft+view.clientWidth-30||x<view.scrollLeft))view.scrollLeft=Math.max(0,x-80);},playing=>{setControl($('midiPlay'),playing?'暫停 MIDI':'播放 MIDI',playing?'pause':'play');refreshBothPlayback();});
function status(text){$('status').textContent=text;}
function updateGuitarBpmPreview(){const bpm=Number(documentData?.settings?.bpm);$('guitarBpmPreview').textContent=Number.isFinite(bpm)&&bpm>0?`目前 ${bpm} · 匯出 ${documentData.guitar_half_time!==false?bpm/2:bpm}`:'';}
function updateGuitarRangePreview(){
 const label=$('guitarRangePreview');
 if(!documentData||!jobId||(dirty()&&!metadataOnly)||documentData.export_schema!==2){
  clearTimeout(guitarPreviewTimer);guitarPreviewController?.abort();guitarPreviewGeneration++;guitarPreviewKey=null;guitarPreviewDocument=null;
  label.classList.remove('warning');label.textContent=documentData?'套用修改後預測 Capo 與最高音':'';return;
 }
 const key=JSON.stringify([jobId,documentData.quantized_notes,documentData.role_edits??{}]);
 if(key===guitarPreviewKey&&guitarPreviewDocument===documentData)return;
 clearTimeout(guitarPreviewTimer);guitarPreviewController?.abort();guitarPreviewKey=key;guitarPreviewDocument=documentData;
 const generation=++guitarPreviewGeneration,expectedJob=jobId,expectedDocument=documentData;
 label.classList.remove('warning');label.textContent='預測 Capo 與最高音…';
 guitarPreviewTimer=setTimeout(async()=>{
  const controller=new AbortController();guitarPreviewController=controller;
  try{
   const preview=await api(`/api/jobs/${expectedJob}/guitar-preview`,{signal:controller.signal});
   if(generation!==guitarPreviewGeneration||jobId!==expectedJob||documentData!==expectedDocument)return;
   const pitch=preview.highest_pitch,note=Number.isInteger(pitch)?`${['C','C♯','D','D♯','E','F','F♯','G','G♯','A','A♯','B'][pitch%12]}${Math.floor(pitch/12)-1}`:'—';
   label.textContent=`原音域參考：Capo ${preview.capo} · 最高音 ${note} · 最低所需最高 ${preview.max_physical_fret} 品${preview.needs_lowering?'（需要調整音域）':''}；匯出時四種譜共同決定 Capo`;
   label.classList.toggle('warning',preview.needs_lowering);
  }catch(error){
   if(error.name!=='AbortError'&&generation===guitarPreviewGeneration)label.textContent=`預測失敗：${error.message}`;
  }
 },250);
}
function refreshButton(){
 refreshUploadPlacement();
 updateGuitarBpmPreview();
 const button=$('transcribe');button.disabled=!ready||!chosenFile||working||saving||projectSaving||projectOpening;
 setControl(button,working?'轉譜中':chosenFile&&dirty()?'套用並轉譜':'轉譜',working?'loader':'play');
 button.title=!ready?'模型或音訊工具尚未就緒':!chosenFile?'請先選擇或拖入音訊':working?'正在轉譜':saving?'正在套用':dirty()?'先套用目前修改，再轉譜新檔案':'轉譜已選擇的音訊';
 if(ready)$('health').textContent=working?'轉譜中':saving?'套用中':chosenFile&&dirty()?'未套用':'就緒';$('health').parentElement.classList.toggle('busy',working||saving);document.querySelectorAll('[data-target]').forEach(nav=>nav.disabled=nav.dataset.target!=='uploadPanel'&&(working||projectOpening||!documentData));updateProjectControls();
}
function downloads(){refreshGuitarModes();updateGuitarRangePreview();document.querySelectorAll('[data-file]').forEach(a=>{a.classList.toggle('disabled',dirty()||saving||documentData?.export_schema!==2);const file=$('midiExportLength').value==='fixed32'?({'score.mid':'score-32.mid','score-melody.mid':'score-melody-32.mid'}[a.dataset.file]||a.dataset.file):a.dataset.file;a.href=`/api/jobs/${jobId}/files/${file}?v=${savedRevision}`;a.download=exportFilename(documentData,file.split('.').pop());});document.querySelectorAll('[data-guitar]').forEach(a=>{const disabled=(dirty()&&!metadataOnly)||saving||guitarExporting||documentData?.export_schema!==2;a.classList.toggle('disabled',disabled);a.setAttribute('aria-disabled',String(disabled));const toLibrary=a.dataset.guitarAction==='library';setControl(a,guitarExporting?'編配中':toLibrary?'存入樂譜庫':'JSON',guitarExporting?'loader':toLibrary?'save':'download');});for(const id of ['songName','arrangementName','songArtist','songAlbum','guitarHalfTime','guitarFirstAttackOnly','guitarLowerRegister','guitarBassMode','guitarScoreType'])$(id).disabled=saving||guitarExporting||!documentData;$('saveChanges').disabled=saving||!documentData;setControl($('saveChanges'),saving?'套用中':'套用修改',saving?'loader':'check');$('durationMode').disabled=saving;if(typeof refreshArrangementControls==='function')refreshArrangementControls();refreshButton();}
for(const [id,key] of [['songName','name'],['arrangementName','arrangementName'],['songArtist','artist'],['songAlbum','album']])$(id).oninput=e=>{if(!documentData)return;if(!dirty())metadataOnly=true;documentData[key]=e.target.value;if(key==='name'){documentData.title=e.target.value;$('songTitle').textContent=e.target.value;}recordEdit();revision++;markProjectChanged();$('saveState').textContent='未套用';downloads();};
for(const [id,key] of [['guitarHalfTime','guitar_half_time'],['guitarFirstAttackOnly','guitar_first_attack_only'],['guitarLowerRegister','guitar_lower_register']])$(id).onchange=e=>{if(!documentData)return;if(!dirty())metadataOnly=true;documentData[key]=e.target.checked;recordEdit();revision++;markProjectChanged();$('saveState').textContent='未套用';downloads();drawRoll();};
$('guitarBassMode').onchange=e=>{if(!documentData)return;if(!dirty())metadataOnly=true;if(documentData.guitar_score_type==='chord')documentData.guitar_chord_mode=e.target.value;else documentData.guitar_bass_mode=e.target.value;fillArrangementName();recordEdit();revision++;markProjectChanged();$('saveState').textContent='未套用';downloads();};
document.querySelectorAll('[data-file]').forEach(a=>a.onclick=e=>{if(dirty()||saving||documentData?.export_schema!==2)e.preventDefault();});
document.querySelectorAll('[data-guitar]').forEach(a=>a.onclick=async e=>{
 e.preventDefault();if((dirty()&&!metadataOnly)||saving||guitarExporting||documentData?.export_schema!==2)return;
 if(dirty()){await save();if(dirty()||saving)return;}
 const toLibrary=a.dataset.guitarAction==='library';
 // 樂譜庫分頁要在點擊當下開啟，否則瀏覽器會擋下非使用者觸發的彈出視窗。
 const libraryWindow=toLibrary&&!window.pywebview?window.open('about:blank',LIBRARY_WINDOW):null;
 const expectedJob=jobId,expectedDocument=documentData,snapshot=revision,mode=a.dataset.guitar;guitarExporting=true;downloads();status(toLibrary?'正在存入樂譜庫…':'正在準備 JSON…');
 try{const {song,report}=await api(`/api/jobs/${expectedJob}/guitar/${mode}`);
  if(jobId!==expectedJob||documentData!==expectedDocument||revision!==snapshot||dirty()||saving){libraryWindow?.close();status('編配期間譜面已變更，請套用後重新轉出。');return;}
  if(toLibrary){const saved=await saveToLibrary(song,libraryWindow);status(`已存入樂譜庫：${saved._driveFileName} · BPM ${song.tempo} · Capo ${report.capo}`);return;}
  const chordLabel=report.variant==='chords'?'和弦':'彈唱';
  const url=URL.createObjectURL(new Blob([JSON.stringify(song,null,2)],{type:'application/json'}));const link=document.createElement('a');link.href=url;link.download=exportFilename(song,'json');link.click();setTimeout(()=>URL.revokeObjectURL(url),10000);
  if(report.score_type==='chord'){status(`已轉出${chordLabel} JSON · ${report.chord_count} 段和弦 · ${report.uncertain_count} 段待確認 · Capo ${report.capo} · 含和弦標記${report.variant==='chords'?'與上下刷':''}${report.instrumental_sections?.length?' · 前奏／間奏／尾奏使用簡單指彈':''}${report.transpose_semitones?` · 整曲降 ${-report.transpose_semitones} 半音`:''}${report.register_phrases?.length?` · ${report.register_phrases.length} 個片段降八度`:''}`);return;}
  const shifted=report.octave_changes.filter(n=>n.role==='melody').length;
  status(`已轉出吉他 JSON · BPM ${song.tempo}${documentData.guitar_half_time!==false?'（半速記譜）':''}${documentData.guitar_first_attack_only!==false?' · 不顯示弧線':' · 顯示合理旋律弧線'} · ${report.bass_mode==='simple'?'簡單':'完整'} · 低音保留 ${report.bass_retained}/${report.bass_source} 音${report.fingering_metrics?` · 換把 ${report.fingering_metrics.hand_shifts} 次／手型重組 ${report.fingering_metrics.shape_resets} 次`:``} · capo ${report.capo}${report.lower_register?` · 實際最高 ${report.max_physical_fret} 品`:``}${report.transpose_semitones?` · 整曲降 ${-report.transpose_semitones} 半音`:``}${report.register_phrases?.length?` · ${report.register_phrases.length} 個片段降八度`:``}${report.melody_register_averages?.some(a=>a.kept_for_bass)?` · 無法安排低音，${report.melody_register_averages.filter(a=>a.kept_for_bass).length} 段維持原八度`:``}${report.bass_local_repairs?.length?` · ${report.bass_local_repairs.length} 個低音局部修復`:``} · 旋律保留 ${report.melody_retained}/${report.melody_source} 音${report.manual_melody_count?`（手動指定 ${report.manual_melody_count} 音）`:''}${shifted?`，${shifted} 音調整八度`:''}${report.shortened_melody_ids.length?` · ${report.shortened_melody_ids.length} 音的重疊延音已縮短`:''} · 小節依時間圖${report.removed_empty_pickup_count?` · 已移除 ${report.removed_empty_pickup_count} 節空白弱起`:''}${report.leading_rest_beats?` · 第一節前置休止 ${report.leading_rest_beats} 拍`:''}${report.partial_measure_count?' · 保留換拍短小節':''}`);
 }catch(error){libraryWindow?.close();status(`吉他 JSON ${toLibrary?'存入樂譜庫':'轉出'}失敗：${error.message}`);}finally{guitarExporting=false;downloads();}
});
// 存入樂譜庫（Library/歌手/曲名/譜名.json；同名譜覆蓋），並在樂譜庫分頁開啟預覽。
const LIBRARY_WINDOW='openguitartab-library';
async function saveToLibrary(song,target){
 const {song:saved}=await api('/api/library',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({song,overwrite:true})});
 const url=`/?t=${Date.now()}#/preview/${encodeURIComponent(saved.arrangementId)}`;
 // 視窗版：在另一個程式視窗開啟樂譜庫，保留目前的編譜內容
 if(window.pywebview?.api?.open_window)window.pywebview.api.open_window(url,'樂譜庫');
 else if(target&&!target.closed)target.location.href=url;else window.open(url,LIBRARY_WINDOW);
 return saved;
}
async function api(url,options){let r;try{r=await fetch(url,options);}catch(error){if(error instanceof TypeError)throw Error('本機服務連線中斷。請重新啟動 OpenGuitarTAB，再開啟已另存的 .ogtab 專案。');throw error;}if(!r.ok){const d=await r.json().catch(()=>({}));throw Error(typeof d.detail==='string'?d.detail:'資料格式有誤，請檢查音符起止位置。');}return r.json();}
function refreshUploadPlacement(){
 const imported=Boolean(documentData),target=$(imported?'sidebarUpload':'emptyUpload');
 if($('uploadPanel').parentElement!==target)target.append($('uploadPanel'));
 if($('projectActions').parentElement!==target)target.append($('projectActions'));
 $('saveProject').hidden=!imported;
 $('emptyUpload').hidden=imported;$('sidebarUpload').hidden=!imported;
 const feedback=$(imported?'sidebarFeedback':'uploadPanel');
 for(const id of ['status','transcriptionProgress'])if($(id).parentElement!==feedback)feedback.append($(id));
}
function choose(file){if(!file)return;chosenFile=file;$('fileLabel').textContent=file.name;refreshButton();if(documentData&&sidebarMedia.matches)toggleSidebar(true);}
$('audioFile').onchange=e=>choose(e.target.files[0]);$('drop').ondragover=e=>{e.preventDefault();$('drop').classList.add('drag');};$('drop').ondragleave=()=>$('drop').classList.remove('drag');$('drop').ondrop=e=>{e.preventDefault();$('drop').classList.remove('drag');choose(e.dataTransfer.files[0]);};
async function health(){
 try{
  const h=await api('/api/health');
  const stage=AI_STAGES[h.ai_install];
  ready=h.model_ready&&h.ffmpeg_ready;
  $('installAi').hidden=ready&&!stage&&!(h.gpu_upgrade);
  setControl($('installAi'),stage?'下載進度':h.ai_install==='failed'?'重新下載AI模組':ready?'啟用GPU加速':'下載AI模組',stage?'loader':'download');
  $('health').textContent=(stage&&h.ai_progress?`${stage} ${h.ai_progress}`:stage)||(ready?'就緒':h.ai_install==='failed'?'安裝失敗，請重試':!h.ffmpeg_ready&&h.model_ready?'缺少FFmpeg':'未安裝');
  $('health').title=h.ai_install==='failed'?'詳見 AI 環境資料夾中的 install.log':`AI編譜 · ${h.device||'CPU'}`;
  if(stage)setTimeout(health,2500);
  refreshButton();
 }catch(e){status(e.message);}
}
$('installAi').onclick=()=>aiInstaller.open();
const AI_STAGES={environment:'準備中',python:'安裝Python中',torch:'下載PyTorch中',packages:'下載AI套件中',device:'檢查GPU中','model-piano':'下載轉譜模型中','model-beat':'下載節拍模型中',ffmpeg:'下載FFmpeg中'};
// 下載AI模組：先列出每一項要下載什麼、本機已有什麼、能否套用；開始後每一項各有進度條
const aiInstaller=(()=>{
 const mb=n=>n>=1073741824?`${(n/1073741824).toFixed(2)} GB`:`${Math.max(n/1048576,n?0.1:0).toFixed(n>=104857600?0:1)} MB`;
 const esc=t=>String(t).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
 const STATE={pending:'等待中',running:'進行中',done:'完成',skipped:'已略過',failed:'失敗'};
 let dialog,timer,planData;
 function build(){
  dialog=document.createElement('dialog');dialog.id='aiDialog';dialog.className='ai-dialog';dialog.setAttribute('aria-labelledby','aiDialogTitle');
  dialog.innerHTML=`<form method="dialog" class="ai-dialog-body"><header><h2 id="aiDialogTitle">下載AI模組</h2><p id="aiDialogLead">正在檢查本機環境…</p><p class="ai-scope">AI 轉譜只支援「鋼琴音源」：請匯入鋼琴獨奏的錄音，程式會轉成鋼琴譜再編配成吉他 TAB。人聲、吉他、鼓或樂團混音等其他音源無法正確轉譜。</p></header><div id="aiItems" class="ai-items"></div><p id="aiTotal" class="ai-total"></p><p id="aiError" class="ai-error" role="alert" hidden></p><footer><button type="button" id="aiRefresh" class="secondary">重新檢查</button><span></span><button type="button" id="aiClose" class="secondary">關閉</button><button type="button" id="aiStart" disabled>開始下載</button></footer></form>`;
  document.body.append(dialog);
  dialog.querySelector('#aiClose').onclick=()=>dialog.close();
  dialog.querySelector('#aiRefresh').onclick=()=>loadPlan(true);
  dialog.querySelector('#aiStart').onclick=start;
  dialog.addEventListener('close',()=>clearTimeout(timer));
  dialog.addEventListener('change',total);
 }
 async function open(){
  if(!dialog)build();
  dialog.showModal();
  const s=await api('/api/ai/status').catch(()=>null);
  if(s&&!['idle','done','failed'].includes(s.stage)){planData=planData||await api('/api/ai/plan').catch(()=>null);renderProgress(s);poll();}
  else loadPlan(false);
 }
 async function loadPlan(refresh){
  $('aiDialogLead').textContent='正在檢查本機已安裝的 Python、PyTorch、模型與 FFmpeg…';
  $('aiItems').innerHTML='<div class="ai-loading" aria-busy="true"></div>';$('aiTotal').textContent='';$('aiError').hidden=true;
  $('aiStart').hidden=false;$('aiStart').disabled=true;$('aiRefresh').hidden=false;
  try{planData=await api(`/api/ai/plan${refresh?'?refresh=1':''}`);renderPlan();}
  catch(e){$('aiDialogLead').textContent='無法檢查本機環境';$('aiError').textContent=e.message;$('aiError').hidden=false;$('aiItems').innerHTML='';}
 }
 function renderPlan(){
  const p=planData;
  $('aiDialogLead').textContent=p.gpu?(p.cuda_build?`偵測到 ${p.gpu}，可使用 GPU 加速。`:`偵測到 ${p.gpu}，但驅動程式不支援目前的 GPU 版 PyTorch，將使用 CPU。`):'未偵測到 NVIDIA 顯示卡，將使用 CPU 運算。';
  $('aiItems').innerHTML=p.items.map(item=>{
   const installed=item.status==='installed',upgradable=item.status==='upgradable';
   const options=item.options.map((o,i)=>`<label class="ai-option"><input type="radio" name="ai-${item.id}" value="${esc(o.value)}"${i===0?' checked':''}><span>${esc(o.label)}</span><em>${o.size?mb(o.size):o.value.startsWith('reuse:')?'不需下載':''}</em></label>`).join('');
   const notes=[item.note,...(item.notes||[])].filter(Boolean).map(n=>`<p class="ai-note">${esc(n)}</p>`).join('');
   return `<section class="ai-item ${installed?'is-installed':''}" data-id="${item.id}"><div class="ai-item-head"><strong>${esc(item.label)}</strong><span class="ai-badge ${installed||upgradable?'ok':''}">${installed?'本機已有':upgradable?'本機已有 · 可升級':item.options.some(o=>o.value.startsWith('reuse:'))?'可套用本機':'需要下載'}</span></div>${options}${notes}</section>`;
  }).join('');
  total();
  const todo=p.items.some(item=>item.status==='missing'||item.status==='upgradable');
  $('aiStart').disabled=!todo;$('aiStart').textContent=todo?'開始':'已全部安裝';
 }
 function choices(){
  const out={};
  for(const input of dialog.querySelectorAll('.ai-option input:checked'))out[input.name.slice(3)]=input.value;
  return out;
 }
 function total(){
  if(!planData)return;
  const chosen=choices();
  const sum=planData.items.reduce((n,item)=>n+((item.options.find(o=>o.value===chosen[item.id])||{}).size||0),0);
  $('aiTotal').textContent=sum?`預計下載約 ${mb(sum)}（實際大小依套件版本而定），安裝期間請保持程式開啟。`:'不需下載，將直接套用本機已有的項目。';
 }
 async function start(){
  $('aiStart').disabled=true;$('aiError').hidden=true;
  try{const s=await api('/api/ai/install',{method:'POST',headers:{'X-OGT-Install':'1','Content-Type':'application/json'},body:JSON.stringify({choices:choices()})});renderProgress(s);poll();health();}
  catch(e){$('aiError').textContent=e.message;$('aiError').hidden=false;$('aiStart').disabled=false;}
 }
 function label(id){
  const item=planData&&planData.items.find(i=>i.id===id);
  return item?item.label:{device:'檢查 GPU 加速',python:'Python 執行環境',torch:'PyTorch',packages:'轉譜套件','model-piano':'鋼琴轉譜模型','model-beat':'節拍模型',ffmpeg:'FFmpeg'}[id]||id;
 }
 function renderProgress(s){
  const finished=s.stage==='done',failed=s.stage==='failed';
  $('aiDialogLead').textContent=finished?'AI模組已安裝完成，可以開始轉譜。':failed?'安裝中斷。已下載的部分會保留，再按一次會從中斷處繼續。':'正在安裝，可以關閉這個視窗，下載會在背景繼續；請勿關閉程式。';
  $('aiItems').innerHTML=Object.entries(s.items).map(([id,it])=>{
   const pct=it.total?Math.min(100,it.done*100/it.total):null;
   const size=it.total?`${mb(it.done)} / ${mb(it.total)}`:'';
   const bar=it.state==='running'?(pct===null?'<progress></progress>':`<progress max="100" value="${pct.toFixed(1)}"></progress>`):`<progress max="100" value="${['done','skipped'].includes(it.state)?100:0}"></progress>`;
   return `<section class="ai-item ai-progress-item is-${it.state}"><div class="ai-item-head"><strong>${esc(label(id))}</strong><span class="ai-badge ${it.state==='done'||it.state==='skipped'?'ok':it.state==='failed'?'bad':''}">${STATE[it.state]||it.state}${pct!==null&&it.state==='running'?` ${Math.floor(pct)}%`:''}</span></div>${bar}<p class="ai-note">${esc([it.detail,size].filter(Boolean).join(' · '))}</p></section>`;
  }).join('');
  $('aiTotal').textContent='';
  $('aiError').hidden=!failed;$('aiError').textContent=s.error||'';
  $('aiStart').hidden=!failed;$('aiStart').disabled=false;$('aiStart').textContent='繼續下載';
  $('aiRefresh').hidden=!failed;
 }
 async function poll(){
  clearTimeout(timer);
  const s=await api('/api/ai/status').catch(()=>null);
  if(!s||!dialog.open)return;
  renderProgress(s);
  if(!['done','failed','idle'].includes(s.stage))timer=setTimeout(poll,800);else health();
 }
 return {open};
})();

function progress(state){
 const active=['queued','running','uploading','cancelling'].includes(state.status);
 $('transcriptionProgress').hidden=!active;
 const value=state.progress;
 if(Number.isFinite(value))$('jobProgress').value=value;else $('jobProgress').removeAttribute('value');
 $('progressLabel').textContent=`${state.message}${Number.isFinite(value)?` · ${Math.round(value)}%`:''}`;
 $('cancelTranscription').disabled=cancelRequested||state.status==='cancelling';
 setControl($('cancelTranscription'),cancelRequested||state.status==='cancelling'?'取消中':'取消轉譜',cancelRequested||state.status==='cancelling'?'loader':'x');
}
async function requestCancel(){
 if(!activeJob)return;
 try{const state=await api(`/api/jobs/${activeJob}/cancel`,{method:'POST'});progress(state);status(state.message);}
 catch(e){cancelRequested=false;$('cancelTranscription').disabled=false;status(`取消失敗：${e.message}`);}
}
$('cancelTranscription').onclick=async()=>{cancelRequested=true;$('cancelTranscription').disabled=true;setControl($('cancelTranscription'),'取消中','loader');status('正在取消轉譜…');await requestCancel();};
$('transcribe').onclick=async()=>{
 if(!ready||!chosenFile||working||saving||projectSaving||projectOpening)return;
 if(projectDirty&&!window.confirm('目前修改尚未儲存專案，仍要轉譜新音訊？'))return;
 if(dirty()){status('先套用目前修改…');await save();if(dirty()){status('目前修改尚未套用成功，請重試套用後再轉譜。');return;}}
 working=true;activeJob=null;cancelRequested=false;clearTimeout(pollTimer);refreshButton();midi.stop();$('player').pause();$('workspace').hidden=true;$('sidebarScoreControls').hidden=true;$('sidebarEmpty').hidden=false;
 status('讀取音訊…');progress({status:'uploading',message:'讀取音訊…'});
 try{const form=new FormData();form.append('file',chosenFile);const job=await api('/api/transcribe',{method:'POST',body:form});jobId=activeJob=job.id;if(cancelRequested)await requestCancel();await poll(jobId);}
 catch(e){status(e.message);working=false;activeJob=null;$('transcriptionProgress').hidden=true;refreshButton();}
};
async function poll(expected=jobId){
 try{
 const state=await api(`/api/jobs/${expected}`);if(expected!==jobId)return;status(state.message);progress(state);
 if(state.status==='error')throw Error(state.message);
 if(state.status==='cancelled'){working=false;activeJob=null;cancelRequested=false;refreshButton();return;}
 if(state.status==='done'){
 documentData=await api(`/api/jobs/${expected}/result`);if(expected!==jobId)return;documentData.score_edits??={};revision=savedRevision=0;projectPath=null;projectDirty=projectWasSaved=false;if(typeof resetArrangementState==='function')resetArrangementState();selected=null;selectedIds.clear();peaks=[];$('player').src=`/api/jobs/${jobId}/files/audio.wav`;render();working=false;activeJob=null;cancelRequested=false;refreshButton();
 try{peaks=(await api(`/api/jobs/${expected}/waveform`)).peaks;if(expected===jobId)drawWave();}catch{status('波形讀取失敗；仍可播放與校對。');}return;
 }
 working=true;activeJob=expected;refreshButton();pollTimer=setTimeout(()=>poll(expected),500);
 }catch(e){if(expected!==jobId)return;status(e.message);working=false;activeJob=null;$('transcriptionProgress').hidden=true;refreshButton();}
}
function render(resetHistory=true){ensureScoreBaseline(documentData);resolveRoles(documentData.quantized_notes,documentData.role_edits??{});document.body.classList.add('has-song');document.querySelectorAll('[data-target]').forEach(button=>button.disabled=false);timelineSelectionStart=null;metadataOnly=false;$('songName').value=documentData.name??documentData.title??'';$('arrangementName').value=documentData.arrangementName??documentData.name??documentData.title??'';$('songArtist').value=documentData.artist||'';$('songAlbum').value=documentData.album||'';$('guitarHalfTime').checked=documentData.guitar_half_time!==false;$('guitarFirstAttackOnly').checked=documentData.guitar_first_attack_only!==false;$('guitarLowerRegister').checked=documentData.guitar_lower_register!==false;$('guitarBassMode').value=documentData.guitar_bass_mode||'full';$('followMelody').checked=documentData.follow_melody!==false;$('workspace').hidden=false;$('sidebarScoreControls').hidden=false;$('sidebarEmpty').hidden=true;$('songTitle').textContent=documentData.title;$('noteCount').textContent=`${documentData.quantized_notes.length} 個音符`;$('durationMode').value=documentData.duration_mode||'fixed32';renderNotes();drawWave();drawRoll();loadMidi();downloads();if(resetHistory)resetEditHistory();}
function selectNote(id,locate=true,additive=false){
 revealAdjustment();
 const clicked=documentData.quantized_notes.find(n=>n.id===id);if(clicked)timelineSelectionStart=clicked.score_start;
 if(typeof clearArrangementSelection==='function')clearArrangementSelection();
 if(!additive)selectedIds.clear();
 if(additive&&selectedIds.has(id))selectedIds.delete(id);else selectedIds.add(id);
 selected=selectedIds.has(id)?id:[...selectedIds].at(-1)??null;
 renderNotes();drawRoll();const n=documentData.quantized_notes.find(n=>n.id===id);
 if(locate&&n){midi.seek(n.score_start*period());$('player').currentTime=n.onset;$('rollViewport').scrollLeft=Math.max(0,n.score_start*period()*rollScale-100);const rect=rollNotes.find(o=>o.n.id===id);if(rect)$('rollViewport').scrollTop=Math.max(0,rect.y-150);}
}
$('selectAll').onclick=()=>{showSidebarPanel('editPanel');selectedIds.clear();if(typeof clearArrangementSelection==='function')clearArrangementSelection();for(const n of visibleNotes())selectedIds.add(n.id);selected=[...selectedIds][0]??null;renderNotes();drawRoll();};
$('selectFromHere').onclick=()=>{if(!documentData||timelineSelectionStart===null)return;selectedIds.clear();if(typeof clearArrangementSelection==='function')clearArrangementSelection();for(const n of visibleNotes())if(n.score_start>=timelineSelectionStart-1e-8)selectedIds.add(n.id);selected=[...selectedIds][0]??null;renderNotes();drawRoll();};
$('clearSelection').onclick=()=>{timelineSelectionStart=null;if(typeof clearArrangementSelection==='function')clearArrangementSelection();selectedIds.clear();selected=null;renderNotes();drawRoll();};
function boundary(value,step,direction){return direction<0?Math.floor((value-1e-7)/step)*step:Math.ceil((value+1e-7)/step)*step;}
function changed(){recordEdit();metadataOnly=false;revision++;markProjectChanged();$('saveState').textContent='未套用';downloads();}
function remember(n,confirmed,deleted=false,mark=true){documentData.score_edits[n.id]={start_beat:n.score_start,end_beat:n.original_score_end??n.score_end,confirmed,deleted};if(mark)changed();}
function noteNumber(n){return documentData.notes.findIndex(o=>o.id===n.id)+1;}
function updateScore(){resolveRoles(documentData.quantized_notes,documentData.role_edits??{});editHistory.sync(captureEditState());renderNotes();drawRoll();loadMidi();$('noteCount').textContent=`${documentData.quantized_notes.length} 個音符`;}
function renderAdjustment(){
 const body=$('adjustment');body.replaceChildren();const group=selectedNotes().sort((a,b)=>a.score_start-b.score_start),multiple=group.length>1,startsOnly=fixed32()||multiple;
 $('endHeading').hidden=startsOnly;const n=multiple?group[0]:group.find(o=>o.id===selected),tr=document.createElement('tr');
 if(!n){const td=document.createElement('td');td.colSpan=startsOnly?3:4;td.textContent='未選取音符';td.className='hint';tr.append(td);body.append(tr);return;}
 const number=noteNumber(n),label=multiple?`已選 ${group.length} 個音符`:`音符 ${number}`,name=document.createElement('td');name.textContent=label;tr.dataset.id=n.id;name.className='selected-label';tr.append(name);
 for(const [key,text] of [['score_start','開始'],['score_end','結束']]){
 if(key==='score_end'&&startsOnly)continue;
 const td=document.createElement('td'),caption=document.createElement('span'),value=document.createElement('div'),buttons=document.createElement('div');td.className='adjust-boundary';caption.className='boundary-label';caption.textContent=text;value.className='time-value';value.textContent=`${(n[key]*period()).toFixed(3)} 秒`;buttons.className='nudges';
 for(const [step,division] of [[.25,16],[.125,32]])for(const direction of [-1,1]){
 const button=document.createElement('button'),target=boundary(n[key],step,direction),delta=target-n[key];setControl(button,String(division),direction<0?'left':'right');button.title=button.ariaLabel=`${label} ${text}對齊${direction<0?'前':'後'}一個${division}分`;
 button.disabled=target<0||(key==='score_start'&&n.role!=='melody'&&!startsOnly&&target>=n.score_end)||(key==='score_end'&&target<=n.score_start)||((multiple||(n.role==='melody'&&key==='score_start'))&&group.some(o=>o.score_start+delta<0||o.original_score_end+delta>3010));
 button.onclick=()=>{const moves=key==='score_start'?group.map(o=>({id:o.id,delta,before_start:o.score_start,before_end:o.original_score_end})):[];const followers=followMovements(documentData.quantized_notes,moves,documentData.score_edits,documentData.follow_melody!==false,fixed32());for(const o of group){if(multiple||fixed32()||(o.role==='melody'&&key==='score_start')){o.original_score_end+=delta;o.score_start+=delta;o.score_end=fixed32()?o.score_start+.125:o.original_score_end;}else{o[key]=target;o.original_score_end=o.score_end;}o.review=false;remember(o,true,false,false);delete documentData.score_edits[o.id].follow_melody_id;}applyFollowers(followers);changed();updateScore();};buttons.append(button);
 }
 td.append(caption,value,buttons);tr.append(td);
 }
 const actions=document.createElement('td'),done=document.createElement('button'),remove=document.createElement('button');actions.className='editor-actions';done.className='confirm icon-button';setControl(done,'完成校對','check');done.onclick=()=>{for(const o of group){o.review=false;remember(o,true,false,false);}changed();renderNotes();drawRoll();};remove.className='delete-note icon-button';setControl(remove,'刪除音符','trash');remove.onclick=()=>{for(const o of group)remember(o,false,true,false);documentData.quantized_notes=documentData.quantized_notes.filter(o=>!selectedIds.has(o.id));selectedIds.clear();selected=null;changed();updateScore();};actions.append(done,remove);tr.append(actions);body.append(tr);
}
function renderNotes(){
 $('selectFromHere').disabled=timelineSelectionStart===null;$('selectFromHere').title=timelineSelectionStart===null?'先點選時間圖中的音符或空白位置':`從 ${(timelineSelectionStart*period()).toFixed(3)} 秒向後選取（包含起點音符）`;
 for(const n of documentData.quantized_notes)n.original_score_end??=n.score_end;
 const body=$('notes');body.replaceChildren();const reviews=visibleNotes().filter(n=>n.review);$('reviewCount').textContent=reviews.length;$('emptyReviews').hidden=reviews.length>0;
 for(const n of reviews){const tr=document.createElement('tr');tr.dataset.id=n.id;tr.classList.toggle('selected',selectedIds.has(n.id));tr.onclick=e=>{selectNote(n.id,true,e.shiftKey);revealAdjustment();};
 const name=document.createElement('td'),button=document.createElement('button');button.className='note-select';button.textContent=`音符 ${noteNumber(n)}`;button.title=n.review_reason||'起音或音長需要校對';name.append(button);tr.append(name);
 for(const value of [n.score_start,n.score_end]){const td=document.createElement('td');td.textContent=`${(value*period()).toFixed(3)} 秒`;tr.append(td);}body.append(tr);
 }
 renderAdjustment();if(typeof renderArrangement==='function')renderArrangement();
}
$('durationMode').onchange=e=>{documentData.duration_mode=e.target.value;for(const n of documentData.quantized_notes)n.score_end=fixed32()?n.score_start+.125:n.original_score_end;changed();updateScore();};
$('zoomIn').onclick=()=>{rollZoom=Math.min(600,rollZoom*1.5);drawRoll();};$('zoomOut').onclick=()=>{rollZoom=Math.max(60,rollZoom/1.5);drawRoll();};
async function save(force=false){
 if(saving||(!dirty()&&!force))return;
 if(!$('songName').value.trim()||!$('arrangementName').value.trim()){status('曲名與譜名都必填');return;}
 const onlyMetadata=metadataOnly,metadata={name:$('songName').value.trim(),arrangementName:$('arrangementName').value.trim(),artist:documentData.artist||'',album:documentData.album||'',guitar_half_time:documentData.guitar_half_time!==false,guitar_first_attack_only:documentData.guitar_first_attack_only!==false,guitar_lower_register:documentData.guitar_lower_register!==false,guitar_bass_mode:documentData.guitar_bass_mode||'full',guitar_score_type:documentData.guitar_score_type||'fingerstyle',guitar_chord_mode:documentData.guitar_chord_mode||'singing',guitar_pattern:documentData.guitar_score_type==='chord'?'auto':documentData.guitar_pattern||'auto',chord_overrides:documentData.chord_overrides||[]};
 saving=true;$('saveState').textContent='套用中…';downloads();const snapshot=revision;
 try{const payload=onlyMetadata?metadata:{edits:structuredClone(documentData.score_edits),score_notes:structuredClone(documentData.quantized_notes),score_baseline:structuredClone(documentData.score_baseline??{}),arpeggios:structuredClone(documentData.arpeggios??[]),duration_mode:documentData.duration_mode||'original',manual_sections:documentData.manual_sections??[],meter_edits:documentData.meter_edits??null,role_edits:documentData.role_edits??{},follow_melody:documentData.follow_melody!==false,...metadata};
  const d=await api(`/api/jobs/${jobId}/${onlyMetadata?'metadata':'corrections'}`,{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});savedRevision=snapshot;
  if(snapshot===revision){documentData=d;metadataOnly=false;if(!onlyMetadata)updateScore();else editHistory.sync(captureEditState());$('saveState').textContent='已套用';const conflicts=d.melody_analysis?.manual_conflicts??[];if(conflicts.length)status(`已保留手動聲部；${conflicts.length} 個32分格有重複旋律或低音，請校對拍點。`);}
 }catch(e){$('saveState').textContent='套用失敗，點此重試';status(e.message);}finally{saving=false;downloads();if(dirty()&&savedRevision===snapshot)$('saveState').textContent='未套用';}
}
$('saveChanges').onclick=()=>save(true);window.addEventListener('beforeunload',e=>{if(!closingStudio&&(dirty()||projectDirty)){e.preventDefault();e.returnValue='';}});
function refreshBothPlayback(){setControl($('playBoth'),!$('player').paused&&midi.playing?'全部暫停':'一起播放',!$('player').paused&&midi.playing?'pause':'play');}
$('player').onplay=refreshBothPlayback;$('player').onpause=refreshBothPlayback;$('player').onended=refreshBothPlayback;$('player').ontimeupdate=()=>{$('rawCursor').style.left=`${100*$('player').currentTime/($('player').duration||1)}%`;};$('waveWrap').onclick=e=>{const r=$('waveWrap').getBoundingClientRect();$('player').currentTime=Math.max(0,(e.clientX-r.left)/r.width)*($('player').duration||0);};
$('midiPlay').onclick=async()=>{if(midi.playing)midi.pause();else{try{await midi.play();}catch(e){status(`播放失敗：${e.message}`);}}};$('playBoth').onclick=async()=>{if(!$('player').paused&&midi.playing){$('player').pause();midi.pause();return;}try{await Promise.all([$('player').play(),midi.play()]);refreshBothPlayback();}catch(e){$('player').pause();midi.pause();status(`播放失敗：${e.message}`);}};$('midiStop').onclick=()=>midi.stop();$('midiSeek').oninput=e=>midi.seek(Number(e.target.value));
$('midiVolume').oninput=e=>{midi.setVolume(Number(e.target.value)/100);$('volumeValue').textContent=`${e.target.value}%`;markProjectChanged();};
function drawWave(){const canvas=$('wave'),ctx=canvas.getContext('2d');canvas.width=Math.max(1,$('waveWrap').clientWidth);ctx.fillStyle='#121512';ctx.fillRect(0,0,canvas.width,canvas.height);ctx.fillStyle='#439664';const max=Math.max(.001,...peaks);peaks.forEach((p,i)=>{const h=p/max*(canvas.height-12);ctx.fillRect(i/peaks.length*canvas.width,(canvas.height-h)/2,Math.max(1,canvas.width/peaks.length),h);});}
function drawRoll(){
 if(!documentData)return;const canvas=$('roll'),ctx=canvas.getContext('2d'),notes=visibleNotes(),p=period();rollMin=Math.max(21,Math.min(48,...notes.map(n=>n.pitch))-3);rollMax=Math.min(108,Math.max(72,...notes.map(n=>n.pitch))+3);
 // Give overlapping notes of the same pitch separate lanes so each remains selectable.
 const pitches=new Map();for(let pitch=rollMin;pitch<=rollMax;pitch++)pitches.set(pitch,{ends:[],notes:[]});
 for(const n of [...notes].sort((a,b)=>a.score_start-b.score_start)){const group=pitches.get(n.pitch);let lane=group.ends.findIndex(end=>end<=n.score_start+1e-6);if(lane<0)lane=group.ends.length;group.ends[lane]=n.score_end;group.notes.push({n,lane});}
 const slots=[...pitches.values()].reduce((total,g)=>total+Math.max(1,g.ends.length),0),row=fitPitch?Math.max(5,($('rollViewport').clientHeight-110)/slots):Math.max(11,680/slots)*pitchZoom;canvas.height=Math.ceil(104+slots*row);
 const duration=Math.max(1,...notes.map(n=>n.score_end*p),...(documentData.measures??[]).map(m=>m.end_beat*p));canvas.width=Math.min(30000,Math.max($('rollViewport').clientWidth,duration*rollZoom));rollScale=(canvas.width-62)/duration;
 ctx.fillStyle='#111411';ctx.fillRect(0,0,canvas.width,canvas.height);ctx.font='10px Segoe UI';rollNotes=[];let y=100;
 for(let pitch=rollMax;pitch>=rollMin;pitch--){const group=pitches.get(pitch),height=Math.max(1,group.ends.length)*row;ctx.fillStyle=[1,3,6,8,10].includes(pitch%12)?'#181c18':'#111411';ctx.fillRect(42,y,canvas.width,height);if(pitch%12===0){ctx.fillStyle='#858f86';ctx.fillText('C'+(Math.floor(pitch/12)-1),4,y+row);}for(const {n,lane} of group.notes)rollNotes.push({n,x:42+n.score_start*p*rollScale,y:y+lane*row,w:Math.max(3,(n.score_end-n.score_start)*p*rollScale),h:row});y+=height;}
 if(typeof paintSectionBackground==='function')paintSectionBackground(ctx,canvas);
 const [num,den]=documentData.settings.meter.split('/').map(Number),bar=num*4/den,allMeasures=documentData.measures??Array.from({length:Math.ceil(duration/p/bar)},(_,i)=>({number:i+1,start_beat:i*bar,end_beat:(i+1)*bar,meter:documentData.settings.meter}));
 for(const line of timelineGrid(allMeasures,duration/p)){const x=42+line.beat*p*rollScale;ctx.lineWidth=line.bar?1.4:line.group?1.1:1;ctx.strokeStyle=line.bar?'#586559':line.group?'#3e4b3f':line.pulse?'#303a31':line.sixteenth?'#232b24':'#1b221c';ctx.beginPath();ctx.moveTo(x,78);ctx.lineTo(x,canvas.height);ctx.stroke();if(line.bar){ctx.fillStyle='#8d988f';ctx.fillText(line.measure.pickup?'弱起':`${line.measure.number} ${line.measure.meter}`,x+3,90);}}ctx.lineWidth=1;
 const arpeggioIds=new Set((documentData.arpeggios??[]).flatMap(g=>g.note_ids));const targets=$('noteTargets');targets.replaceChildren();for(const {n,x,y,w,h} of rollNotes){ctx.fillStyle=arpeggioIds.has(n.id)?'#ffad58':n.role==='melody'?'#bd9cff':n.role==='bass'?'#5fd4c4':'#67946e';ctx.fillRect(x,y+1,w,Math.max(2,h-2));if(n.review){ctx.strokeStyle='#f2ba69';ctx.strokeRect(x,y,w,h);}if(selectedIds.has(n.id)){ctx.strokeStyle='#1ed760';ctx.lineWidth=2;ctx.strokeRect(x,y,w,h);ctx.lineWidth=1;}const button=document.createElement('button');button.className='roll-note';button.classList.toggle('selected',selectedIds.has(n.id));button.classList.toggle('arpeggio',arpeggioIds.has(n.id));button.dataset.id=n.id;button.title=button.ariaLabel=`音符 ${noteNumber(n)}`;button.style.cssText=`left:${x}px;top:${y}px;width:${w}px;height:${h}px`;button.onclick=e=>{e.stopPropagation();selectNote(n.id,false,e.shiftKey);};targets.append(button);}
 if(timelineSelectionStart!==null){const x=42+timelineSelectionStart*p*rollScale;ctx.save();ctx.strokeStyle='#1ed760';ctx.setLineDash([4,4]);ctx.beginPath();ctx.moveTo(x,100);ctx.lineTo(x,canvas.height);ctx.stroke();ctx.restore();}
 midi.tick();if(typeof drawArrangement==='function')drawArrangement();
}
// Pointer capture permits dragging from either empty space or a note, across scrolling.
let boxDrag=null,boxFrame=null,suppressClickUntil=0;
const rollLayer=$('rollLayer');
$('pitchIn').onclick=()=>{fitPitch=false;pitchZoom=Math.min(3,pitchZoom*1.2);drawRoll();};
$('pitchOut').onclick=()=>{fitPitch=false;pitchZoom=Math.max(.5,pitchZoom/1.2);drawRoll();};
$('fitPitch').onclick=()=>{fitPitch=true;pitchZoom=1;drawRoll();};
new ResizeObserver(()=>{if(documentData&&fitPitch)drawRoll();}).observe($('rollViewport'));
function rollPoint(clientX,clientY){const r=rollLayer.getBoundingClientRect();return {x:Math.max(0,Math.min($('roll').width,clientX-r.left)),y:Math.max(0,Math.min($('roll').height,clientY-r.top))};}
function boxBounds(drag){const point=rollPoint(drag.clientX,drag.clientY);return {left:Math.min(drag.start.x,point.x),top:Math.min(drag.start.y,point.y),right:Math.max(drag.start.x,point.x),bottom:Math.max(drag.start.y,point.y)};}
function paintBox(){if(!boxDrag?.moving)return;const b=boxBounds(boxDrag),box=$('selectionBox');box.hidden=false;box.style.cssText=`left:${b.left}px;top:${b.top}px;width:${b.right-b.left}px;height:${b.bottom-b.top}px`;}
function scrollBox(){
 if(!boxDrag?.moving)return;
 const view=$('rollViewport'),r=view.getBoundingClientRect(),speed=(point,min,max)=>point<min+28?-Math.min(18,(min+28-point)/2):point>max-28?Math.min(18,(point-max+28)/2):0;
 view.scrollLeft+=speed(boxDrag.clientX,r.left,r.right);view.scrollTop+=speed(boxDrag.clientY,r.top,r.bottom);paintBox();boxFrame=requestAnimationFrame(scrollBox);
}
function finishBox(cancelled=false){
 if(!boxDrag)return;
 if(typeof clearArrangementSelection==='function')clearArrangementSelection();const drag=boxDrag;boxDrag=null;cancelAnimationFrame(boxFrame);boxFrame=null;$('selectionBox').hidden=true;suppressClickUntil=performance.now()+500;
 if(rollLayer.hasPointerCapture(drag.pointerId))rollLayer.releasePointerCapture(drag.pointerId);
 if(cancelled)return;
 if(typeof repeatDetectionOn!=='undefined'&&repeatDetectionOn&&drag.additive){
  const b=boxBounds(drag),start=Math.max(0,(b.left-42)/rollScale/period()),end=Math.max(start+.0001,(b.right-42)/rollScale/period());
  const bars=(documentData.measures??[]).filter(m=>m.start_beat<end&&m.end_beat>start);
  if(bars.length)toggleRepeatTarget(bars[0].start_beat,bars.at(-1).end_beat);
  return;
 }
 if(drag.moving){const b=boxBounds(drag);if(!drag.additive)selectedIds.clear();for(const o of rollNotes)if(o.x<=b.right&&o.x+o.w>=b.left&&o.y<=b.bottom&&o.y+o.h>=b.top)selectedIds.add(o.n.id);selected=[...selectedIds].at(-1)??null;renderNotes();drawRoll();}
 else if(drag.noteId)selectNote(drag.noteId,false,drag.additive);
 else{timelineSelectionStart=Math.max(0,(drag.start.x-42)/rollScale/period());midi.seek(timelineSelectionStart*period());renderNotes();drawRoll();}
}
rollLayer.addEventListener('pointerdown',e=>{if(e.target.closest('#arrangeLayer'))return;
 if(!documentData||e.button!==0||e.pointerType!=='mouse')return;
 e.preventDefault();boxDrag={pointerId:e.pointerId,start:rollPoint(e.clientX,e.clientY),clientX:e.clientX,clientY:e.clientY,initialX:e.clientX,initialY:e.clientY,additive:e.shiftKey,noteId:e.target.closest('.roll-note')?.dataset.id,moving:false};rollLayer.setPointerCapture(e.pointerId);
});
rollLayer.addEventListener('pointermove',e=>{if(!boxDrag||e.pointerId!==boxDrag.pointerId)return;boxDrag.clientX=e.clientX;boxDrag.clientY=e.clientY;if(!boxDrag.moving&&Math.hypot(e.clientX-boxDrag.initialX,e.clientY-boxDrag.initialY)>4){boxDrag.moving=true;boxFrame=requestAnimationFrame(scrollBox);}paintBox();});
rollLayer.addEventListener('pointerup',e=>{if(boxDrag&&e.pointerId===boxDrag.pointerId){boxDrag.clientX=e.clientX;boxDrag.clientY=e.clientY;finishBox();}});
rollLayer.addEventListener('pointercancel',()=>finishBox(true));rollLayer.addEventListener('lostpointercapture',()=>finishBox(true));
rollLayer.addEventListener('click',e=>{if(e.detail>0&&performance.now()<suppressClickUntil){e.preventDefault();e.stopPropagation();}},true);
window.addEventListener('keydown',e=>{if(e.key==='Escape'&&boxDrag){e.preventDefault();finishBox(true);}});window.addEventListener('blur',()=>finishBox(true));
window.onresize=()=>{drawWave();drawRoll();};
// Each page opens a fresh workspace; old job links never restore a score.
try{localStorage.removeItem('pianoJob');}catch{}
refreshUploadPlacement();health();

$('noteView').onchange=()=>{selectedIds.clear();selected=null;clearArrangementSelection();updateScore();};
$('playVoice').onchange=()=>loadMidi();
$('followMelody').onchange=e=>{documentData.follow_melody=e.target.checked;changed();};
function applyFollowers(changes){for(const c of changes){const n=documentData.quantized_notes.find(n=>n.id===c.id);n.score_start+=c.delta;n.original_score_end+=c.delta;n.score_end=fixed32()?n.score_start+.125:n.original_score_end;n.review=false;remember(n,true,false,false);documentData.score_edits[n.id].follow_melody_id=c.follow_melody_id;}}
function setWorkspaceInert(value){$('workspace').inert=value;$('sidebarScoreControls').inert=value;}
function revealAdjustment(){showSidebarPanel('editPanel');$('sidebarScroll').scrollTop=0;}
function updateProjectControls(){
 const busy=working||saving||guitarExporting||projectSaving||projectOpening;
 $('sidebarScroll').inert=busy;$('openProject').disabled=busy;$('saveProject').disabled=busy||!documentData;$('saveProject').hidden=!documentData;
 setControl($('openProject'),projectOpening?'開啟中':'開啟專案',projectOpening?'loader':'folder');
 $('saveProjectAs').hidden=!documentData;$('saveProjectAs').disabled=busy;
 setControl($('saveProject'),projectSaving?'儲存中':'儲存專案',projectSaving?'loader':'save');
 $('projectSaveState').hidden=!projectDirty&&!projectWasSaved;
 $('projectSaveState').textContent=projectDirty?'尚未儲存':'專案已儲存';
}
function markProjectChanged(){if(documentData){projectDirty=true;updateProjectControls();}}
function projectView(){const viewport=$('rollViewport');return {volume:Number($('midiVolume').value),note_view:$('noteView').value,play_voice:$('playVoice').value,roll_zoom:rollZoom,pitch_zoom:pitchZoom,fit_pitch:fitPitch,scroll_left:viewport.scrollLeft,scroll_top:viewport.scrollTop};}
$('openProject').onclick=()=>$('projectFile').click();
$('projectFile').onchange=e=>{const file=e.target.files[0];e.target.value='';openProjectFile(file);};
async function openProjectFile(file,relative=null){if(!file||working||saving||projectSaving||projectOpening)return;
 if(projectDirty&&!window.confirm('目前修改尚未儲存專案，仍要開啟其他專案？'))return;
 projectOpening=true;setWorkspaceInert(true);midi.stop();$('player').pause();refreshButton();status('開啟專案…');
 try{const form=new FormData();form.append('file',file);const restored=await api('/api/projects/open',{method:'POST',body:form});
  projectPath=relative;documentData=restored.document;jobId=restored.id;documentData.score_edits??={};revision=savedRevision=0;projectDirty=false;projectWasSaved=true;chosenFile=null;selected=null;selectedIds.clear();peaks=[];resetArrangementState();
  const view=restored.view;$('noteView').value=view.note_view;$('playVoice').value=view.play_voice;rollZoom=view.roll_zoom;pitchZoom=view.pitch_zoom;fitPitch=view.fit_pitch;
  $('midiVolume').value=view.volume;$('volumeValue').textContent=`${view.volume}%`;midi.setVolume(view.volume/100);
  $('audioFile').value='';$('fileLabel').textContent=file.name;$('player').src=`/api/jobs/${jobId}/files/audio.wav`;render();$('saveState').textContent='已套用';
  try{peaks=(await api(`/api/jobs/${jobId}/waveform`)).peaks;drawWave();status('專案已開啟');}catch{status('專案已開啟；波形讀取失敗，仍可編輯與播放。');}
  requestAnimationFrame(()=>{$('rollViewport').scrollLeft=view.scroll_left;$('rollViewport').scrollTop=view.scroll_top;});
 }catch(error){status(`開啟失敗：${error.message}`);}finally{projectOpening=false;setWorkspaceInert(false);if(documentData)downloads();else refreshButton();}
}
$('saveProject').onclick=()=>saveToLibrary(false);
$('saveProjectAs').onclick=()=>saveToLibrary(true);
async function saveToLibrary(saveAs){
 if(!documentData||working||saving||guitarExporting||projectSaving||projectOpening)return;
 let relative=projectPath;
 const direct=!saveAs&&relative?.toLowerCase().endsWith('.ogtab');
 if(!direct){
  const suggested=relative?.replace(/\.pianoproject$/i,'.ogtab')||exportFilename(documentData,'ogtab');
  const value=prompt('Library 內的儲存路徑（可輸入新資料夾，例如 歌手/曲名/專案.ogtab）',suggested);
  if(!value?.trim())return;
  relative=value.trim().replaceAll('\\','/');
  if(!/\.ogtab$/i.test(relative))relative+='.ogtab';
 }
 projectSaving=true;setWorkspaceInert(true);refreshButton();
 try{
  if(dirty()){await save();if(dirty())throw Error('請先套用修改');}
  const expected=jobId,snapshot=revision;
  const write=overwrite=>api('/api/jobs/'+expected+'/save-project',{
   method:'POST',headers:{'Content-Type':'application/json'},
   body:JSON.stringify({view:projectView(),relative,overwrite})
  });
  try{await write(Boolean(direct));}
  catch(error){
   if(error.message!=='同名專案已存在')throw error;
   if(!confirm('覆蓋現有專案？\n'+relative))return;
   await write(true);
  }
  if(jobId!==expected||revision!==snapshot)throw Error('譜面已改變，請重新儲存');
  projectPath=relative;projectDirty=false;projectWasSaved=true;status('已儲存至 Library/'+relative);
 }catch(error){status('儲存失敗：'+error.message);}
 finally{projectSaving=false;setWorkspaceInert(false);downloads();}
}
for(const id of ['noteView','playVoice'])$(id).addEventListener('change',markProjectChanged);
for(const id of ['zoomIn','zoomOut','pitchIn','pitchOut','fitPitch'])$(id).addEventListener('click',markProjectChanged);

function fillArrangementName(){
 if(!documentData)return;
 const mode=documentData.guitar_score_type==='chord'?(documentData.guitar_chord_mode||'singing'):(documentData.guitar_bass_mode||'full');
 const label={full:'完整',simple:'簡單',singing:'彈唱',chords:'和弦'}[mode];
 documentData.arrangementName=`AI編譜 (${label})`;
 $('arrangementName').value=documentData.arrangementName;
}

function refreshGuitarModes(){
 const chord=documentData?.guitar_score_type==='chord',select=$('guitarBassMode');
 $('guitarScoreType').value=chord?'chord':'fingerstyle';
 const group=chord?'chord':'fingerstyle';
 if(select.dataset.group!==group){
  select.replaceChildren();
  for(const [value,label,disabled] of chord?[['singing','彈唱',false],['chords','和弦',false]]:[['full','完整',false],['simple','簡單',false]]){
   const option=document.createElement('option');option.value=value;option.textContent=label;option.disabled=disabled;select.append(option);
  }
  select.dataset.group=group;
 }
 select.value=chord?(documentData.guitar_chord_mode||'singing'):(documentData?.guitar_bass_mode||'full');
 $('guitarFirstAttackOnly').closest('label').hidden=false;
 $('guitarLowerRegister').closest('label').hidden=chord&&documentData.guitar_chord_mode==='chords';
 $('guitarLowerRegister').closest('label').title=chord?'前奏／間奏／尾奏使用與簡單指彈相同的樂句降八度；仍無法保留完整旋律時，整曲和弦與旋律一起降調。':'主旋律平均超過5品時試降整段；Capo 加相對品位不超過15';
}
for(const [id,key] of [['guitarScoreType','guitar_score_type']])$(id).onchange=e=>{
 if(!documentData)return;if(!dirty())metadataOnly=true;documentData[key]=e.target.value;
 if(e.target.value==='chord'){documentData.guitar_chord_mode='singing';documentData.guitar_pattern='auto';}
 fillArrangementName();recordEdit();revision++;markProjectChanged();$('saveState').textContent='未套用';downloads();
};


document.querySelectorAll('[data-file]').forEach(link=>link.addEventListener('click',async event=>{
 if(link.classList.contains('disabled')||guitarExporting){event.preventDefault();return;}
 if($('midiExportKey').value!=='json')return;
 event.preventDefault();if(!documentData||!jobId)return;
 const expectedJob=jobId,expectedDocument=documentData,snapshot=revision;
 const voice=link.dataset.file.includes('melody')?'melody':'all',duration=$('midiExportLength').value;
 guitarExporting=true;downloads();status('正在確認與 JSON 共用的調性，並產生 MIDI…');
 try{
  const response=await fetch(`/api/jobs/${expectedJob}/midi?voice=${voice}&duration=${duration}&key=json`);
  if(!response.ok){const error=await response.json().catch(()=>({}));throw Error(typeof error.detail==='string'?error.detail:'MIDI 轉出失敗');}
  const blob=await response.blob();
  if(jobId!==expectedJob||documentData!==expectedDocument||revision!==snapshot||dirty()||saving){status('譜面已變更，請套用後重新轉出 MIDI。');return;}
  const url=URL.createObjectURL(blob),download=document.createElement('a');download.href=url;
  download.download=exportFilename(documentData,'mid');
  download.click();setTimeout(()=>URL.revokeObjectURL(url),10000);
  const transpose=Number(response.headers.get('X-MIDI-Transpose')||0);
  status(`已轉出 MIDI · ${transpose?`跟隨 JSON 降 ${-transpose} 半音`:'JSON 維持原調，MIDI 音高不變'}`);
 }catch(error){status(`MIDI 轉出失敗：${error.message}`);}finally{guitarExporting=false;downloads();}
}));
$('midiExportLength').addEventListener('change',downloads);


function captureEditState(){
 if(!documentData)return null;
 const {notes,raw_notes,pedals,...mutable}=documentData;return structuredClone(mutable);
}
function resetEditHistory(){editHistory.reset(captureEditState());}
function recordEdit(){editHistory.record(captureEditState());}
window.addEventListener('keydown',e=>{
 if(!(e.ctrlKey||e.metaKey)||e.altKey||e.shiftKey||e.key.toLowerCase()!=='z')return;
 const native=e.target.closest?.('input,textarea,[contenteditable="true"]');
 if(native&&(!native.matches('input')||!['checkbox','radio','button'].includes(native.type)))return;
 if(!documentData)return;e.preventDefault();
 if(saving||working||guitarExporting||projectSaving||projectOpening){status('處理完成後才能返回。');return;}
 const previous=editHistory.undo();if(!previous){status('沒有可返回的修改（最多保留 10 步）。');return;}
 const {notes,raw_notes,pedals}=documentData;documentData={notes,raw_notes,pedals,...previous};
 for(const id of selectedIds)if(!documentData.quantized_notes.some(n=>n.id===id))selectedIds.delete(id);
 selected=[...selectedIds].at(-1)??null;stopRepeatDetection();arrangementRange=null;measureAnchor=null;
 revision++;projectDirty=true;midi.stop();$('player').pause();render(false);editHistory.sync(captureEditState());
 $('saveState').textContent='未套用';status(`已返回一步，還可返回 ${editHistory.steps.length} 步；按套用修改儲存。`);
});

// 從樂譜庫的「開啟專案」進來（/studio?project=<id>）：取得Library裡的 .ogtab 後直接開啟。
window.addEventListener('load',async()=>{const id=new URLSearchParams(location.search).get('project');if(!id)return;history.replaceState(null,'','/studio');
 status('從樂譜庫讀取專案…');
 try{const r=await fetch(`/api/library/projects/${encodeURIComponent(id)}`);if(!r.ok)throw Error((await r.json().catch(()=>({}))).detail||'找不到專案');
  const name=decodeURIComponent((r.headers.get('content-disposition')||'').match(/filename\*=utf-8''([^;]+)/i)?.[1]||'project.ogtab');
  await openProjectFile(new File([await r.blob()],name),decodeURIComponent(r.headers.get('X-Project-Path')||'')||null);}
 catch(error){status(`開啟失敗：${error.message}`);}});
