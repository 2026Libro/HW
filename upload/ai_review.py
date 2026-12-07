"""Persistent HW-only analysis/rescan tracking. No inferred resolution or final review."""
from datetime import datetime
import copy
import json
import math
import os
import shutil
from pathlib import Path
from threading import Event, RLock, Thread
import time

from .client import Client, UploadError


def now():
    return datetime.now().astimezone().isoformat()


def server_timing(data, observed_at):
    """Use documented backend timestamps only; exclude missing/invalid clocks."""
    result = {}
    elapsed = data.get('analysis_elapsed_seconds')
    if isinstance(elapsed, (float, int)) and not isinstance(elapsed, bool) and math.isfinite(elapsed) and elapsed >= 0:
        result.update(analysis_seconds=float(elapsed), analysis_time_source='backend analysis_elapsed_seconds')
    try:
        completed = datetime.fromisoformat(data['ocr_completed_at'].replace('Z','+00:00'))
        observed = datetime.fromisoformat(observed_at)
        if completed.utcoffset() is None or observed.utcoffset() is None:
            return result
        delay = (observed-completed).total_seconds()
        if delay >= 0:
            result['result_detection_delay_seconds'] = delay
        else:
            result['clock_warning'] = 'Backend completion is later than local observation'
        started_value = data.get('analysis_started_at')
        if 'analysis_seconds' not in result and started_value:
            started = datetime.fromisoformat(started_value.replace('Z','+00:00'))
            duration = (completed-started).total_seconds()
            if started.utcoffset() is not None and duration >= 0:
                result.update(analysis_seconds=duration, analysis_time_source='backend timestamp difference')
    except (KeyError, ValueError, TypeError, AttributeError):
        pass
    return result


def bbox(value):
    if (not isinstance(value, list) or len(value) != 4
            or any(isinstance(v, bool) or not isinstance(v, (float, int)) or not math.isfinite(v) for v in value)):
        return None
    x, y, w, h = value
    # Account only for documented six-decimal rounding, never arbitrary clipping.
    if min(x, y) < 0 or min(w, h) <= 0 or x+w > 1.000002 or y+h > 1.000002:
        return None
    return dict(x=x, y=y, width=min(w, 1-x), height=min(h, 1-y))


def count(value):
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def capture_root(job, records):
    """Follow source lineage, including old records with a slot-wide initial ID."""
    current=job;seen=set()
    while current['image_id'] not in seen:
        seen.add(current['image_id'])
        source=(current.get('review_link') or {}).get('source_image_id')
        if not source:return current['image_id']
        parent=next((j for j in records if j['image_id']==source and j.get('scan_session_id')==job.get('scan_session_id') and j.get('slot_id')==job.get('slot_id')),None)
        if parent is None:break
        current=parent
    return (job.get('review_link') or {}).get('initial_image_id') or job['image_id']


class Review:
    def __init__(self, jobs, enabled=True, interval=3, latest_only=False):
        self.jobs, self.enabled, self.interval = jobs, enabled, interval
        self.latest_only=latest_only
        self.lock = RLock()
        self.stop = Event()
        self.thread = None
        self.file = jobs.session_file.parent / 'ai-review-state.json'
        self.state = dict(version=1, images={}, requests={})
        self.recovery_error = None
        if self.file.exists():
            try:
                value = json.loads(self.file.read_text())
                if value.get('version') != 1 or not isinstance(value.get('images'), dict) or not isinstance(value.get('requests'), dict):
                    raise ValueError('Unknown persisted state')
                self.state = value
                for row in self.state['images'].values():
                    if self.latest_only and row['image_id']!=self._current_image(row['scan_session_id']):
                        if row.get('analysis') and row.get('ocr_status') in ('DONE','FAILED') and (row.get('plan_valid') or row.get('ocr_status')=='FAILED'):
                            row['connection']='ok';row['historical']=True
                    else:row['connection']='checking'
            except (ValueError, OSError):
                self.recovery_error = 'AI 기록 읽기 실패 · 기존 파일을 보존하고 응답을 다시 확인합니다.'
        c = jobs.client
        self.client = Client(c.origin.geturl(), c.key, c.ledger, timeout=2, retries=0, allow_remote=True)
        self.due = {}
        self.poll_lock = RLock()

    def start(self):
        if self.enabled:
            self.thread = Thread(target=self._run, name='ai-analysis-poller', daemon=True)
            self.thread.start()
        return self

    def close(self):
        self.stop.set()
        if self.thread:
            self.thread.join(timeout=6)

    def _safe(self, value, depth=0):
        if depth > 8:
            return None
        if isinstance(value, str):
            return self.client.safe_detail(value)
        if isinstance(value, dict):
            return {str(k)[:100]: ('[REDACTED]' if any(t in str(k).lower() for t in ('api_key','api-key','token','authorization')) else self._safe(v, depth+1)) for k,v in list(value.items())[:100]}
        if isinstance(value, list):
            return [self._safe(v,depth+1) for v in value[:500]]
        if isinstance(value,float) and not math.isfinite(value):return None
        return value if value is None or isinstance(value,(bool,int,float)) else None

    def _save(self):
        self.file.parent.mkdir(exist_ok=True)
        if self.recovery_error and self.file.exists():
            backup=self.file.with_name(self.file.name+'.recovery-'+str(time.time_ns()))
            shutil.copy2(self.file,backup)
        temporary = self.file.with_suffix('.tmp')
        with temporary.open('w') as handle:
            json.dump(self.state, handle, ensure_ascii=False)
            handle.flush(); os.fsync(handle.fileno())
        temporary.replace(self.file)
        self.recovery_error = None

    def _records(self):
        # Lock order: jobs -> review only. Never hold review.lock while acquiring jobs.lock.
        if not self.jobs.lock.acquire(timeout=.1):
            return None, []
        try:
            session = copy.deepcopy(self.jobs.session)
            records = self.jobs.records()
        finally:
            self.jobs.lock.release()
        return session, records

    def _sync(self, records):
        changed = False
        for job in records:
            if job.get('state') != 'uploaded' or job.get('http_status') not in (200,202):
                continue
            image_id = job['backend_image']['id']
            if image_id not in self.state['images']:
                self.state['images'][image_id] = dict(image_id=image_id, scan_session_id=job['scan_session_id'], slot_id=job['slot_id'],
                    received_at=job.get('transferred_at') or now(), ocr_status=None, connection='checking', analysis=None,
                    plan_checked=False, plan_valid=False, error=None, failures=0)
                changed = True
        if changed:
            self._save()

    @staticmethod
    def key(source, request):
        return json.dumps([source,request],ensure_ascii=False,separators=(',',':'))

    def _plan(self, data, image):
        plan = data.get('rescan')
        warnings = []
        if data.get('ocr_status') != 'DONE' or not isinstance(plan, dict):
            return False, ['재촬영 계획이 아직 확인되지 않았습니다.']
        source = plan.get('source_image_id', image['image_id'])
        if 'source_image_id' not in plan:warnings.append('source_image_id 미제공 · 검증된 응답 image_id에만 연결합니다.')
        if source != image['image_id']:
            return False, ['재촬영 계획의 source_image_id 불일치 · 좌표를 적용하지 않았습니다.']
        requests = plan.get('requests')
        if not isinstance(requests,list) or not isinstance(plan.get('required'),bool):
            return False, ['알 수 없는 재촬영 계획 형식 · 임의로 요청 없음으로 처리하지 않습니다.']
        if plan.get('version') != 'rescan-planner-v2':
            warnings.append('이전/미확인 계획 버전 · 확인 가능한 필드만 표시합니다.')
        valid = not ((plan['required'] and not requests) or (not plan['required'] and requests))
        if count(plan.get('request_count')) is not None and plan['request_count'] != len(requests):
            valid=False;warnings.append('전체 요청 수와 응답 목록 불일치 · 계획 재확인 필요')
        seen = set()
        for request in requests:
            if not isinstance(request,dict):
                valid=False;warnings.append('잘못된 요청 항목');continue
            request_id=request.get('request_id')
            if not isinstance(request_id,str) or not request_id.strip() or len(request_id)>256 or request_id in seen:
                valid=False;warnings.append('누락/중복 요청 ID · 해당 요청은 촬영할 수 없습니다.');continue
            seen.add(request_id)
            region=bbox(request.get('normalized_bbox'))
            if region is None:
                warnings.append('일부 좌표 누락/범위 오류 · 해당 빨간 박스는 표시하지 않습니다.')
            key=self.key(source,request_id)
            prior=self.state['requests'].get(key,{})
            self.state['requests'][key]=dict(source_image_id=source,request_id=request_id,
                scan_session_id=image['scan_session_id'],slot_id=image['slot_id'],active=True,
                region=region,position=self._safe(request.get('position')),target_book_count=count(request.get('target_book_count')),
                priority=self._safe(request.get('priority')),reason=self._safe(request.get('reason')),
                reasons=self._safe(request.get('reasons')) if isinstance(request.get('reasons'),list) else [],
                instruction=self._safe(request.get('instruction')),resolved=None,resolution_state='UNSUPPORTED',
                first_seen=prior.get('first_seen',now()))
        # Keep all prior records, including completed capture bindings. Do not infer resolution.
        if valid:
            for request in self.state['requests'].values():
                if request['source_image_id']==source and request['request_id'] not in seen:
                    request['active']=False
        image.update(plan_checked=True,plan_valid=valid,plan_required=plan['required'],plan_version=self._safe(plan.get('version')),
            server_request_count=count(plan.get('request_count')),server_target_book_count=count(plan.get('target_book_count')),
            coverage_verified=plan.get('coverage_verified') if isinstance(plan.get('coverage_verified'),bool) else None,warnings=warnings)
        return valid,warnings

    def _current_image(self, sid):
        records=[j for j in self.jobs.records() if j.get('scan_session_id')==sid and j.get('state') in ('pending','failed','uploaded')]
        return max(records,key=lambda j:(j.get('saved_at') or j.get('captured_at',''),j['image_id']))['image_id'] if records else None

    def _superseded(self,sid,image_id):
        return self.latest_only and self._current_image(sid)!=image_id

    def poll_once(self):
        # The background poller and diagnostic/manual callers must not overlap.
        if not self.poll_lock.acquire(blocking=False):
            return
        try:
            self._poll_once()
        finally:
            self.poll_lock.release()

    def _poll_once(self):
        session,records=self._records()
        if session is None:
            return
        current=session.get('session') or {}
        if current.get('status')!='IN_PROGRESS' or session.get('uncertain') or session.get('finish_uncertain'):
            return
        sid=current['id']
        with self.lock:
            self._sync(records)
            work=[copy.deepcopy(row) for row in self.state['images'].values() if row['scan_session_id']==sid]
        for image in work:
            if self._superseded(sid,image['image_id']):continue
            if self.stop.is_set() or (self.jobs.session.get('session') or {}).get('id')!=sid or (self.jobs.session.get('session') or {}).get('status')!='IN_PROGRESS' or self.jobs.session.get('finish_uncertain'):
                return
            image_id=image['image_id']
            if time.monotonic()<self.due.get(image_id,0):
                continue
            if image.get('connection')=='ok' and (image.get('ocr_status')=='FAILED' or (image.get('ocr_status')=='DONE' and image.get('plan_valid'))):
                continue
            target='/scan-images/'+image_id+'/analysis'
            try:
                query_started=time.monotonic()
                # Once analysis completes, retry only the rescan endpoint if it failed.
                cached=image.get('analysis')
                data=cached if cached and image.get('ocr_status')=='DONE' else self.client.get_analysis(image_id,sid,image['slot_id'])
                query_seconds=time.monotonic()-query_started
                with self.lock:
                    current=self.jobs.session.get('session') or {}
                    if self._superseded(sid,image_id) or current.get('id')!=sid or current.get('status')!='IN_PROGRESS' or self.jobs.session.get('finish_uncertain'):return
                    row=self.state['images'][image_id]
                    timing=row.setdefault('timing', dict(analysis_seconds=None, result_detection_delay_seconds=None))
                    if data is not cached:
                        timing['last_query_seconds']=query_seconds
                        timing['query_count']=timing.get('query_count',0)+1
                    if data['ocr_status'] in ('DONE','FAILED'):
                        timing.setdefault('first_terminal_observed_at',now())
                        timing.update(server_timing(data,timing['first_terminal_observed_at']))
                        try:
                            timing['receipt_to_terminal_observed_seconds']=max(0,(datetime.fromisoformat(timing['first_terminal_observed_at'])-datetime.fromisoformat(row['received_at'])).total_seconds())
                        except (ValueError,TypeError):
                            pass
                    row.update(ocr_status=data['ocr_status'],ocr_error=self._safe(data.get('ocr_error')),analysis=self._safe(data),checked_at=now())
                    if data['ocr_status'] in ('DONE','FAILED'):row.setdefault('finished_at',now())
                    self._save()
                plan=None
                if data['ocr_status']=='DONE':
                    target='/scan-images/'+image_id+'/rescan'
                    plan=self.client.get_rescan(image_id,sid,image['slot_id'])
                with self.lock:
                    # Late network replies never mutate the newly selected/ended session.
                    current=self.jobs.session.get('session') or {}
                    if self._superseded(sid,image_id) or current.get('id')!=sid or current.get('status')!='IN_PROGRESS' or self.jobs.session.get('finish_uncertain'):
                        return
                    row=self.state['images'][image_id]
                    row.update(ocr_status=data['ocr_status'],ocr_error=self._safe(data.get('ocr_error')),
                        analysis=self._safe(data),connection='ok',error=None,failures=0,checked_at=now())
                    if data['ocr_status'] in ('DONE','FAILED'):
                        row.setdefault('finished_at',now())
                    if plan is not None:
                        valid,warnings=self._plan(plan,row)
                        if not valid:
                            row.update(connection='unknown',error=dict(message='재촬영 계획 확인 불가',http_status=200),warnings=warnings)
                    self._save()
                self.due[image_id]=time.monotonic()+self.interval
            except (UploadError,OSError,ValueError,KeyError,TypeError) as error:
                with self.lock:
                    current=self.jobs.session.get('session') or {}
                    if self._superseded(sid,image_id) or current.get('id')!=sid or current.get('status')!='IN_PROGRESS':return
                    row=self.state['images'][image_id];failures=row.get('failures',0)+1
                    row.update(connection='unknown',failures=failures,checked_at=now(),error=dict(
                        message='AI 응답 확인 실패 · 재연결 중',http_status=getattr(error,'http_status',None),
                        detail=self.client.safe_detail(getattr(error,'detail',None) or str(error)),
                        method='GET',url=self.client.origin.geturl().rstrip('/')+target))
                    self._save()
                self.due[image_id]=time.monotonic()+min(self.interval*2**min(failures-1,4),30)

    def _run(self):
        while not self.stop.is_set():
            try:
                self.poll_once()
            except Exception:
                # No response bodies or secrets in exception logs; preserve camera/server lifetime.
                self.recovery_error='AI 로컬 기록 처리 오류 · 원본 사진 보존 · 자동 재확인 중'
            self.stop.wait(.2)

    def refresh(self):
        with self.lock:
            for row in self.state['images'].values():
                if self._superseded(row['scan_session_id'],row['image_id']):continue
                row['connection']='checking'
                row['plan_valid']=False
                row['analysis']=None
            self.due.clear()

    def snapshot(self, session_id, slot_id=None):
        records=self.jobs.records()  # Atomic job writes; no camera or network locks.
        with self.lock:
            images=[copy.deepcopy(r) for r in self.state['images'].values() if r['scan_session_id']==session_id and (slot_id is None or r['slot_id']==slot_id)]
            requests=[]
            for req in self.state['requests'].values():
                if req['scan_session_id']!=session_id or (slot_id is not None and req['slot_id']!=slot_id):continue
                row=copy.deepcopy(req)
                captures=[j for j in records if j.get('state')!='quality_blocked' and j.get('review_link',{}).get('source_image_id')==req['source_image_id'] and j.get('review_link',{}).get('request_id')==req['request_id']]
                row['capture_image_ids']=[j['image_id'] for j in captures]
                row['capture_state']='CAPTURED' if captures else 'NOT_CAPTURED'
                row['upload_state']='ACCEPTED' if any(j['state']=='uploaded' for j in captures) else ('FAILED_OR_PENDING' if captures else 'NOT_SENT')
                row['analysis_states']={j['image_id']:self.state['images'].get(j['image_id'],{}).get('ocr_status') for j in captures}
                row['analysis_state']='DONE' if captures and all(v=='DONE' for v in row['analysis_states'].values()) else 'WAITING_OR_FAILED'
                requests.append(row)
            active=[r for r in requests if r.get('active')]
            relevant=[j for j in records if j.get('scan_session_id')==session_id and (slot_id is None or j.get('slot_id')==slot_id) and j['state']!='saved']
            accepted=[j for j in relevant if j['state']=='uploaded']
            blocked=[]
            if any(j['state'] in ('pending','failed') for j in relevant):blocked.append('미접수 사진 있음')
            if len(images)<len(accepted) or any(r.get('connection')!='ok' or r.get('ocr_status')!='DONE' or not r.get('plan_valid') for r in images):blocked.append('분석/재촬영 계획 확인 중 또는 분석 실패')
            remaining=sum(r['upload_state']!='ACCEPTED' for r in active)
            if remaining:blocked.append('남은 재촬영 요청 있음')
            # Backend finish means photography ended; OCR can complete afterwards.
            # Preserve the stricter existing standalone AI-test workflow only there.
            finish_requires_analysis = bool(getattr(self.jobs.client, 'demo_mode', False))
            finish_blocked = blocked if finish_requires_analysis else (['미접수 사진 있음'] if any(j['state'] in ('pending','failed') for j in relevant) else [])
            return dict(session_id=session_id,enabled=self.enabled,images=images,requests=requests,remaining_requests=remaining,
                remaining_capture_requests=sum(r['capture_state']=='NOT_CAPTURED' for r in active),
                unresolved_requests=len(requests),final_review_supported=False,final_review_status='UNSUPPORTED',
                can_finish_capture=not finish_blocked,finish_block_reasons=finish_blocked,
                finish_requires_analysis=finish_requires_analysis,recovery_error=self.recovery_error)

    def guard_finish(self, session_id):
        if self.enabled:
            state=self.snapshot(session_id)
            if not state['can_finish_capture']:
                raise ValueError('AI_CAPTURE_WORK_PENDING: '+', '.join(state['finish_block_reasons']))

    def capture_link(self, records, data, source_id, request_id):
        """Called under Jobs.lock before taking a NEW photograph. Not part of the wire API."""
        with self.lock:
            req=self.state['requests'].get(self.key(source_id,request_id))
            if not req or not req.get('active'):
                raise ValueError('Rescan request not confirmed')
            confirmed=self.state['images'].get(source_id,{})
            if not confirmed.get('plan_valid') or confirmed.get('connection')!='ok':
                raise ValueError('Rescan source plan not confirmed')
            if req['scan_session_id']!=data['scan_session_id'] or req['slot_id']!=data['slot_id']:
                raise ValueError('Request context mismatch')
            existing=[j for j in records if j.get('state')!='quality_blocked' and j.get('review_link',{}).get('source_image_id')==source_id and j.get('review_link',{}).get('request_id')==request_id]
            if any(j['image_id']!=data['image_id'] for j in existing):
                raise ValueError('Photo already captured; retry its original ID')
            source=next((j for j in records if j['image_id']==source_id and j['state']=='uploaded'),None)
            if source is None:raise ValueError('Source image not accepted')
            root_id=capture_root(source,records)
            prior=sorted([j for j in records if j.get('scan_session_id')==data['scan_session_id'] and j.get('slot_id')==data['slot_id'] and capture_root(j,records)==root_id],key=lambda j:j.get('saved_at',j['captured_at']))
            return dict(initial_image_id=root_id,
                previous_image_id=prior[-1]['image_id'],source_image_id=source_id,request_id=request_id,capture_round=len(prior)+1)
