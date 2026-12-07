/* Real image/result views. Credentials remain exclusively in the HW client. */
(()=>{
'use strict';
const el=id=>document.getElementById(id);
let shown=null,lastLatest=null,controller=null,objectUrl=null,fileToken=0,listKey='',lastSource=null;
const checked=new Map();let liveCache={enabled:false,images:[],requests:[]};
function formatScore(value){return Number.isFinite(value)&&value>=0&&value<=1?(value*100).toFixed(1)+'점':'미제공';}
function booksFor(id){const row=liveCache.images?.find(i=>i.image_id===id);return row?.analysis?.result||null;}
function pixelBox(book,result,job){
 if(book?.bbox_format!=='xywh'||!Array.isArray(book.bbox)||book.bbox.length!==4||result?.image_width!==job?.width||result?.image_height!==job?.height)return null;
 const [x,y,w,h]=book.bbox;if(![x,y,w,h].every(Number.isFinite)||x<0||y<0||w<=0||h<=0||x+w>job.width||y+h>job.height)return null;
 return {x,y,width:w,height:h};
}
function boxes(svgId,job){
 const svg=el(svgId);svg.replaceChildren();if(!job)return;
 svg.setAttribute('viewBox',`0 0 ${job.width} ${job.height}`);
 const result=booksFor(job.image_id);
 for(const book of Array.isArray(result?.books)?result.books:[]){const box=pixelBox(book,result,job);if(!box)continue;
  const r=document.createElementNS('http://www.w3.org/2000/svg','rect');for(const [k,v] of Object.entries(box))r.setAttribute(k,v);
  const t=document.createElementNS('http://www.w3.org/2000/svg','title');t.textContent=book.title_candidate||'제목 후보 미제공';r.append(t);svg.append(r);
 }
}
function rescanBoxes(job){
 const svg=el('currentRescanOverlay');svg.replaceChildren();if(!job)return;
 svg.setAttribute('viewBox',`0 0 ${job.width} ${job.height}`);
 for(const req of liveCache.requests||[]){
  if(!req.active||req.source_image_id!==job.image_id||req.scan_session_id!==job.scan_session_id||req.slot_id!==job.slot_id||!window.LibroReview.validRegion(req.region))continue;
  const rect=document.createElementNS('http://www.w3.org/2000/svg','rect'),r=req.region;
  for(const [k,v] of Object.entries({x:r.x*job.width,y:r.y*job.height,width:r.width*job.width,height:r.height*job.height}))rect.setAttribute(k,v);
  if(el('realRescanRequest').value===JSON.stringify([req.source_image_id,req.request_id]))rect.dataset.selected='true';svg.append(rect);
 }
}
function fileStatus(){const text=shown?(checked.get(shown)?.text||'저장 원본 · 접수 후 서버 원본 확인'):'촬영 원본 대기';el('serverFileStatus').textContent=text;const code=text.match(/HTTP\s+\d{3}/)?.[0]||'';el('fileWarning').textContent=text.includes('실패')?`서버 원본 확인 실패 ${code} · 저장 원본 표시 (상세 참조)`:'';el('fileWarning').hidden=!text.includes('실패');}
async function checkFile(job){
 if(!verified(job)||checked.has(job.image_id)||!liveCache.enabled)return;
 const token=++fileToken,id=job.image_id;controller?.abort();controller=new AbortController();const own=controller,timer=setTimeout(()=>own.abort(),10000);
 checked.set(id,{text:'서버 원본 확인 중'});fileStatus();
 try{
  const response=await fetch('/jobs/'+encodeURIComponent(id)+'/server-original',{cache:'no-store',signal:own.signal});
  if(!response.ok){let error;try{const value=await response.json();error=[value.error,value.diagnostic?.http_status?'HTTP '+value.diagnostic.http_status:'',value.diagnostic?.detail].filter(Boolean).join(' · ');}catch(e){}throw Error(error||'HW 원본 조회 HTTP '+response.status);}
  const blob=await response.blob();if(token!==fileToken||shown!==id){checked.delete(id);return;}
  if(objectUrl)URL.revokeObjectURL(objectUrl);objectUrl=URL.createObjectURL(blob);el('currentPhoto').src=objectUrl;
  checked.set(id,{text:'서버 원본 확인 · 전송 원본 SHA-256 일치'});
 }catch(e){if(token!==fileToken||shown!==id){checked.delete(id);return;}checked.set(id,{text:'서버 원본 확인 실패 · '+e.message+' · 저장된 전송 원본 표시'});}
 finally{clearTimeout(timer);if(token===fileToken)fileStatus();}
}
function renderBooks(job){
 if(job?.measurement)qualityResult(job);
 const result=job?booksFor(job.image_id):null,books=Array.isArray(result?.books)?result.books:[];
 el('bookSummary').textContent=`검출 ${Number.isInteger(result?.book_count)?result.book_count+'권':'미제공'} · 미식별 ${Number.isInteger(result?.not_found_count)?result.not_found_count+'권':'미제공'} · 식별 불확실 수: 확인 불가`;
 const values=books.map(b=>({anchor:b.anchor_id,title:b.title_candidate,call:b.call_number_candidate,score:b.score,status:b.identification_status,bbox:pixelBox(b,result,job)}));
 const key=JSON.stringify([job?.image_id,values]);if(key===listKey)return;listKey=key;
 const list=el('bookList');list.replaceChildren();
 if(!values.length){const p=document.createElement('p');p.textContent='도서별 결과 대기 / 서버 미제공';list.append(p);}
 for(const [index,b] of values.entries()){
  const item=document.createElement('li'),title=document.createElement('strong'),detail=document.createElement('span');
  title.textContent=`${b.anchor||index+1} · ${b.title||'제목 후보 미제공'}`;
  detail.textContent=`청구기호 후보: ${b.call||'미제공'} · 점수: ${formatScore(b.score)} · ${b.status||'식별 상태 미제공'}${b.bbox?'':' · 좌표 확인 불가'}`;
  item.append(title,detail);list.append(item);
 }
}
function sync(){
 liveCache=el('reviewMock').checked?{enabled:false,images:[],requests:[]}:window.LibroReview?.liveSnapshot()||{enabled:false,images:[],requests:[]};
 const captures=window.LibroReview?.captures()||[],latest=captures.at(-1),root=captures[0];
 const context=latest?`${latest.scan_session_id}|${latest.slot_id}|${latest.image_id}`:'';
 if(context!==lastLatest){lastLatest=context;shown=latest?.image_id||null;}
 const select=el('captureRoundView'),previous=select.value;select.replaceChildren();
 for(const [index,job] of captures.entries()){const o=document.createElement('option');o.value=job.image_id;o.textContent=`${index+1}차 · ${job.review_link?'부분 재촬영':'일반 촬영'} · ${formatTime(job.captured_at)}`;select.append(o);}
 const job=captures.find(j=>j.image_id===shown)||latest;shown=job?.image_id||null;select.value=shown||'';select.disabled=busy||!job;
 const source=job?.image_id||null;
 if(source!==lastSource){lastSource=source;fileToken++;controller?.abort();if(objectUrl){URL.revokeObjectURL(objectUrl);objectUrl=null;}
  el('currentPhoto').hidden=!job;el('currentPhotoEmpty').hidden=!!job;
  if(job)el('currentPhoto').src='/jobs/'+encodeURIComponent(job.image_id)+'/original';else el('currentPhoto').removeAttribute('src');
 }
 el('currentPhotoMeta').textContent=latest?`현재 ${captures.length}차 · ${latest.image_id} · ${formatTime(latest.captured_at)}`:'현재 이미지 — · 새 촬영 대기';
 el('currentCaptureSummary').textContent=latest?`${captures.length}차 촬영 · ${formatTime(latest.captured_at)}`:'새 촬영 대기';
 el('viewRoundLabel').textContent=job?`${captures.indexOf(job)+1}차 ${job.image_id===latest?.image_id?'최신':'이전 기록'} · 파랑: 도서 영역`:'파랑: 도서 영역';
 el('photoTransferState').textContent=latest?(verified(latest)?'이미지 전송 완료 · 서버 접수 확인':latest.state==='failed'?'이미지 전송 실패 · 같은 사진 재전송 가능':latest.state==='saved'?'이미지 저장 완료 · 미전송':'이미지 전송 중 · 저장 원본 표시'):'촬영 대기';
 el('photoTransferState').dataset.tone=latest?(verified(latest)?'success':latest.state==='failed'?'error':'sending'):'neutral';
 fileStatus();if(job)checkFile(job);renderBooks(job);boxes('currentBookOverlay',job);boxes('firstBookOverlay',root);rescanBoxes(job);window.LibroWorkflow?.sync();
}
el('captureRoundView').onchange=()=>{shown=el('captureRoundView').value;sync();};
el('serverFileRetry').onclick=()=>{if(shown)checked.delete(shown);sync();};
el('currentPhoto').onload=()=>sync();
window.LibroResults={sync,pixelBox,formatScore};
window.addEventListener('pagehide',()=>{controller?.abort();if(objectUrl)URL.revokeObjectURL(objectUrl);});
sync();
})();

/* Presentation-only workflow. Uses existing records and never sends capture/transfer commands. */
(()=>{
'use strict';
function initialize(){
 if(new URLSearchParams(location.hash.slice(1)).get('ui')==='legacy')return;
 const el=id=>document.getElementById(id),panel=document.querySelector('.camera-panel'),views=document.querySelector('.camera-views');
 if(!panel||!views||!window.LibroReview)return;
 const livePane=el('preview').closest('.camera-view'),firstPane=el('firstImage').closest('.camera-view'),currentPane=el('currentPhoto').closest('.camera-view'),results=panel.querySelector('.results-view');
 const marker=document.createComment('original analysis panel location');results.before(marker);
 const style=document.createElement('style');style.id='workflowStyles';style.textContent=`
 .workflow-stagebar{padding:8px 10px;border-block:1px solid #31445d;display:flex;align-items:center;gap:6px;flex-wrap:wrap;background:#16263b;color:#e9f0fb;flex-shrink:0}
 .workflow-stagebar button,.workflow-stagebar a{font-size:13px;min-height:34px;padding:6px 10px;border-radius:6px;white-space:nowrap}
 .workflow-stagebar button[aria-pressed="true"]{background:#2164dc;color:white;border-color:#6aa5ff}
 .workflow-stagebar a{color:#c4d5eb;text-decoration:underline;margin-left:auto;display:inline-flex;align-items:center}
 #workflowHint{flex-basis:100%;margin:1px 0 0;font-size:12px;line-height:1.5;color:#c2d4eb;max-height:38px;overflow:auto}
 .camera-panel[data-workflow-phase="initial"]>.demo-guidance,.camera-panel[data-workflow-phase="analysis"]>.demo-guidance{display:none}
 .camera-panel[data-workflow-phase="initial"]>.camera-views{grid-template-columns:minmax(0,1fr);grid-template-rows:minmax(0,1fr)}
 .camera-panel[data-workflow-phase="initial"]>.camera-views>.camera-view{grid-area:1/1;min-width:0}
 .camera-panel[data-workflow-phase="initial"]>.camera-views>.camera-view:nth-child(1){visibility:visible;pointer-events:auto}
 .camera-panel[data-workflow-phase="initial"]>.camera-views>.camera-view:nth-child(2),.camera-panel[data-workflow-phase="initial"]>.camera-views>.current-view{visibility:hidden;pointer-events:none}
 .camera-panel[data-workflow-phase="initial"]>.results-view,.camera-panel[data-workflow-phase="recapture"]>.results-view{display:none}
 .camera-panel[data-workflow-phase="recapture"]>.camera-views{grid-template-columns:repeat(2,minmax(0,1fr));grid-template-rows:minmax(0,1fr)}
 .camera-panel[data-workflow-phase="recapture"]>.camera-views>.camera-view:nth-child(1){grid-area:1/2;visibility:visible;pointer-events:auto}
 .camera-panel[data-workflow-phase="recapture"]>.camera-views>.camera-view:nth-child(2){grid-area:1/1;visibility:visible;pointer-events:auto}
 .camera-panel[data-workflow-phase="recapture"]>.camera-views>.current-view{grid-area:1/1;visibility:hidden;pointer-events:none}
 .camera-panel[data-workflow-phase="recapture"][data-workflow-reference="current"]>.camera-views>.camera-view:nth-child(2){visibility:hidden;pointer-events:none}
 .camera-panel[data-workflow-phase="recapture"][data-workflow-reference="current"]>.camera-views>.current-view{visibility:visible;pointer-events:auto;grid-area:1/1}
 .camera-panel[data-workflow-phase="analysis"]>.camera-views{grid-template-columns:minmax(0,1.15fr) minmax(280px,1fr);grid-template-rows:minmax(0,1fr)}
 .camera-panel[data-workflow-phase="analysis"]>.camera-views>.camera-view:nth-child(1),.camera-panel[data-workflow-phase="analysis"]>.camera-views>.camera-view:nth-child(2){grid-area:1/1;visibility:hidden;pointer-events:none}
 .camera-panel[data-workflow-phase="analysis"]>.camera-views>.current-view{grid-area:1/1;visibility:visible;pointer-events:auto}
 .camera-panel[data-workflow-phase="analysis"]>.camera-views>.results-view{grid-area:1/2;visibility:visible;padding:10px 14px;margin:0;background:#f4f8fe;color:#20354e;border:1px solid #c8d7e9;border-radius:7px;min-height:0;overflow:auto;gap:5px}
 .camera-panel[data-workflow-phase="analysis"] .results-view>.view-label{flex-wrap:wrap;color:#20354e;font-size:14px;gap:6px}
 .camera-panel[data-workflow-phase="analysis"] #bookList{font-size:16px;line-height:1.55;margin:0;padding-left:22px}
 .camera-panel[data-workflow-phase="analysis"] #bookList li{padding:10px 0;border-bottom:1px solid #dbe4ef}
 .camera-panel[data-workflow-phase="analysis"] #bookList strong{font-size:17px;display:block}
 .camera-panel[data-workflow-phase="analysis"] #bookList span{font-size:13px;line-height:1.6;display:block}
 .camera-panel[data-workflow-phase="analysis"] #bookSummary,.camera-panel[data-workflow-phase="analysis"] .candidate-note{font-size:12px;line-height:1.6;display:block}
 .camera-panel[data-workflow-phase="initial"] .view-label,.camera-panel[data-workflow-phase="recapture"] .view-label{font-size:13px}
 .workflow-manual-note{position:absolute;inset:0;display:grid;place-content:center;padding:24px;color:#b9cde6;text-align:center;font-size:16px;pointer-events:none}
 @media(min-width:1600px){.workflow-stagebar button{font-size:15px;min-height:38px}#workflowHint{font-size:13px}.camera-panel[data-workflow-phase="analysis"] #bookList strong{font-size:19px}.camera-panel[data-workflow-phase="analysis"] #bookList span{font-size:15px}}
 @media(max-width:760px){.workflow-stagebar{padding:6px;gap:4px}.workflow-stagebar button,.workflow-stagebar a{font-size:11px;padding:5px 7px}.camera-panel[data-workflow-phase="analysis"]>.camera-views{grid-template-columns:minmax(0,1fr);grid-template-rows:minmax(160px,1fr) minmax(180px,1fr)}.camera-panel[data-workflow-phase="analysis"]>.camera-views>.results-view{grid-area:2/1}.camera-panel[data-workflow-phase="recapture"]>.camera-views{grid-template-columns:repeat(2,minmax(0,1fr))}}
 `;document.head.append(style);
 const bar=document.createElement('nav');bar.className='workflow-stagebar';bar.setAttribute('aria-label','촬영 및 분석 화면 단계');
 bar.innerHTML='<button id="workflowInitial" type="button">1 최초 촬영 · 100%</button><button id="workflowRecapture" type="button">2 재촬영 · 50:50</button><button id="workflowAnalysis" type="button">3 분석 결과 · 100%</button><button id="workflowAuto" type="button">자동 전환</button><a id="workflowLegacy" href="#ui=legacy">기존 화면</a><p id="workflowHint" role="status"></p>';
 panel.querySelector('.camera-heading').after(bar);
 const manualNote=document.createElement('p');manualNote.className='workflow-manual-note';manualNote.textContent='수동 이미지 전송 모드 · 오른쪽에서 파일을 선택하세요.';manualNote.hidden=!manualMode;el('preview').parentElement.append(manualNote);
 let manual=null,context=null,lastImage=null,phase='initial',syncing=false,selectingReference=false;
 const labels={initial:'최초 촬영 · 실시간 카메라',recapture:'재촬영 · 기준 이미지와 실시간 카메라',analysis:'분석 결과 · 원본과 서버 식별 후보',legacy:'원본 보기 · 기존 비교 화면'};
 function sync(){
  if(syncing||el('imageZoom').open)return;
  syncing=true;
  try{
   const captures=window.LibroReview.captures(),snapshot=window.LibroReview.snapshot(),live=window.LibroReview.liveSnapshot(),latest=captures.at(-1),first=captures[0];
   const nextContext=JSON.stringify([active?.id,el('slot').value.trim(),first?.image_id||null]);
   if(nextContext!==context||(lastImage&&latest?.image_id!==lastImage)){manual=null;context=nextContext;}
   lastImage=latest?.image_id||null;
   const ids=new Set(captures.map(j=>j.image_id));
   const outstanding=(live.requests||[]).filter(r=>r.active&&ids.has(r.source_image_id)&&r.scan_session_id===active?.id&&r.slot_id===el('slot').value.trim()&&r.upload_state!=='ACCEPTED');
   const row=(live.images||[]).find(r=>r.image_id===latest?.image_id);
   let automatic='initial';
   if(snapshot.mock){
    const state=snapshot.model?.analysis?.status;
    automatic=state==='recapture'?'recapture':state==='reviewed'?'analysis':state==='analyzing'&&snapshot.model?.captures?.length>1?'recapture':'initial';
   }else if(captures.length){
    automatic=outstanding.length?'recapture':row?.ocr_status==='DONE'?'analysis':captures.length>1&&row?.ocr_status!=='FAILED'?'recapture':'initial';
   }
   phase=manual||automatic;
   const selectedRequest=(live.requests||[]).find(r=>JSON.stringify([r.source_image_id,r.request_id])===el('realRescanRequest').value&&ids.has(r.source_image_id));
   const reference=phase==='recapture'&&selectedRequest?.source_image_id!==first?.image_id&&selectedRequest?'current':'first';
   const desired=phase==='analysis'?latest?.image_id:reference==='current'?selectedRequest.source_image_id:null;
   const rounds=el('captureRoundView');
   if(desired&&rounds.value!==desired&&[...rounds.options].some(option=>option.value===desired)){
    selectingReference=true;
    try{rounds.value=desired;rounds.dispatchEvent(new Event('change'));}finally{selectingReference=false;}
   }
   panel.dataset.workflowReference=reference;
   panel.dataset.workflowPhase=phase;
   if(phase==='analysis'){if(results.parentElement!==views)views.append(results);}
   else if(results.parentElement!==panel)marker.after(results);
   livePane.setAttribute('aria-hidden',String(phase==='analysis'));
   firstPane.setAttribute('aria-hidden',String(phase==='legacy'?views.dataset.photoView==='latest':phase!=='recapture'||reference==='current'));
   currentPane.setAttribute('aria-hidden',String(phase==='legacy'?views.dataset.photoView==='first':phase!=='analysis'&&!(phase==='recapture'&&reference==='current')));
   panel.querySelector('.camera-heading>span').textContent=manualMode&&phase==='initial'?'수동 이미지 전송':labels[phase];
   for(const [id,value] of [['workflowInitial','initial'],['workflowRecapture','recapture'],['workflowAnalysis','analysis']])el(id).setAttribute('aria-pressed',String(phase===value));
   el('workflowAuto').setAttribute('aria-pressed',String(manual===null));
   let detail=!latest?'촬영 대기 · 화면 전환은 촬영이나 전송을 실행하지 않습니다.':row?.ocr_status==='FAILED'?'분석 실패 · 기존 원본과 전송 이력을 보존했습니다.':row?.ocr_status==='DONE'?'이미지별 분석 완료 · 최종 통합 검수는 미확인입니다.':live.enabled?'AI 분석 결과 조회 중 · 진행률은 API에서 제공하지 않습니다.':'AI 결과 연동 대기 · 접수 성공과 분석 완료는 별개입니다.';
   if(phase==='recapture')detail='왼쪽 요청 기준 원본 / 오른쪽 실시간 영상 · 좌표는 해당 원본에만 표시합니다. '+(outstanding.length?'미접수 재촬영 '+outstanding.length+'건.':'재촬영 계획은 미확인입니다.');
   if(phase==='analysis'&&!row?.analysis?.result)detail='분석 결과 미제공 또는 연동 대기 · 임의의 결과를 표시하지 않습니다.';
   if(snapshot.mock)detail='가상 UI 테스트 · 실제 촬영·전송·AI 결과가 아닙니다.';
   const hint=(manual===null?'자동 · ':'수동 보기 · ')+detail;if(el('workflowHint').textContent!==hint)el('workflowHint').textContent=hint;
  }finally{syncing=false;}
 }
 function select(value){manual=value;sync();}
 for(const [id,value] of [['workflowInitial','initial'],['workflowRecapture','recapture'],['workflowAnalysis','analysis']])el(id).addEventListener('click',()=>select(value));
 el('workflowAuto').onclick=()=>{manual=null;sync();};
 el('workflowLegacy').onclick=e=>{e.preventDefault();location.hash='ui=legacy';location.reload();};
 for(const id of ['viewFirst','viewLatest','viewCompare'])el(id).addEventListener('click',()=>select('legacy'));
 el('captureRoundView').addEventListener('change',()=>{if(!selectingReference)select('legacy');});
 el('imageZoom').addEventListener('close',sync);
 new MutationObserver(sync).observe(views,{attributes:true,attributeFilter:['data-photo-view']});
 window.LibroWorkflow={sync,snapshot:()=>({phase,automatic:manual===null,context}),select,automatic:()=>{manual=null;sync();}};
 sync();
}
if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',initialize,{once:true});else initialize();
})();
