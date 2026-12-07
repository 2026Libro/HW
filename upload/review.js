/* HW review UI: actual AI state bridge and explicitly separated local simulation. */
(()=>{
'use strict';
const el=id=>document.getElementById(id);
const names={waiting:'분석 대기',analyzing:'분석 중',recapture:'재촬영 필요',reviewed:'검수 완료',failed:'분석 실패'};
let jobs=[],root=null,model=null,storageKey=null,mock=false;
let live={enabled:false,images:[],requests:[]},liveReady=false,reviewPolling=false,reviewController=null,selectedRequest=null;
const clone=value=>JSON.parse(JSON.stringify(value));
function validRegion(r){return r&&['x','y','width','height'].every(k=>Number.isFinite(r[k]))&&r.x>=0&&r.y>=0&&r.width>0&&r.height>0&&r.x+r.width<=1&&r.y+r.height<=1;}
let selectedRoot=null,groupContext=null,latestRoot=null,draftGroup=false;
function rootId(j){let current=j;const seen=new Set();while(!seen.has(current.image_id)){seen.add(current.image_id);const source=current.review_link?.source_image_id;if(!source)return current.image_id;const parent=jobs.find(p=>p.image_id===source&&p.scan_session_id===j.scan_session_id&&p.slot_id===j.slot_id);if(!parent)break;current=parent;}return j.review_link?.initial_image_id||j.image_id;}
function contextCaptures(){return jobs.filter(j=>j.scan_session_id===active?.id&&j.slot_id===el('slot').value.trim()&&j.saved_ok!==false&&j.local_file_exists!==false).sort((a,b)=>String(a.saved_at||a.captured_at).localeCompare(String(b.saved_at||b.captured_at))||a.image_id.localeCompare(b.image_id));}
function actualCaptures(){return draftGroup?[]:contextCaptures().filter(j=>rootId(j)===selectedRoot);}
function syncGroups(){
 const context=JSON.stringify([active?.id,el('slot').value.trim()]),all=contextCaptures(),roots=[...new Set(all.map(rootId))],last=roots.at(-1)||null;
 if(context!==groupContext){groupContext=context;selectedRoot=last;latestRoot=last;draftGroup=false;selectedRequest=null;}
 else if(last!==latestRoot){selectedRoot=last;latestRoot=last;draftGroup=false;selectedRequest=null;}
 const select=el('captureGroup');select.replaceChildren();
 const empty=document.createElement('option');empty.value='';empty.textContent='새 일반 촬영 준비 · 이전 기록 보존';select.append(empty);
 for(const id of roots){const first=all.find(j=>j.image_id===id)||all.find(j=>rootId(j)===id),option=document.createElement('option');option.value=id;option.textContent=`기존 촬영 복구 · ${formatTime(first.captured_at)}`;select.append(option);}
 select.value=draftGroup?'':selectedRoot||'';select.disabled=busy;
}
function initial(){return {version:1,source:'ui_simulation',root_image_id:root.image_id,current_image_id:root.image_id,captures:[{image_id:root.image_id,initial_image_id:root.image_id,previous_image_id:null,recapture_request_id:null,round:1,source:'saved_hw_image'}],analysis:{status:'waiting',requests:[]}};}
function restore(){
 try{
  const value=JSON.parse(localStorage.getItem(storageKey));
  if(value?.version===1&&value.source==='ui_simulation'&&value.root_image_id===root.image_id&&Array.isArray(value.captures)&&value.captures.length>0&&value.captures.length<=100&&value.current_image_id===value.captures.at(-1).image_id&&names[value.analysis?.status]&&Array.isArray(value.analysis.requests)&&value.analysis.requests.every(r=>r.source_image_id===root.image_id&&validRegion(r.region)&&['open','captured'].includes(r.state)&&Number.isInteger(r.book_count)&&r.book_count>0))return value;
 }catch(e){}
 return initial();
}
function save(){try{localStorage.setItem(storageKey,JSON.stringify(model));}catch(e){el('reviewMockMessage').textContent='브라우저 저장 불가 · 현재 탭에서만 가상 상태를 유지합니다.';}}
function outstanding(){return mock&&model?model.analysis.requests.filter(r=>r.state==='open'):[];}
function overlay(){
 const image=el('firstImage'),svg=el('reviewOverlay');svg.replaceChildren();
 const w=image.naturalWidth||root?.width||2592,h=image.naturalHeight||root?.height||1944;
 svg.setAttribute('viewBox',`0 0 ${w} ${h}`);
 for(const req of (mock?outstanding():live.enabled?live.requests.filter(r=>r.active&&r.source_image_id===root?.image_id):[])){
  if(!validRegion(req.region))continue;
  const rect=document.createElementNS('http://www.w3.org/2000/svg','rect'),r=req.region;
  for(const [k,v] of Object.entries({x:r.x*w,y:r.y*h,width:r.width*w,height:r.height*h}))rect.setAttribute(k,String(v));
  const title=document.createElementNS('http://www.w3.org/2000/svg','title');title.textContent=mock?`가상 대상: ${req.location} · ${req.book_count}권`:`${position(req.position)} · ${req.target_book_count??'미제공'}권 · 해결 여부 확인 불가`;rect.append(title);if(!mock&&requestKey(req)===selectedRequest){rect.dataset.selected='true';rect.setAttribute('stroke-width','6');}svg.append(rect);
 }
}
function render(){
 if(!mock&&live.enabled){renderLive();return;}
 el('realReviewControls').hidden=true;el('realAnalysisDetails').hidden=true;
 el('reviewInstruction').textContent=mock?'가상 AI 테스트 안내 · 실제 서버 결과가 아닙니다.':'AI 재촬영 안내 대기';el('selectedTargetSummary').textContent='대상 선택 대기';
 el('recaptureProgressText').textContent=mock?'가상 테스트 · 실제 접수 진행률 아님':'재촬영 요청 확인 대기';el('recaptureProgress').max=1;el('recaptureProgress').value=0;el('recaptureAnalysisText').textContent='촬영·접수와 AI 재분석·최종 검수는 별개입니다.';el('reviewError').hidden=true;
 const state=mock&&model?model.analysis.status:'waiting',requests=outstanding();
 el('reviewBadge').textContent=mock?'가상 AI · 테스트 전용':'AI API 미연동';el('reviewBadge').dataset.demo=String(mock);
 el('reviewState').dataset.state=state;el('reviewStateText').textContent=names[state];
 el('reviewNote').textContent=!mock?'실제 AI 결과 API 미연동 · 업로드 접수와 분석 완료는 별개입니다.':({waiting:'가상 분석 대기 · 실제 AI 결과가 아닙니다.',analyzing:'가상 분석 중 · 분석 응답을 기다리는 화면입니다.',recapture:'빨간 박스 위치를 확인하고 부분 재촬영을 진행하세요. (가상)',reviewed:'가상 최종 검수 완료 · 실제 세션은 종료하지 않았습니다.',failed:'가상 분석 실패 · 이미지 접수 성공 여부와는 별개입니다.'})[state];
 el('targetLocation').textContent=requests.length?requests.map(r=>r.location).join(' · '):'—';
 el('targetBooks').textContent=mock?String(requests.reduce((n,r)=>n+r.book_count,0))+'권':'—';el('remainingRequests').textContent=mock?String(requests.length)+'건':'—';
 el('totalRequests').textContent='전체 '+(mock&&model?model.analysis.requests.length:0)+'건';
 el('reviewTargets').replaceChildren();for(const req of requests){const li=document.createElement('li');li.textContent=`${req.location} · ${req.book_count}권 · 가상 요청`;el('reviewTargets').append(li);}
 const actual=actualCaptures(),current=mock&&model?model.captures.at(-1):actual.at(-1);
 el('captureRound').textContent=root?`${mock?model.captures.length:actual.at(-1)?.review_link?.capture_round||1}차`:'—';
 el('roundSource').textContent=mock?'가상 재촬영 포함 · 실제 전송 없음':'실제 저장 기록 · 재시도는 차수 유지';
 el('reviewMockControls').hidden=!mock;
 el('previewComplete').disabled=!mock||state!=='reviewed'||requests.length>0;
 el('finishPolicy').textContent=(mock?`가상 기준: 정상 종료 ${state==='reviewed'&&!requests.length?'가능':'대기'} · `:'AI 종료 제한 준비 · ')+'실제는 기존 종료 정책 유지. 중단은 INCOMPLETE.';
 el('reviewLineage').replaceChildren();
 for(const [label,value] of [['최초 이미지 ID',root?.image_id],['현재 이미지 ID',current?.image_id],['이전 이미지 ID',mock?current?.previous_image_id:null],['재촬영 요청 ID',mock?current?.recapture_request_id:null]]){const dt=document.createElement('dt'),dd=document.createElement('dd');dt.textContent=label;dd.textContent=value||'—';el('reviewLineage').append(dt,dd);}
 overlay();controls();syncFinish();window.LibroResults?.sync();
}
function controls(){
 // Read existing gates; never override capture, retry, session or finish controls.
 if(!mock&&live.enabled){
  const req=currentRequest(),source=live.images.find(i=>i.image_id===req?.source_image_id);
  el('partialCapture').disabled=!req||req.capture_state!=='NOT_CAPTURED'||!source?.plan_valid||source.connection!=='ok'||busy||!canTransfer()||!!pending||manualMode;
  el('partialCapture').textContent='부분 재촬영 및 전송 · 새 이미지';
  el('applyReviewFixture').disabled=!root||busy;syncFinish();return;
 }
 el('partialCapture').disabled=!mock||!model||model.analysis.status!=='recapture'||!outstanding().length||busy||!canTransfer();
 el('partialCapture').textContent=mock?'부분 재촬영 · 가상 테스트':'부분 재촬영 · AI API 연동 대기';
 el('applyReviewFixture').disabled=!root||busy;
}
function sync(nextJobs){
 jobs=nextJobs||jobs;syncGroups();const captures=actualCaptures(),first=captures.find(j=>j.image_id===selectedRoot)||captures[0]||null;
 if(first?.image_id!==root?.image_id){
  root=first;storageKey=root?'libro-review-ui-v1:'+location.pathname+':'+root.scan_session_id+':'+root.image_id:null;
  model=root?restore():null;
  el('referenceEmpty').hidden=!!root;el('firstImage').hidden=!root;
  if(root){el('firstImage').src='/jobs/'+encodeURIComponent(root.image_id)+'/original';el('referenceMeta').textContent=`최초 ${root.image_id} · ${formatTime(root.captured_at)}`;}
  else{el('firstImage').removeAttribute('src');el('referenceMeta').textContent='최초 이미지 —';}
 }
 render();
 const last=actualCaptures().at(-1);if(last)renderJob(last);else el('lastShot').hidden=true;
}
el('captureGroup').onchange=()=>{selectedRoot=el('captureGroup').value||null;draftGroup=!selectedRoot;selectedRequest=null;sync();};
function prepareNew(){if(busy)return;draftGroup=true;selectedRoot=null;selectedRequest=null;sync();}
el('new').addEventListener('click',()=>{if(busy)return;prepareNew();message('새 일반 촬영 준비 · 다음 사진은 1차 촬영입니다. 기존 사진·요청은 기록에서 복구할 수 있으며 해결 완료로 처리하지 않습니다.');});
el('firstImage').onload=overlay;
new MutationObserver(overlay).observe(el('firstImage'),{attributes:true,attributeFilter:['src']});
el('firstImage').onerror=()=>{el('referenceEmpty').hidden=false;el('referenceEmpty').textContent='최초 이미지 표시 실패 · 저장된 원본을 확인하세요.';el('reviewOverlay').replaceChildren();};
el('slot').addEventListener('input',()=>sync());
el('reviewMock').onchange=()=>{mock=el('reviewMock').checked;el('reviewMockMessage').textContent=mock?'모든 분석·부분 재촬영은 가상입니다. 실제 촬영·전송·종료 요청 없음.':'';sync();};
el('applyReviewFixture').onclick=()=>{
 if(!mock||!root||busy)return;
 model.analysis.status=el('reviewFixture').value;
 model.analysis.requests=model.analysis.status==='recapture'?[{location:'왼쪽 중앙',book_count:2,region:{x:.16,y:.17,width:.25,height:.62}},{location:'오른쪽 중앙',book_count:1,region:{x:.61,y:.25,width:.22,height:.54}}].map(r=>({...r,request_id:'UI-REQUEST-'+crypto.randomUUID(),source_image_id:root.image_id,coordinate_space:'normalized_first_image',state:'open'})):[];
 save();render();
};
el('partialCapture').onclick=()=>{
 if(!mock&&live.enabled){actualPartial();return;}
 if(el('partialCapture').disabled)return;
 const request=outstanding()[0],previous=model.current_image_id,imageId='IMG-ui-'+crypto.randomUUID().replaceAll('-','');
 model.captures.push({image_id:imageId,initial_image_id:root.image_id,previous_image_id:previous,recapture_request_id:request.request_id,round:model.captures.length+1,source:'ui_simulation',region:clone(request.region),created_at:new Date().toISOString()});
 model.current_image_id=imageId;request.state='captured';request.capture_image_id=imageId;
 if(!outstanding().length)model.analysis.status='analyzing';
 save();el('reviewMockMessage').textContent='가상 부분 재촬영 ID 생성 완료 · 실제 카메라/서버는 호출하지 않았습니다.';render();
};
el('previewComplete').onclick=()=>{el('reviewMockMessage').textContent='가상 기준 정상 종료 가능 · 실제 세션 종료 요청은 보내지 않았습니다.';};

const positions={LEFT:'왼쪽',CENTER_LEFT:'중앙 왼쪽',CENTER:'중앙',CENTER_RIGHT:'중앙 오른쪽',RIGHT:'오른쪽',FULL:'전체 서가'};
const reasons={LOW_IDENTIFICATION_SCORE:'낮은 식별 점수',INSUFFICIENT_IDENTIFICATION_EVIDENCE:'식별 근거 부족',AMBIGUOUS_CANDIDATES:'도서 후보 간 모호성',UNIDENTIFIED:'도서 식별 실패',MISSING_SCORE:'식별 점수 없음',MISSING_CANDIDATE_GAP:'후보 점수 차이 없음',SEGMENTATION_REVIEW:'도서 영역 분할 검토 필요',FULL_IMAGE_REVIEW:'전체 이미지 재검토 필요',ANALYSIS_FAILED:'AI 분석 실패'};
function position(value){return positions[value]||value||'위치 미제공';}
function contextRequests(){return live.requests.filter(r=>r.active&&r.slot_id===el('slot').value.trim()&&r.scan_session_id===active?.id&&actualCaptures().some(j=>j.image_id===r.source_image_id));}
function requestKey(r){return JSON.stringify([r.source_image_id,r.request_id]);}
function currentRequest(){return contextRequests().find(r=>requestKey(r)===selectedRequest)||null;}
function syncFinish(){
 if(!live.enabled)return;
 const incomplete=el('finishStatus').value==='INCOMPLETE';
 el('finish').disabled=busy||active?.status!=='IN_PROGRESS'||!sessionConnection.available||sessionUncertain||(!incomplete&&!live.can_finish_capture);
 el('finish').textContent=incomplete?'작업 중단':'촬영 작업 종료';
 el('finishPolicy').textContent=`세션 전체 미접수 요청 ${live.remaining_requests??0}건 · 촬영 작업: ${live.can_finish_capture?'종료 가능':(live.finish_block_reasons||['확인 중']).join(' · ')} / 최종 검수: 서버 미지원 · 해결 여부 확인 불가. 중단은 INCOMPLETE.`;
}
function renderLive(){
 el('realReviewControls').hidden=false;el('realAnalysisDetails').hidden=false;el('reviewMockControls').hidden=true;
 el('reviewBadge').textContent='실제 AI 응답';el('reviewBadge').dataset.demo='false';
 const captures=actualCaptures(),current=captures.at(-1),image=live.images.find(i=>i.image_id===current?.image_id),requests=contextRequests();
 const options=el('realRescanRequest');options.replaceChildren();
 if(!requests.some(r=>requestKey(r)===selectedRequest))selectedRequest=requests.find(r=>r.capture_state==='NOT_CAPTURED')?requestKey(requests.find(r=>r.capture_state==='NOT_CAPTURED')):requests[0]?requestKey(requests[0]):null;
 for(const r of requests){const option=document.createElement('option');option.value=requestKey(r);option.textContent=`${r.request_id} · ${position(r.position)} · ${r.priority||'우선순위 미제공'} · ${r.capture_state==='CAPTURED'?'촬영됨':'미촬영'}`;options.append(option);}
 if(!requests.length){const option=document.createElement('option');option.textContent='확인된 재촬영 요청 없음';option.value='';options.append(option);}
 options.value=selectedRequest||'';
 const selected=currentRequest(),status=image?.ocr_status;
 const label={PENDING:'AI 분석 대기 중',PROCESSING:'AI 분석 중',DONE:'AI 분석 완료',FAILED:'AI 분석 실패'};
 let tone={PENDING:'waiting',PROCESSING:'analyzing',DONE:'done',FAILED:'failed'}[status]||'waiting';
 let text=label[status]||(current?.state==='uploaded'?'분석 조회 준비':'이미지 접수 대기');
 if(status==='DONE'&&requests.some(r=>r.capture_state==='NOT_CAPTURED')){tone='recapture';text+=' · 재촬영 필요';}
 if(image&&image.connection!=='ok')text+=' · 연결 확인 중';
 el('reviewState').dataset.state=tone;el('reviewStateText').textContent=text;
 const instruction=selected?.instruction||'촬영 안내 미제공';
 const why=selected?([selected.reason,...(selected.reasons||[])].filter(x=>typeof x==='string').filter((v,i,a)=>a.indexOf(v)===i).map(x=>reasons[x]||x).join(' · ')||'촬영 사유 미제공'):'';
 let note=selected?`${instruction} / 사유: ${why} / 우선순위: ${selected.priority||'미제공'}`:status==='FAILED'?`분석 실패: ${image.ocr_error||'상세 원인 미제공'} · 새 촬영 또는 담당자 확인이 필요합니다.`:'이미지별 분석 결과입니다. 최종 검수/해결 여부는 아직 서버에서 지원하지 않습니다.';
 if(selected&&selected.source_image_id!==root?.image_id)note+=' / 재촬영 이미지 기준 좌표: 최초 원본으로 환산할 수 없어 박스를 겹쳐 그리지 않습니다.';
 if(image?.error)note+=` / ${image.error.message}${image.error.http_status?' HTTP '+image.error.http_status:''}${image.error.detail?' · '+image.error.detail:''}`;
 if(image?.warnings?.length)note+=' / '+image.warnings.join(' · ');
 el('reviewNote').textContent=note;el('reviewNote').title=note;
 el('reviewInstruction').textContent=selected?.instruction||(status==='FAILED'?'AI 분석 실패 · 아래 오류를 확인하세요.':'재촬영 안내 대기');
 el('selectedTargetSummary').textContent=selected?`${position(selected.position)} · ${selected.target_book_count!=null?selected.target_book_count+'권':'권수 미제공'}`:'선택된 재촬영 대상 없음';
 const error=status==='FAILED'?(image.ocr_error||'상세 원인 미제공'):image?.error?[image.error.message,image.error.http_status?'HTTP '+image.error.http_status:'',image.error.detail].filter(Boolean).join(' · '):'';
 el('reviewError').textContent=error;el('reviewError').hidden=!error;
 const uniqueRequests=[...new Map(requests.map(r=>[requestKey(r),r])).values()];
 const total=uniqueRequests.length,done=uniqueRequests.filter(r=>r.capture_state==='CAPTURED'&&r.upload_state==='ACCEPTED').length;
 const analyzed=uniqueRequests.filter(r=>r.capture_state==='CAPTURED'&&r.upload_state==='ACCEPTED'&&r.analysis_state==='DONE').length;
 el('recaptureProgressText').textContent=`재촬영 ${done}/${total}건 촬영·접수 완료, 남은 요청 ${total-done}건`;
 el('recaptureProgress').max=total||1;el('recaptureProgress').value=done;
 el('recaptureProgress').setAttribute('aria-valuetext',el('recaptureProgressText').textContent);
 el('recaptureAnalysisText').textContent=`남은 촬영 ${uniqueRequests.filter(r=>r.capture_state!=='CAPTURED').length}건 · 촬영 후 미접수 ${uniqueRequests.filter(r=>r.capture_state==='CAPTURED'&&r.upload_state!=='ACCEPTED').length}건 · AI 재분석 완료 ${analyzed}건 / 식별 문제 해결·최종 검수: 서버 미지원`;
 el('targetLocation').textContent=selected?position(selected.position):'—';el('targetLocation').title=selected?position(selected.position):'';
 el('targetBooks').textContent=selected?.target_book_count!=null?selected.target_book_count+'권':'미제공';
 el('remainingRequests').textContent=requests.filter(r=>r.upload_state!=='ACCEPTED').length+'건';el('totalRequests').textContent='전체 '+requests.length+'건';
 el('reviewTargets').replaceChildren();
 for(const r of requests){const li=document.createElement('li');li.textContent=`${r.request_id} · ${position(r.position)} · ${r.capture_state==='CAPTURED'?'촬영됨':'미촬영'} / ${r.upload_state==='ACCEPTED'?'접수됨':'미접수'} / ${r.analysis_state==='DONE'?'분석 완료':'분석 대기·실패'} / 해결 확인 불가`;el('reviewTargets').append(li);}
 el('captureRound').textContent=current?`${captures.length}차`:'—';el('roundSource').textContent=current?.review_link?'부분 재촬영 · 같은 사진 재전송은 차수 유지':'일반 촬영 · 새 묶음 1차';
 el('reviewLineage').replaceChildren();
 for(const [name,value] of [['최초 이미지 ID',root?.image_id],['현재 이미지 ID',current?.image_id],['이전 이미지 ID',current?.review_link?.previous_image_id],['요청 기준 이미지 ID',current?.review_link?.source_image_id],['재촬영 요청 ID',current?.review_link?.request_id]]){const dt=document.createElement('dt'),dd=document.createElement('dd');dt.textContent=name;dd.textContent=value||'—';el('reviewLineage').append(dt,dd);}
 el('analysisResult').textContent=image?.analysis?.result?JSON.stringify(image.analysis.result,null,2):'서버 분석 결과 대기';
 el('analysisElapsed').dataset.start=image?.received_at||'';el('analysisElapsed').dataset.end=image?.finished_at||'';updateElapsed();
 overlay();controls();syncFinish();window.LibroResults?.sync();
}
function updateElapsed(){
 if(mock||!live.enabled){el('analysisElapsed').textContent='';return;}
 const clock=el('analysisElapsed'),start=Date.parse(clock.dataset.start),end=clock.dataset.end?Date.parse(clock.dataset.end):Date.now();
 clock.textContent=Number.isFinite(start)&&Number.isFinite(end)?'접수 후 결과 관측 경과 '+Math.max(0,Math.floor((end-start)/1000))+'초 · 진행률 미제공':'';
}
async function pollLive(){
 if(reviewPolling)return;
 const sid=active?.id;if(sid&&active.status!=='IN_PROGRESS'){reviewController?.abort();return;}if(!sid){live={enabled:false,images:[],requests:[]};liveReady=false;return;}
 reviewPolling=true;const controller=new AbortController();reviewController=controller;const timer=setTimeout(()=>controller.abort(),3500);
 try{
  const response=await fetch('/review-state?'+new URLSearchParams({session_id:sid}),{cache:'no-store',signal:controller.signal});if(!response.ok)throw Error('AI 상태 조회 HTTP '+response.status);
  const result=await response.json();if(active?.id!==sid)return;
  if(!Array.isArray(result.images)||!Array.isArray(result.requests))throw Error('AI 로컬 상태 형식 확인 불가');
  live=result;liveReady=true;render();
 }catch(e){if(active?.id===sid&&live.enabled){live.can_finish_capture=false;live.finish_block_reasons=['HW 연결 재확인 중'];el('reviewBadge').textContent='AI 상태 연결 확인 불가';syncFinish();}}
 finally{clearTimeout(timer);reviewPolling=false;if(reviewController===controller)reviewController=null;}
}
async function actualPartial(){
 const req=currentRequest();if(!req||el('partialCapture').disabled)return;
 unlockAudio();setBusy(true);pending='IMG-'+crypto.randomUUID().replaceAll('-','');localStorage.setItem('camera-upload-openapi-pending',pending);
 phase('capturePhase','부분 촬영 중');phase('savePhase','저장 대기');phase('sendPhase','전송 중 · 응답 대기','sending');message('새 이미지로 부분 재촬영 및 전송 중…');
 livePoll=setInterval(()=>refreshJobs().catch(()=>{}),400);
 try{const job=await request('/recapture',{...captureOptions(),image_id:pending,scan_session_id:active.id,slot_id:el('slot').value.trim(),source_image_id:req.source_image_id,request_id:req.request_id});show(job);await refreshJobs();await pollLive();}
 catch(e){message('부분 재촬영 요청 확인 실패: '+e.message+' · 보존된 사진을 같은 ID로 재전송하세요.');phase('sendPhase','접수 미확인','error');}
 finally{clearInterval(livePoll);livePoll=null;setBusy(false);}
}
el('realRescanRequest').onchange=()=>{selectedRequest=el('realRescanRequest').value;render();};
el('analysisRefresh').onclick=async()=>{try{await request('/review-refresh',{});await pollLive();}catch(e){el('reviewNote').textContent='AI 상태 재확인 실패: '+e.message;}};
el('finishStatus').addEventListener('change',syncFinish);
const reviewTimer=setInterval(pollLive,3000),elapsedTimer=setInterval(updateElapsed,1000);
window.addEventListener('online',pollLive);
window.addEventListener('pagehide',()=>{clearInterval(reviewTimer);clearInterval(elapsedTimer);reviewController?.abort();});
window.LibroReview={prepareNew,captures:()=>clone(actualCaptures()),refresh:pollLive,sync,syncControls:()=>{if(liveReady&&live.session_id!==active?.id){live={enabled:false,images:[],requests:[]};reviewController?.abort();pollLive();}sync();},liveSnapshot:()=>clone(live),snapshot:()=>({mock,root_image_id:root?.image_id||null,model:model?clone(model):null}),validRegion};
sync(window.libroReviewJobs||[]);pollLive();
})();
