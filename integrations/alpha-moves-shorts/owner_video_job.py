#!/usr/bin/env python3
"""One native Alpha Moves video intake. No scheduler, vendor edits or publication.
Single source: verify creator ownership, archive to signed R2, upload exact R2 bytes to
OpenShorts, store a durable job receipt for safe n8n dispatch and retries.
"""
import argparse,fcntl,importlib.util,json,os,re,sys,time,urllib.error,sqlite3
from pathlib import Path
from datetime import datetime,timezone
import requests

def mod(alias,path):
 spec=importlib.util.spec_from_file_location(alias,path);x=importlib.util.module_from_spec(spec);spec.loader.exec_module(x);return x
imp=mod('own_media_importer','/home/n8n-dl/bin/youtube_r2_ingest.py')
transfer=mod('r2_owned_transfer','/home/n8n-dl/bin/r2_to_openshorts.py')
ROOT=Path('/home/n8n-dl/.alpha-moves-r2/media-receipts')
HOST='https://api.openshorts.miloszspyrka.pl'
MIN_SOURCE_SECONDS=420
UUID=re.compile(r'^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$')

def utc():return datetime.now(timezone.utc).isoformat()
def atomic(path,obj):
 tmp=path.with_name(path.name+'.new-'+str(os.getpid()));fd=os.open(tmp,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
 try:
  with os.fdopen(fd,'w') as f:json.dump(obj,f,ensure_ascii=False,indent=2);f.flush();os.fsync(f.fileno())
  os.replace(tmp,path)
 finally:tmp.unlink(missing_ok=True)
def get_job(job):
 if not UUID.fullmatch(job):raise ValueError('Job id malformed')
 r=requests.get(HOST+'/api/status/'+job,timeout=(8,20));r.raise_for_status();s=r.json()
 if s.get('status') not in ('queued','processing','completed','done','failed','error','cancelled'):
  raise ValueError('OpenShorts unknown job status; do not duplicate')
 return s

def ready(video,record,r2,layout):
 return {'status':'already_dispatched' if record.get('delivered_at') else 'ready_for_dispatch' if get_job(record['job_id'])['status'] in ('completed','done') else 'pending_processing',
   'video_id':video,'source_url':'https://www.youtube.com/watch?v='+video,
   'confirm_rights':True,'input_source':'alpha_moves_verified_channel_r2',
   'source_layout':record.get('layout',layout),'archive_sha256':r2['sha256'],
   'sizeBytes':r2['size'],'archive_r2_key':'youtube/originals/'+imp.CHANNEL+'/'+video+'.mp4',
   'existing_job_id':record['job_id'],'delivery_id':'alpha-moves-'+video+'-'+r2['sha256'][:16],
   'published':False}

def access_hold(video, duration=None, error=None):
 """Report a blocked owned source without claiming successful delivery.

 Only the YouTube login challenge is held; unrelated errors fail closed.
 A one-hour cooldown prevents repeated anti-bot calls from the 5m RSS poll.
 """
 hold=ROOT/'access-blocked'/ (video+'.json')
 if error is not None:
  why=str(error)
  if 'Sign in to confirm' not in why:
   raise error
  hold.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
  prev=json.loads(hold.read_text()) if hold.is_file() else {}
  atomic(hold,{'video_id':video,'durationSeconds':duration,'reason':'YOUTUBE_LOGIN_REQUIRED',
               'first_seen':prev.get('first_seen',utc()),'last_seen':utc(),
               'retry_after_epoch':time.time()+3600,'published':False})
 if not hold.is_file():return None
 rec=json.loads(hold.read_text())
 if rec.get('video_id')!=video:raise ValueError('Blocked-source receipt identity mismatch')
 if time.time()>float(rec.get('retry_after_epoch',0)):return None
 return {'status':'source_access_blocked','video_id':video,
         'durationSeconds':duration or rec.get('durationSeconds'),
         'reason':'YOUTUBE_LOGIN_REQUIRED','retry_after_epoch':rec['retry_after_epoch'],
         'published':False}

def verify_official_feed(video):
 path='/srv/alpha-moves-render/v1/releases/20261210-source-intake-v73/source_preflight_v73.py'
 spec=importlib.util.spec_from_file_location('alpha_source_preflight_v73',path)
 module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
 feed=requests.get(module.FEED,timeout=16);feed.raise_for_status()
 return module.official_feed(video,feed.content)

def ensure(video,layout):
 if not imp.VIDEO_RE.fullmatch(video):raise ValueError('Bad video id')
 if layout not in ('chart','webinar'):raise ValueError('Explicit chart or webinar layout is required')
 ROOT.mkdir(mode=0o700,parents=True,exist_ok=True)
 path=ROOT/(video+'.json')
 with (ROOT/(video+'.lock')).open('a') as lock:
  fcntl.flock(lock,fcntl.LOCK_EX)
  # Never re-run YouTube metadata extraction for a source already verified,
  # archived and bound to an immutable OpenShorts job receipt.
  if not path.exists():
   skip_path=ROOT/'skipped'/ (video+'.json')
   if skip_path.is_file():
    skip=json.loads(skip_path.read_text())
    if skip.get('video_id')!=video or skip.get('channel_id')!=imp.CHANNEL:
     raise ValueError('Invalid short-form exclusion receipt')
    if float(skip['durationSeconds'])<MIN_SOURCE_SECONDS:
     return {'status':'ignored_short','video_id':video,'durationSeconds':skip['durationSeconds'],'published':False}
    # Previously excluded 7-10 minute owned videos are now eligible; retain the historical exclusion receipt.
   r2_before=imp.existing(video)
   if r2_before:
    owner=verify_official_feed(video)
    # Historic exclusions contain a measured duration; do not fabricate one.
    if skip_path.is_file():owner['durationSeconds']=float(skip['durationSeconds'])
    else:
     owner=imp.inspect_owned_video(video)
     if owner['channel_id']!=imp.CHANNEL:raise ValueError('R2 source channel ownership mismatch')
   else:
    held=access_hold(video, float(skip['durationSeconds']) if skip_path.is_file() else None)
    if held:return held
    try:owner=imp.inspect_owned_video(video)
    except ValueError as error:
     held=access_hold(video,float(skip['durationSeconds']) if skip_path.is_file() else None,error)
     if held:return held
     raise
   if owner['channel_id']!=imp.CHANNEL:
    raise ValueError('Source channel ownership mismatch')
   # Alpha Moves long-form intake: excludes all Shorts (max 3 min),
   # as well as very short excerpts that are unsuitable for 3-4 clips.
   if owner['durationSeconds']<MIN_SOURCE_SECONDS:
    skip_path.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
    atomic(skip_path,{'video_id':video,'channel_id':imp.CHANNEL,'durationSeconds':owner['durationSeconds'],'excluded_at':utc(),'reason':'under_7_minutes'})
    return {'status':'ignored_short','video_id':video,'durationSeconds':owner['durationSeconds'],'published':False}
  r2=imp.existing(video)
  if not r2:
   try:receipt=imp.ingest(video)
   except ValueError as error:
    held=access_hold(video,float(skip['durationSeconds']) if not path.exists() and skip_path.is_file() else None,error)
    if held:return held
    raise
   if receipt.get('status')!='stored':raise ValueError('Archive not complete: '+str(receipt.get('status')))
   r2=imp.existing(video)
  if not r2 or not re.fullmatch('[a-f0-9]{64}',str(r2.get('sha256',''))):raise ValueError('R2 verified object missing')
  if path.exists():
   record=json.loads(path.read_text())
   if record.get('video_id')!=video or record.get('r2_sha256')!=r2['sha256'] or record.get('r2_size')!=r2['size']:
    raise ValueError('Immutable original source identity mismatch')
   # A durable dispatch acknowledgement is the authoritative deduplication state.
   # OpenShorts is allowed to expire old job status endpoints (HTTP 404); this
   # must NEVER cause failed 5-minute RSS executions or re-uploading a source.
   if record.get('delivered_at'):
    return ready(video,record,r2,layout)
   job=get_job(record['job_id'])
   if job['status'] in ('failed','error','cancelled'):raise ValueError('OpenShorts source job failed; inspect before authorized retry')
   return ready(video,record,r2,layout)
  upload=transfer.transfer(video)
  if upload.get('sha256')!=r2['sha256'] or upload.get('sizeBytes')!=r2['size']:
   raise ValueError('OpenShorts transfer cannot prove byte-identity with R2')
  form={'upload_id':upload['upload_id'],'acknowledged':'true','output_format':'vertical',
        'layouts':'screencast,punch_in','target_clips':'8','clip_min_seconds':'20',
        'clip_max_seconds':'60','force_low_quality':'false','captions':'false','auto_hook':'false'}
  resp=requests.post(HOST+'/api/process',data=form,timeout=(15,100));resp.raise_for_status();data=resp.json()
  jid=str(data.get('job_id',''))
  if not UUID.fullmatch(jid) or data.get('status') not in ('queued','processing','completed'):
   raise ValueError('OpenShorts process returned invalid job receipt')
  record={'video_id':video,'r2_sha256':r2['sha256'],'r2_size':r2['size'],
          'upload_id':upload['upload_id'],'job_id':jid,'layout':layout,
          'created_at':utc(),'delivered_at':None,'published':False}
  atomic(path,record)
  return ready(video,record,r2,layout)

def adopt(video,layout,job,upload):
 # Only restore a job ID independently verified through current OpenShorts status.
 if not UUID.fullmatch(job) or not UUID.fullmatch(upload):raise ValueError('Invalid adoption IDs')
 s=get_job(job)
 if s['status'] in ('error','failed','cancelled'):raise ValueError('Cannot adopt failed job')
 r=imp.existing(video)
 if not r:raise ValueError('R2 source missing')
 ROOT.mkdir(mode=0o700,parents=True,exist_ok=True)
 path=ROOT/(video+'.json')
 with (ROOT/(video+'.lock')).open('a') as lock:
  fcntl.flock(lock,fcntl.LOCK_EX)
  if path.exists():
   existing=json.loads(path.read_text());
   if existing['job_id']!=job or existing['r2_sha256']!=r['sha256']:raise ValueError('Existing receipt conflict')
   return ready(video,existing,r,layout)
  record={'video_id':video,'r2_sha256':r['sha256'],'r2_size':r['size'],
          'upload_id':upload,'job_id':job,'layout':layout,'created_at':utc(),
          'delivered_at':None,'published':False}
  atomic(path,record)
  return ready(video,record,r,layout)

def mark(video,job):
 path=ROOT/(video+'.json')
 with (ROOT/(video+'.lock')).open('a') as lock:
  fcntl.flock(lock,fcntl.LOCK_EX)
  if not path.is_file():raise ValueError('Cannot ack absent source delivery receipt')
  record=json.loads(path.read_text())
  if record['job_id']!=job:raise ValueError('Cannot acknowledge different OpenShorts job')
  if record.get('delivered_at'):
   return {'status':'already_dispatched','job_id':job,'video_id':video}
  record['delivered_at']=utc();atomic(path,record)
  return {'status':'dispatched','video_id':video,'existing_job_id':job}


DELIVERY_DB=Path('/home/n8n-dl/state/shorts_delivery_v61.sqlite')

def inspect_downstream_delivery(video):
 """Independent read-only Discord delivery evidence; dispatch is not delivery."""
 url='https://www.youtube.com/watch?v='+video
 if not DELIVERY_DB.is_file():
  return {'status':'unverified_missing_delivery_db','video_id':video,'delivered':0,'target':None}
 try:
  # Read-only, no schema migration, retry, or mutation of native n8n receipts.
  with sqlite3.connect('file:'+str(DELIVERY_DB)+'?mode=ro',uri=True,timeout=3) as db:
   db.execute('PRAGMA query_only=ON')
   batch=db.execute('SELECT target FROM batches WHERE source=?',(url,)).fetchone()
   if not batch:
    return {'status':'unverified_no_batch','video_id':video,'delivered':0,'target':None}
   target=int(batch[0])
   counts=dict(db.execute('SELECT state, COUNT(*) FROM items WHERE source=? GROUP BY state',(url,)).fetchall())
   delivered=int(counts.get('delivered',0))
   pending=sum(int(counts.get(k,0)) for k in ('planned','draft_pending','draft_created'))
   status='verified_complete' if delivered>=target else 'in_progress' if pending else 'shortfall'
   return {'status':status,'video_id':video,'delivered':delivered,'target':target,'pending':pending,
           'rejected':int(counts.get('rejected',0)),'uncertain':int(counts.get('delivery_uncertain',0))}
 except (sqlite3.Error,OSError,ValueError) as error:
  return {'status':'unverified_receipt_error','video_id':video,'delivered':0,'target':None,
          'reason':type(error).__name__}

def scan_pending():
 """Use existing native n8n hourly trigger; emit only completed original jobs."""
 ROOT.mkdir(mode=0o700,parents=True,exist_ok=True)
 result=[];pending=0;failures=[];already=0;delivery_audit=[]
 for path in sorted(ROOT.glob('*.json')):
  video=path.stem
  if not imp.VIDEO_RE.fullmatch(video):continue
  with (ROOT/(video+'.lock')).open('a') as lock:
   try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
   except BlockingIOError:pending+=1;continue
   try:
    record=json.loads(path.read_text())
    if record.get('video_id')!=video:raise ValueError('Receipt path/video ID mismatch')
    if record.get('delivered_at'):
     already+=1
     delivery_audit.append(inspect_downstream_delivery(video))
     continue
    obj=imp.existing(video)
    if not obj or obj.get('sha256')!=record.get('r2_sha256'):raise ValueError('Immutable original R2 receipt changed or missing')
    state=get_job(str(record.get('job_id','')))
    if state['status'] in ('completed','done'):
     item=ready(video,record,obj,record.get('layout','chart'))
     if item['status']=='ready_for_dispatch':result.append(item)
    elif state['status'] in ('queued','processing'):pending+=1
    else:raise ValueError('Original job failed and needs diagnosed retry')
   except Exception as e:failures.append({'video_id':video,'error':str(e)[:160]})
 return {'status':'scanned','ready':result,'pending_count':pending,'already_dispatched_count':already,
         'already_delivered_count':sum(x['status']=='verified_complete' for x in delivery_audit),
         'verified_delivery_batches':sum(x['status']=='verified_complete' for x in delivery_audit),
         'delivery_audit':delivery_audit,'failures':failures,'published':False}

def retry_quality(video):
 """One bounded candidate-expansion retry from immutable original OpenShorts upload."""
 if not imp.VIDEO_RE.fullmatch(video):raise ValueError('Bad video ID')
 path=ROOT/(video+'.json')
 with (ROOT/(video+'.lock')).open('a') as lock:
  fcntl.flock(lock,fcntl.LOCK_EX)
  if not path.is_file():raise ValueError('Source receipt missing')
  record=json.loads(path.read_text())
  r2=imp.existing(video)
  if not r2 or r2.get('sha256')!=record.get('r2_sha256'):
   raise ValueError('Immutable original R2 receipt changed')
  if int(record.get('quality_retry_generation',0))>=1:
   exhausted=bool(record.get('delivered_at'))
   return {'status':'quality_retry_exhausted' if exhausted else 'quality_retry_already_issued',
           'video_id':video,'job_id':record['job_id'],'published':False}
  try:
   prior=get_job(record['job_id'])
  except requests.HTTPError as error:
   # An expired status endpoint can only be recovered if this exact immutable
   # job was already acknowledged after OpenShorts reported completion.
   if getattr(error.response,'status_code',None)!=404 or not record.get('delivered_at'):
    raise
   prior={'status':'completed','expired_status_recovered':True}
  if prior['status'] not in ('completed','done'):
   raise ValueError('Cannot retry until original OpenShorts job completes')
  # An OpenShorts upload slot is consumed when processing begins; a stale
  # slot returns HTTP 404. Re-transfer the same immutable R2 bytes into a fresh
  # slot, verifying SHA-256 and length before a single bounded retry.
  upload=transfer.transfer(video)
  if upload.get('sha256')!=r2['sha256'] or upload.get('sizeBytes')!=r2['size']:
   raise ValueError('Quality retry source transfer lost immutable R2 byte identity')
  upload_id=str(upload.get('upload_id',''))
  if not UUID.fullmatch(upload_id):raise ValueError('New OpenShorts upload receipt invalid')
  form={'upload_id':upload_id,'acknowledged':'true','output_format':'vertical',
        'layouts':'screencast,punch_in','target_clips':'8','clip_min_seconds':'20',
        'clip_max_seconds':'60','force_low_quality':'false','captions':'false','auto_hook':'false'}
  response=requests.post(HOST+'/api/process',data=form,timeout=(15,100));response.raise_for_status()
  data=response.json();jid=str(data.get('job_id',''))
  if not UUID.fullmatch(jid) or data.get('status') not in ('queued','processing','completed') or jid==record['job_id']:
   raise ValueError('Invalid quality retry job receipt')
  record['previous_job_id']=record['job_id'];record['job_id']=jid
  record['upload_id']=upload_id
  record['delivered_at']=None;record['quality_retry_generation']=1
  record['quality_retry_requested_at']=utc();record['quality_retry_reason']='EDITORIAL_SHORTFALL_BELOW_THREE'
  atomic(path,record)
  return {'status':'quality_retry_queued','video_id':video,'job_id':jid,'previous_job_id':record['previous_job_id'],'published':False}

def requeue_editorial(video):
 """One replay of the SAME completed source job after a diagnosed n8n editorial fault."""
 if not imp.VIDEO_RE.fullmatch(video):raise ValueError('Bad video id')
 path=ROOT/(video+'.json')
 with (ROOT/(video+'.lock')).open('a') as lock:
  fcntl.flock(lock,fcntl.LOCK_EX)
  if not path.is_file():raise ValueError('Source receipt missing')
  record=json.loads(path.read_text())
  if record.get('video_id')!=video:raise ValueError('Receipt identity mismatch')
  if record.get('editorial_retry_generation',0)>=1:
   return {'status':'editorial_retry_already_issued','video_id':video,'job_id':record['job_id'],'published':False}
  if not record.get('delivered_at'):
   return {'status':'editorial_dispatch_still_pending','video_id':video,'job_id':record['job_id'],'published':False}
  r2=imp.existing(video)
  if not r2 or r2.get('sha256')!=record.get('r2_sha256') or r2.get('size')!=record.get('r2_size'):
   raise ValueError('Immutable original R2 receipt changed')
  job=get_job(record['job_id'])
  if job['status'] not in ('completed','done'):raise ValueError('Editorial replay requires completed original OpenShorts job')
  record['editorial_retry_generation']=1
  record['editorial_retry_reason']='EDITORIAL_CODE_SYNTAX_RECOVERED'
  record['editorial_retry_requested_at']=utc()
  record['last_delivered_at']=record.get('delivered_at')
  record['delivered_at']=None
  atomic(path,record)
  return ready(video,record,r2,record.get('layout','chart'))

def replay_editorial_context_v2(video):
 """One single safe re-evaluation after the audited source-window and prompt fix."""
 if not imp.VIDEO_RE.fullmatch(video):raise ValueError('Bad video ID')
 path=ROOT/(video+'.json')
 with (ROOT/(video+'.lock')).open('a') as lock:
  fcntl.flock(lock,fcntl.LOCK_EX)
  if not path.is_file():raise ValueError('Canonical receipt absent')
  record=json.loads(path.read_text())
  if record.get('video_id')!=video:raise ValueError('Source ID mismatch')
  if record.get('editorial_context_v2_replay_at'):
   return {'status':'editorial_context_v2_already_replayed','video_id':video,'job_id':record['job_id'],'published':False}
  if not record.get('delivered_at') or record.get('editorial_retry_generation')!=1:
   raise ValueError('Context v2 replay requires one prior completed editorial retry')
  source=imp.existing(video)
  if not source or source.get('sha256')!=record.get('r2_sha256') or source.get('size')!=record.get('r2_size'):
   raise ValueError('Immutable original R2 receipt changed or missing')
  if get_job(record['job_id'])['status'] not in ('completed','done'):
   raise ValueError('Context v2 replay only accepts already finished source job')
  record['editorial_context_v2_replay_at']=utc()
  record['editorial_context_v2_replay_reason']='SOURCE_COMPLETE_WINDOWS_AND_SAFE_CONTEXT_QA_V2'
  record['editorial_context_v2_previous_delivered_at']=record['delivered_at']
  record['delivered_at']=None
  atomic(path,record)
  return ready(video,record,source,record.get('layout','chart'))

def replay_render_v37(video):
 """One audited recovery of failed header rendering, reusing sealed R2 and completed source job."""
 if not imp.VIDEO_RE.fullmatch(video):raise ValueError('Bad video id')
 path=ROOT/(video+'.json')
 with (ROOT/(video+'.lock')).open('a') as lock:
  fcntl.flock(lock,fcntl.LOCK_EX)
  if not path.is_file():raise ValueError('Canonical receipt absent')
  record=json.loads(path.read_text())
  if record.get('video_id')!=video:raise ValueError('Source id mismatch')
  if record.get('renderer_v37_replay_at'):
   return {'status':'renderer_v37_replay_already_issued','video_id':video,'job_id':record['job_id'],'published':False}
  if not record.get('delivered_at') or not record.get('editorial_context_v2_replay_at'):
   raise ValueError('Renderer v37 repair requires prior diagnosed QA failure and completed dispatch')
  source=imp.existing(video)
  if not source or source.get('sha256')!=record.get('r2_sha256') or source.get('size')!=record.get('r2_size'):
   raise ValueError('Original immutable source identity mismatch')
  if get_job(record['job_id'])['status'] not in ('completed','done'):
   raise ValueError('Original OpenShorts job not completed')
  record['renderer_v37_replay_at']=utc()
  record['renderer_v37_reason']='FFMPEG_PERCENT_LITERAL_HEADER_RENDER_QA_REPAIRED'
  record['renderer_v37_previous_delivered_at']=record.get('delivered_at')
  record['delivered_at']=None
  atomic(path,record)
  return ready(video,record,source,record.get('layout','chart'))

def replay_v36_qa_contract(video):
 """One audited recovery after a verified v36 four-region QA contract correction."""
 if not imp.VIDEO_RE.fullmatch(video):raise ValueError('Bad video ID')
 path=ROOT/(video+'.json')
 with (ROOT/(video+'.lock')).open('a') as lock:
  fcntl.flock(lock,fcntl.LOCK_EX)
  if not path.is_file():raise ValueError('Canonical receipt absent')
  record=json.loads(path.read_text())
  if record.get('video_id')!=video:raise ValueError('Source ID mismatch')
  if record.get('v36_qa_contract_replay_at'):
   return {'status':'v36_qa_contract_replay_already_issued','video_id':video,'job_id':record['job_id'],'published':False}
  if not record.get('delivered_at') or not record.get('renderer_v37_replay_at'):
   raise ValueError('V36 QA replay requires previously rendered and dispatched source')
  r2=imp.existing(video)
  if not r2 or r2.get('sha256')!=record.get('r2_sha256') or r2.get('size')!=record.get('r2_size'):
   raise ValueError('Immutable original R2 receipt changed')
  if get_job(record['job_id'])['status'] not in ('completed','done'):
   raise ValueError('Completed original OpenShorts job required')
  record['v36_qa_contract_replay_at']=utc()
  record['v36_qa_contract_previous_delivered_at']=record.get('delivered_at')
  record['delivered_at']=None
  atomic(path,record)
  return ready(video,record,r2,record.get('layout','chart'))

def replay_semantic_copy_v41(video):
 """One fixed-contract continuation from the SAME finished private source job."""
 if not imp.VIDEO_RE.fullmatch(video):raise ValueError('Bad video ID')
 path=ROOT/(video+'.json')
 with (ROOT/(video+'.lock')).open('a') as lock:
  fcntl.flock(lock,fcntl.LOCK_EX)
  if not path.is_file():raise ValueError('Receipt missing')
  record=json.loads(path.read_text())
  if record.get('video_id')!=video:raise ValueError('Source ID mismatch')
  if record.get('semantic_v40_copy_v41_replay_at'):
   return {'status':'semantic_v40_copy_v41_already_replayed','video_id':video,'job_id':record['job_id'],'published':False}
  if not record.get('delivered_at') or not record.get('v36_qa_contract_replay_at'):
   raise ValueError('Source must have completed previous diagnosed v36 QA repair')
  r2=imp.existing(video)
  if not r2 or r2.get('sha256')!=record.get('r2_sha256') or r2.get('size')!=record.get('r2_size'):
   raise ValueError('Immutable R2 byte-identity mismatch')
  if get_job(record['job_id'])['status'] not in ('completed','done'):
   raise ValueError('Immutable original OpenShorts job not completed')
  record['semantic_v40_copy_v41_replay_at']=utc()
  record['semantic_v40_copy_v41_reason']='FFMPEG_PERCENT_IN_FINAL_CTA_AND_EDITORIAL_SPECIFIC_BENEFIT'
  record['semantic_v40_copy_v41_previous_delivered_at']=record.get('delivered_at')
  record['delivered_at']=None
  atomic(path,record)
  return ready(video,record,r2,record.get('layout','chart'))

def main():
 p=argparse.ArgumentParser();p.add_argument('video_id',nargs='?');p.add_argument('--layout',choices=['chart','webinar'],default='chart');p.add_argument('--adopt-job');p.add_argument('--upload-id');p.add_argument('--mark-dispatched');p.add_argument('--scan-pending',action='store_true');p.add_argument('--retry-quality',action='store_true');p.add_argument('--retry-editorial',action='store_true');p.add_argument('--replay-context-v2',action='store_true');p.add_argument('--replay-render-v37',action='store_true');p.add_argument('--replay-qa-v36',action='store_true');p.add_argument('--replay-copy-v41',action='store_true');a=p.parse_args()
 if a.scan_pending:result=scan_pending()
 elif a.video_id is None:raise ValueError('A YouTube ID is required except for --scan-pending')
 elif a.retry_quality:result=retry_quality(a.video_id)
 elif a.retry_editorial:result=requeue_editorial(a.video_id)
 elif a.replay_context_v2:result=replay_editorial_context_v2(a.video_id)
 elif a.replay_render_v37:result=replay_render_v37(a.video_id)
 elif a.replay_qa_v36:result=replay_v36_qa_contract(a.video_id)
 elif a.replay_copy_v41:result=replay_semantic_copy_v41(a.video_id)
 elif a.mark_dispatched:result=mark(a.video_id,a.mark_dispatched)
 elif a.adopt_job:result=adopt(a.video_id,a.layout,a.adopt_job,a.upload_id or '')
 else:result=ensure(a.video_id,a.layout)
 print(json.dumps(result,ensure_ascii=False,separators=(',',':')))
if __name__=='__main__':
 try: main()
 except Exception as e:
  print(json.dumps({'status':'failed','reason':(str(e) or type(e).__name__)[:250]},ensure_ascii=False),file=sys.stderr)
  sys.exit(1)
