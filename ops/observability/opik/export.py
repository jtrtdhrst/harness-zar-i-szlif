#!/usr/bin/env python3
"""Fail-closed, metadata-only Multica -> self-hosted Opik exporter.
Reads official Multica CLI as workspace-authenticated Unix users.
Never exports prompt, model response, errors, paths, comments or credentials.
"""
import argparse,datetime,json,re,subprocess,sys,urllib.error,urllib.parse,urllib.request,uuid
from pathlib import Path
from value_metrics import price_usage, objective_scores
from admission_metrics import classify_run, admission_scores
from execution_hygiene import pairing_metrics, native_items, elapsed, scores as tool_flow_scores
from opencode_reader import read_run as read_opencode_run, ReaderError
CLI='/usr/local/bin/multica'
BASE='http://127.0.0.1:5173/api/v1/private'
WORKSPACE_ROOT='/srv/multica-zar/workspaces'
WORKSPACES={
 'test':dict(user='multica-poc',profile=None,workspace_id='f45460f5-76a8-4c2f-b3eb-5d025a8f8726',project='multica-brutal-e2e'),
 'zar':dict(user='multica-zar',profile='zar-prod',workspace_id='28378cc8-2c3a-4f8e-af1c-63e308407b17',project='multica-zar-i-szlif')
}
SAFE_ID=re.compile(r'^[A-Z][A-Z0-9-]{1,30}-[0-9]{1,8}$')
SAFE_SESSION=re.compile(r'^(?:local-[0-9a-f]{64}|ses_[A-Za-z0-9_-]{6,100})$')
SAFE_NATIVE_VALUE=re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}$')
SAFE_PROVIDER=re.compile(r'^[A-Za-z0-9_./:+-]{1,64}$')
SAFE_PR_URL=re.compile(r'^https://github\.com/[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}/pull/[0-9]{1,10}$')
REQUIRED_USAGE=('input_tokens','output_tokens','cache_read_tokens','cache_write_tokens')
SCHEMA_VERSION=2
FINAL={'completed','failed','cancelled'}
FRESH_DESTINATION_CHECK_LIMIT=200
FRESH_INDEX_PAGE_SIZE=100
FRESH_INDEX_PAGE_LIMIT=10
MAX_RESPONSE_BYTES=400000
OPENCODE_ENRICHMENT_VERSION=1
LEGACY_ISSUE_SEGMENT_KEYS=('source_issue_status','source_issue_stage')

def rotation_offset(total,limit,slot):
  """Return a bounded rotating start so later batches cannot starve."""
  if type(total)!=int or type(limit)!=int or type(slot)!=int or total<0 or limit<1 or slot<0:
    raise ValueError('invalid_backfill_window')
  return slot % max(1,total-limit+1)

def timer_rotation_offset(total,limit,when):
  """Rotate by one whole batch per five-minute native systemd timer tick."""
  if when.tzinfo is None:raise ValueError('naive_timer_clock')
  if type(total)!=int or type(limit)!=int or total<0 or limit<1:
    raise ValueError('invalid_backfill_window')
  if total==0:return 0
  slot=int(when.timestamp()//300)
  return (slot*limit)%total

def timer_batch_indices(total,limit,when):
  """Return one bounded cyclic batch, including a short wrapped tail."""
  if total<0 or limit<1:raise ValueError('invalid_backfill_window')
  start=timer_rotation_offset(total,limit,when)
  return [(start+i)%total for i in range(min(total,limit))] if total else []

def fresh_run_indices(items,when,window_seconds):
  """Indices of runs completed inside the freshness window, newest first.

  Freshness is keyed on native completed_at, not list position: a long run may
  finish after newer short ones. Invalid, naive or future timestamps are not fresh.
  """
  if when.tzinfo is None:raise ValueError('naive_timer_clock')
  if type(window_seconds)!=int or window_seconds<1:raise ValueError('invalid_fresh_window')
  fresh=[]
  for index,item in enumerate(items):
    end=item.get('end_time') if isinstance(item,dict) else None
    try:
      completed=datetime.datetime.fromisoformat(end.replace('Z','+00:00'))
    except (ValueError,TypeError,AttributeError):
      continue
    if completed.tzinfo is None:continue
    age=(when-completed.astimezone(datetime.timezone.utc)).total_seconds()
    if 0<=age<=window_seconds:fresh.append((completed,index))
  fresh.sort(key=lambda pair:(pair[0],-pair[1]),reverse=True)
  return [index for _,index in fresh]

def prioritized_batch_indices(total,limit,when,fresh):
  """Newest fresh runs first, then one rotating bounded backfill batch.

  At least one slot stays on backfill while runs outside the fresh set remain,
  so a burst cannot starve the backlog. With no fresh run this is the plain
  timer rotation and keeps its full-coverage guarantee.
  """
  if type(total)!=int or type(limit)!=int or total<0 or limit<1:raise ValueError('invalid_backfill_window')
  if when.tzinfo is None:raise ValueError('naive_timer_clock')
  if total==0:return []
  chosen=[]
  for index in fresh or ():
    if type(index) is int and 0<=index<total and index not in chosen:chosen.append(index)
  fresh_cap=limit if total<=limit else max(1,limit-1)
  chosen=chosen[:fresh_cap]
  if not chosen:return timer_batch_indices(total,limit,when)
  rest=[index for index in range(total) if index not in set(chosen)]
  remaining=min(limit-len(chosen),len(rest))
  if remaining>0:
    slot=int(when.timestamp()//300)
    start=(slot*remaining)%len(rest)
    chosen.extend(rest[(start+i)%len(rest)] for i in range(remaining))
  return chosen

def destination_state(item,old,project_id):
  """Verified Opik state for one source run: missing, stale, current or conflict.

  A trace ID that already exists under another project or source run is a
  conflict, never an update target.
  """
  if old is None:return 'missing'
  if not isinstance(old,dict):raise ValueError('invalid_destination_record')
  meta=old.get('metadata') if isinstance(old.get('metadata'),dict) else {}
  if old.get('project_id')!=project_id or meta.get('source_run_id')!=item['id']:return 'conflict'
  if any(meta.get(key)!=value for key,value in item['metadata'].items()):return 'stale'
  expected=set(objective_scores(item['metadata'])) | set(admission_scores(item['metadata']))
  have={s.get('name') for s in (old.get('feedback_scores') or []) if isinstance(s,dict)}
  return 'current' if expected<=have else 'stale'

def prioritized_fresh_indices(items,fresh,project_id,lookup,when,check_limit=FRESH_DESTINATION_CHECK_LIMIT):
  """Missing and stale fresh runs first from a rotating bounded check.

  Only check_limit candidates are read back per tick, starting at a window
  that advances with the timer slot so every candidate is verified within a
  bounded number of ticks. Unchecked candidates are not assumed missing: they
  stay eligible for the fair backfill rotation until a later tick verifies them.
  """
  if type(check_limit)!=int or check_limit<1:raise ValueError('invalid_check_limit')
  if when.tzinfo is None:raise ValueError('naive_timer_clock')
  total=len(fresh)
  if not total:return []
  if total<=check_limit:
    positions=range(total)
  else:
    start=(int(when.timestamp()//300)*check_limit)%total
    positions=((start+i)%total for i in range(check_limit))
  missing=[];stale=[]
  for position in positions:
    index=fresh[position]
    if type(index) is not int or not 0<=index<len(items):continue
    state=destination_state(items[index],lookup(index),project_id)
    if state=='conflict':raise RuntimeError('trace_id_conflict')
    if state=='missing':missing.append((position,index))
    elif state=='stale':stale.append((position,index))
  missing.sort();stale.sort()
  return [index for _,index in missing]+[index for _,index in stale]

def fresh_index(project_id,when,window_seconds):
  """Bounded exact set of trace IDs already present for the fresh window.

  Returns (ids,complete). Absence from an incomplete page set is unknown, so
  callers must never treat it as missing. This is the same authenticated Opik
  traces query already used for SDK evidence, not a new scheduler.

  A page over MAX_RESPONSE_BYTES is retried with half the native page size, so
  a large enriched page becomes several bounded pages instead of a truncated
  parse. Progress is an absolute cursor over the contiguous covered prefix, not
  the sum of page lengths: after an odd halving (25 -> 12) the restart page can
  begin before the cursor and re-read records, which must never inflate
  completeness. If even one record cannot fit, the index is incomplete and the
  caller falls back to the rotating per-run reads.
  """
  if when.tzinfo is None:raise ValueError('naive_timer_clock')
  if type(window_seconds)!=int or window_seconds<1:raise ValueError('invalid_fresh_window')
  start=(when-datetime.timedelta(seconds=window_seconds)).astimezone(datetime.timezone.utc).isoformat().replace('+00:00','Z')
  filters=json.dumps([dict(field='end_time',type='date_time',operator='>=',value=start)],separators=(',',':'))
  ids=set();cursor=0;total=None;size=FRESH_INDEX_PAGE_SIZE;pages=0
  while pages<FRESH_INDEX_PAGE_LIMIT:
    page=cursor//size+1
    page_start=(page-1)*size
    query=urllib.parse.urlencode(dict(project_id=project_id,size=size,page=page,
                                     filters=filters,truncate='true',strip_attachments='true'))
    try:
      status,response=api('GET','/traces?'+query)
    except ResponseTooLarge:
      if size<=1:return ids,False
      size//=2
      continue
    except ResponseMalformed:
      return ids,False
    if status!=200 or not isinstance(response,dict):return ids,False
    page_total=response.get('total');content=response.get('content')
    if type(page_total)!=int or page_total<0 or not isinstance(content,list):return ids,False
    if len(content)>size:return ids,False
    total=page_total
    for record in content:
      if not isinstance(record,dict):return ids,False
      if record.get('project_id') not in (None,project_id):return ids,False
      try:ids.add(str(uuid.UUID(record.get('id'))))
      except (ValueError,TypeError,AttributeError):return ids,False
    pages+=1
    if not content:break
    page_end=page_start+len(content)
    if page_end<=cursor:return ids,False
    cursor=page_end
    if cursor>=total:break
    if len(content)<size:return ids,False
  return ids,total is not None and cursor>=total

def prioritize_indexed_missing(fresh,present,complete,id_of):
  """Newest fresh indices whose trace is provably absent from the destination.

  Absence is only evidence when the bounded index is complete; otherwise an
  empty result sends the caller back to the rotating per-run check.
  """
  if not complete:return []
  return [index for index in fresh if id_of(index) not in present]

class ResponseTooLarge(RuntimeError):
  """The bounded Opik response exceeded MAX_RESPONSE_BYTES; nothing was parsed."""

class ResponseMalformed(RuntimeError):
  """The bounded Opik response was not valid JSON."""

def cli(workspace,*args):
  command=['runuser','-u',workspace['user'],'--',CLI]
  if workspace['profile']:command+=['--profile',workspace['profile']]
  command+=list(args)+['--output','json']
  p=subprocess.run(command,capture_output=True,text=True,timeout=35)
  if p.returncode!=0:raise RuntimeError('multica_auth_or_cli_unavailable')
  try:return json.loads(p.stdout)
  except ValueError:raise RuntimeError('multica_cli_invalid_json')
def api(method,path,body=None):
  """One bounded Opik request.

  Never parses a truncated body: reading MAX_RESPONSE_BYTES+1 distinguishes an
  oversized response from valid JSON that merely ends at the limit. Callers
  that can paginate (fresh_index) shrink the native page size on overflow;
  every other caller fails closed with an explicit error instead of silently
  using an incomplete body.
  """
  data=None if body is None else json.dumps(body,separators=(',',':')).encode()
  req=urllib.request.Request(BASE+path,data=data,method=method,headers={'Content-Type':'application/json','Accept':'application/json'})
  try:
    with urllib.request.urlopen(req,timeout=12) as r:
      status=r.status
      raw=r.read(MAX_RESPONSE_BYTES+1)
  except urllib.error.HTTPError as e:
    e.close();return e.code,{}
  if len(raw)>MAX_RESPONSE_BYTES:raise ResponseTooLarge('opik_response_too_large')
  if not raw:return status,{}
  try:return status,json.loads(raw)
  except ValueError:raise ResponseMalformed('opik_response_malformed')
def iso(value):
  try:
    d=datetime.datetime.fromisoformat(value.replace('Z','+00:00'))
    if d.tzinfo is None:raise ValueError
    return d.astimezone(datetime.timezone.utc).isoformat().replace('+00:00','Z')
  except (ValueError,TypeError,AttributeError):raise RuntimeError('invalid_source_timestamp')
def safe_uuid(value):
  if not isinstance(value,str):raise RuntimeError('invalid_uuid')
  return str(uuid.UUID(value))
def projects():
  status,response=api('GET','/projects?size=100')
  if status!=200:raise RuntimeError('opik_projects_read_failed')
  return {v.get('name'):v.get('id') for v in response.get('content',[])}
def ensure_project(name):
  have=projects()
  if name in have:return have[name]
  status,_=api('POST','/projects',{'name':name,'visibility':'private','description':'Automated metadata-only Multica run lifecycle traces; no user prompts/outputs'})
  if status not in (200,201,204,409):raise RuntimeError('opik_project_create_status_'+str(status))
  have=projects()
  if name not in have:raise RuntimeError('opik_project_create_readback_failed')
  return have[name]
def safe_native_value(value):
  return value if isinstance(value,str) and SAFE_NATIVE_VALUE.fullmatch(value) else None
def attribution_value(run,key):
  attribution=run.get('attribution')
  if not isinstance(attribution,dict):return None
  if key=='source':return safe_native_value(attribution.get('source'))
  evidence=attribution.get('evidence')
  return safe_native_value(evidence.get('kind')) if isinstance(evidence,dict) else None
def session_kind(session):
  if not session:return 'none'
  if re.fullmatch(r'local-[0-9a-f]{64}',session):return 'hermes_local'
  if session.startswith('ses_'):return 'multica_opencode'
  return 'other'
def usage_state(entries,usage):
  """Preserve missing versus partial versus complete native token usage."""
  if not isinstance(entries,list) or not entries:return 'unavailable'
  if len(usage)!=len(entries):return 'partial'
  for entry in usage:
    if any(type(entry.get(key)) is not int for key in REQUIRED_USAGE):return 'partial'
  return 'measured'

def parse_time(value):
  """Aware UTC timestamp from a native ISO string, else None."""
  if not isinstance(value,str):return None
  try:parsed=datetime.datetime.fromisoformat(value.replace('Z','+00:00'))
  except ValueError:return None
  return parsed.astimezone(datetime.timezone.utc) if parsed.tzinfo else None

def opencode_evidence(run,workspace_root):
  """Bounded read-only OpenCode segments for one selected run, if applicable.

  Only allowlisted numerical/timing/category aggregates leave the reader; the
  work_dir, message text, tool arguments and results never enter metadata.
  Child spans are not emitted: no verified idempotent Opik span API exists, so
  the segmented aggregates are the accurate bounded evidence.
  """
  if not isinstance(run,dict):return {}
  result=run.get('result')
  session=result.get('session_id') if isinstance(result,dict) else None
  if not isinstance(session,str) or not session.startswith('ses_'):return {}
  if not isinstance(run.get('work_dir'),str):return {}
  try:evidence=read_opencode_run(run,workspace_root)
  except ReaderError as e:
    return {'opencode_reader_state':'unavailable','opencode_reader_reasons':[str(e)[:80]]}
  except Exception:
    return {'opencode_reader_state':'unavailable','opencode_reader_reasons':['reader_failed']}
  return {'opencode_reader_state':evidence['state'],
          'opencode_enrichment_version':OPENCODE_ENRICHMENT_VERSION,
          'opencode_reader_reasons':evidence['reasons'],
          'opencode_session_reuse_observed':evidence['session']['reuse_observed'],
          'opencode_out_of_bounds_messages':evidence['session']['out_of_bounds_messages'],
          'opencode_aggregates':evidence['aggregates'],
          'opencode_native_usage':evidence['native_usage'],
          'opencode_child_spans':'not_emitted_no_verified_idempotent_api'}

def handoff_event(event):
  """Validated agent handoff fields from one native timeline activity, else None.

  Only status keys and event identity are read; handoff notes are dropped here.
  """
  if not isinstance(event,dict) or event.get('action')!='status_changed':return None
  if event.get('actor_type')!='agent':return None
  details=event.get('details')
  if not isinstance(details,dict) or details.get('handoff_run') not in (True,'true'):return None
  source,target=details.get('from'),details.get('to')
  if not isinstance(source,str) or not SAFE_NATIVE_VALUE.fullmatch(source):return None
  if not isinstance(target,str) or not SAFE_NATIVE_VALUE.fullmatch(target):return None
  try:event_id=str(uuid.UUID(event.get('id')));actor_id=str(uuid.UUID(event.get('actor_id')))
  except (ValueError,TypeError,AttributeError):return None
  when=parse_time(event.get('created_at'))
  if when is None:return None
  return dict(id=event_id,actor_id=actor_id,created_at=when,from_status=source,to_status=target)

def handoff_evidence(events,runs,run_id):
  """Status handoff at the unique native run window containing the event.

  The event has no literal run ID, so a unique same-agent/same-issue run window
  is required. Overlaps, ambiguous events, manual changes and absent evidence
  stay unknown. A handoff status is not QA success or an inferred run stage.
  """
  if not isinstance(events,list) or not isinstance(runs,list):
    return dict(state='unknown',reason='timeline_unavailable')
  target=next((run for run in runs if isinstance(run,dict) and run.get('id')==run_id),None)
  if target is None:return dict(state='unknown',reason='run_absent')
  agent_id,issue_id=target.get('agent_id'),target.get('issue_id')
  matched=[]
  for event in events:
    parsed=handoff_event(event)
    if parsed is None or parsed['actor_id']!=agent_id:continue
    windows=[]
    for run in runs:
      if not isinstance(run,dict) or run.get('agent_id')!=agent_id or run.get('issue_id')!=issue_id:continue
      started=parse_time(run.get('started_at'));completed=parse_time(run.get('completed_at'))
      if not isinstance(started,datetime.datetime) or not isinstance(completed,datetime.datetime):continue
      when=parsed['created_at']
      if not isinstance(when,datetime.datetime):continue
      if started<=when<=completed:windows.append(run.get('id'))
    if len(windows)==1 and windows[0]==run_id:matched.append(parsed)
  if len(matched)==1:
    return dict(state='verified',from_status=matched[0]['from_status'],
                to_status=matched[0]['to_status'],event_id=matched[0]['id'],
                basis='timeline_status_changed_unique_run_window')
  if not matched:return dict(state='unknown',reason='no_unique_handoff_event')
  return dict(state='unknown',reason='ambiguous_multiple_handoff_events')

def handoff_metadata(evidence):
  meta={'source_run_handoff_state':evidence['state']}
  if evidence['state']=='verified':
    meta.update(source_run_handoff_from_status=evidence['from_status'],
                source_run_handoff_to_status=evidence['to_status'],
                source_run_handoff_event_id=evidence['event_id'],
                source_run_handoff_basis=evidence['basis'])
  else:
    meta['source_run_handoff_reason']=evidence.get('reason','unknown')
  return meta

def needs_quality_audit(meta):
  """Sampling is bounded: a terminal failure must not consume every future slot."""
  if not isinstance(meta,dict):return True
  state=meta.get('tool_flow_state')
  if state in ('unavailable','identity_mismatch'):return False
  if state!='measured':return True
  return ('repeated_tool_name_calls' not in meta
          or meta.get('retrieval_telemetry_version')!=1
          or meta.get('tool_category_taxonomy_version')!=1)
def run_payload(run,issue,workspace):
  if run.get('status') not in FINAL or not run.get('completed_at'):return None
  if run.get('workspace_id')!=workspace['workspace_id'] or issue.get('workspace_id')!=workspace['workspace_id']:raise RuntimeError('cross_workspace_run_rejected')
  run_id=safe_uuid(run['id']);issue_id=safe_uuid(issue['id']);agent_id=safe_uuid(run['agent_id'])
  project_id=safe_uuid(issue['project_id']) if issue.get('project_id') else None
  runtime_id=safe_uuid(run['runtime_id']) if run.get('runtime_id') else None
  identifier=issue.get('identifier','')
  if not SAFE_ID.fullmatch(identifier):raise RuntimeError('invalid_issue_identifier')
  created=iso(run.get('started_at') or run.get('dispatched_at') or run.get('created_at'))
  completed=iso(run['completed_at'])
  if completed<created:raise RuntimeError('source_clock_inversion')
  status=run['status']
  usage=[]
  for entry in (run.get('usage') or [])[:8]:
    if not isinstance(entry,dict):continue
    d={k:entry[k] for k in ('input_tokens','output_tokens','cache_read_tokens','cache_write_tokens') if type(entry.get(k))==int and 0<=entry[k]<10**10}
    model=entry.get('model')
    if isinstance(model,str) and re.fullmatch(r'[A-Za-z0-9_./:+-]{1,128}',model):
      d['model']=model
    provider=entry.get('provider')
    if isinstance(provider,str) and SAFE_PROVIDER.fullmatch(provider):
      d['provider']=provider
    if d:usage.append(d)
  attempt=run.get('attempt')
  result=run.get('result')
  candidate=result.get('session_id') if isinstance(result,dict) else None
  sdk_thread_id=candidate if isinstance(candidate,str) and SAFE_SESSION.fullmatch(candidate) else None
  pr_url=result.get('pr_url') if isinstance(result,dict) else None
  pr_url=pr_url if isinstance(pr_url,str) and SAFE_PR_URL.fullmatch(pr_url) else None
  stage=issue.get('stage')
  priority=run.get('priority')
  max_attempts=run.get('max_attempts')
  meta=dict(origin='multica',source='official_cli',payload_exported=False,source_workspace_id=workspace['workspace_id'],
     export_schema_version=SCHEMA_VERSION,
     source_issue_id=issue_id,source_run_id=run_id,source_project_id=project_id,
     source_project_state='assigned' if project_id else 'unassigned',
     source_issue_status_snapshot=safe_native_value(issue.get('status')),
     # Issue values are read at export time, not when this run executed. The
     # native run record carries no workflow stage, so historical stage is unknown.
     source_issue_stage_snapshot=stage if type(stage) is int and 0<=stage<1000 else None,
     source_run_stage=None,source_run_stage_state='unknown',
     agent_id=agent_id,runtime_id=runtime_id,
     run_status=status,run_kind=safe_native_value(run.get('kind')),
     run_trigger_kind=attribution_value(run,'evidence'),
     run_attribution_source=attribution_value(run,'source'),
     attempt=attempt if type(attempt)==int else None,
     max_attempts=max_attempts if type(max_attempts) is int and 0<=max_attempts<100 else None,
     priority=priority if type(priority) is int and 0<=priority<100 else None,
     source_pr_url=pr_url,
     usage_state=usage_state(run.get('usage'),usage),
     usage_entry_count=len(run['usage']) if isinstance(run.get('usage'),list) else 0,
     usage_token_counts=usage)
  for key,first,last in (
      ('queue_wait_seconds',run.get('created_at'),run.get('started_at')),
      ('dispatch_to_start_seconds',run.get('dispatched_at'),run.get('started_at')),
      ('run_elapsed_seconds',run.get('started_at'),run.get('completed_at'))):
    delta=elapsed(first,last)
    if delta is not None:meta[key]=delta
  meta.update(price_usage(meta,created))
  meta.update(classify_run(run))
  meta['sdk_session_kind']=session_kind(sdk_thread_id)
  if meta['sdk_session_kind']=='multica_opencode':
    # Selection runs before the bounded reader enrichment. Without this key an
    # existing unenriched trace matches the pre-enrichment metadata and is
    # classified current, so it is never backfilled.
    meta['opencode_enrichment_version']=OPENCODE_ENRICHMENT_VERSION
  if sdk_thread_id:
    # The lifecycle trace continues to group by ISSUE; SDK roots use session IDs.
    # This safe, non-secret join key enables exact run->SDK correlation.
    meta['sdk_thread_id']=sdk_thread_id
    meta['hermes_thread_lookup']=sdk_thread_id
  return dict(id=run_id,name='multica.issue_run.'+identifier,project_name=workspace['project'],start_time=created,
              end_time=completed,thread_id=issue_id,tags=['multica','lifecycle','metadata-only','multica-project:'+(project_id or 'unassigned')],
              environment='production' if workspace['project']=='multica-zar-i-szlif' else 'isolated-e2e',
              input={'issue_identifier':identifier,'run_id':run_id,'project_id':project_id},
              output={'status':status},metadata=meta)
def sdk_within_native_run(item,record):
  """Require a closed SDK trace fully inside the native execution interval.
  Same-session data from another day/run must never be attributed by name alone.
  """
  if 'run_elapsed_seconds' not in item['metadata']:
    return False
  values=(item.get('start_time'),item.get('end_time'),record.get('start_time'),record.get('end_time'))
  if not all(isinstance(t,str) for t in values):return False
  try:
    parsed=[datetime.datetime.fromisoformat(t.replace('Z','+00:00')) for t in values]
    if any(t.tzinfo is None for t in parsed):return False
    run_start,run_end,sdk_start,sdk_end=[t.astimezone(datetime.timezone.utc) for t in parsed]
  except (ValueError,OverflowError,TypeError):return False
  return run_start<=sdk_start<=sdk_end<=run_end

def correlate_sdk_traces(item,proj,session_unique=True):
  """Attribute only exact-session Hermes SDK traces to authenticated Multica runs.
  Keep SDK trace bodies, prompts, model outputs, usage and existing metadata intact.
  Refuse ambiguous or conflicting attribution rather than guessing by time.
  """
  session=item['metadata'].get('sdk_thread_id')
  if not session:
    return dict(sdk_join_state='no_session_id',sdk_joined_trace_count=0)
  if not session_unique:
    return dict(sdk_join_state='ambiguous_native_session',sdk_joined_trace_count=0)
  if 'run_elapsed_seconds' not in item['metadata']:
    return dict(sdk_join_state='native_bounds_unavailable',sdk_joined_trace_count=0)
  if not SAFE_SESSION.fullmatch(session):raise RuntimeError('invalid_sdk_session')
  filters=json.dumps([dict(field='thread_id',type='string',operator='=',value=session)],separators=(',',':'))
  query=urllib.parse.urlencode(dict(project_id=proj,size=50,filters=filters,truncate='true',strip_attachments='true'))
  status,page=api('GET','/traces?'+query)
  if status!=200 or not isinstance(page,dict):raise RuntimeError('opik_sdk_lookup_failed')
  total=page.get('total');candidates=page.get('content')
  if type(total)!=int or not isinstance(candidates,list) or total<0:
    raise RuntimeError('opik_sdk_lookup_invalid')
  if total==0:
    return dict(sdk_join_state='sdk_thread_absent',sdk_joined_trace_count=0)
  if total>50 or len(candidates)!=total:
    return dict(sdk_join_state='too_many_or_truncated',sdk_joined_trace_count=0)
  expected={key:item['metadata'].get(key) for key in (
    'source_workspace_id','source_project_id','source_project_name',
    'source_issue_id','source_run_id','agent_id','runtime_id')}
  # Two-phase validation: a late conflicting record must not cause partial writes.
  validated=[];in_interval=0
  for record in candidates:
    if record.get('project_id')!=proj or record.get('thread_id')!=session:
      raise RuntimeError('opik_sdk_filter_identity_mismatch')
    if record.get('source')!='sdk':
      continue
    # The paginated lookup is deliberately slim; read the canonical full trace
    # before modifying metadata so truncated keys cannot be written back.
    sdk_trace_id=safe_uuid(record['id'])
    full_status,full=api('GET','/traces/'+sdk_trace_id)
    if full_status!=200 or not isinstance(full,dict) or full.get('id')!=sdk_trace_id:
      raise RuntimeError('opik_sdk_full_record_missing')
    if full.get('project_id')!=proj or full.get('thread_id')!=session or full.get('source')!='sdk':
      raise RuntimeError('opik_sdk_full_record_identity_mismatch')
    if not sdk_within_native_run(item,full):
      continue
    in_interval+=1
    old=full.get('metadata') or {}
    if not isinstance(old,dict):raise RuntimeError('opik_sdk_metadata_invalid')
    if old.get('integration')!='hermes-otel-plugin':
      continue
    for key,value in expected.items():
      if key in old and old[key]!=value:
        return dict(sdk_join_state='conflicting_prior_attribution',sdk_joined_trace_count=0)
    validated.append((full,old))
  attributed=0
  for record,old in validated:
    new=dict(old)
    new.update(expected)
    new['multica_correlated']=True
    sdk_trace_id=safe_uuid(record['id'])
    if new!=old:
      patch_status,_=api('PATCH','/traces/'+sdk_trace_id,dict(project_id=proj,metadata=new))
      if patch_status not in (200,204):raise RuntimeError('opik_sdk_attribution_patch_failed')
      verify_status,verify=api('GET','/traces/'+sdk_trace_id)
      if verify_status!=200 or verify.get('project_id')!=proj or verify.get('thread_id')!=session:
        raise RuntimeError('opik_sdk_attribution_readback_failed')
      if any((verify.get('metadata') or {}).get(key)!=value for key,value in expected.items()) or not (verify.get('metadata') or {}).get('multica_correlated'):
        raise RuntimeError('opik_sdk_attribution_readback_mismatch')
    attributed+=1
  if attributed:
    return dict(sdk_join_state='matched',sdk_joined_trace_count=attributed)
  if in_interval==0:
    return dict(sdk_join_state='outside_native_run_bounds',sdk_joined_trace_count=0)
  return dict(sdk_join_state='no_verified_sdk_integration',sdk_joined_trace_count=0)

def sdk_task_evidence(item,proj):
  """Exact native run attribution already present on some SDK span trees.

  Codex app-server spans carry metadata.multica_task_id equal to the native run
  UUID (verified against a real run). This bounded lookup records availability
  without rewriting those SDK traces or inventing per-call spans.
  """
  start=item.get('start_time');end=item.get('end_time')
  if not isinstance(start,str) or not isinstance(end,str):
    return dict(sdk_native_task_id_state='bounds_unavailable',sdk_native_task_id_trace_count=None)
  filters=json.dumps([
    dict(field='metadata',key='multica_task_id',type='string',operator='=',value=item['id']),
    dict(field='start_time',type='date_time',operator='>=',value=start),
    dict(field='end_time',type='date_time',operator='<=',value=end)],separators=(',',':'))
  query=urllib.parse.urlencode(dict(project_id=proj,size=1,filters=filters,truncate='true',strip_attachments='true'))
  status,page=api('GET','/traces?'+query)
  if status!=200 or not isinstance(page,dict):raise RuntimeError('opik_sdk_task_lookup_failed')
  total=page.get('total')
  if type(total)!=int or total<0:raise RuntimeError('opik_sdk_task_lookup_invalid')
  return dict(sdk_native_task_id_state='available' if total else 'absent',
              sdk_native_task_id_trace_count=total)

def sync_objective_scores(item,record,proj):
  if record.get('project_id')!=proj:
    raise RuntimeError('score_wrong_project')
  previous={s.get('name'):s for s in (record.get('feedback_scores') or []) if isinstance(s,dict)}
  scores=objective_scores(item['metadata'])
  scores.update(admission_scores(item['metadata']))
  if 'tool_flow_state' in item['metadata']:
    scores.update(tool_flow_scores(item['metadata']))
  for name,value in scores.items():
    prior=previous.get(name)
    if prior is not None and prior.get('source')!='sdk':
      raise RuntimeError('refuse_override_non_sdk_score')
    if prior is not None and prior.get('value')==value:
      continue
    reasons={
      'multica_run_completed':'Native terminal status, not correctness or E2E proof',
      'multica_admission_failure_detected':'Known native admission error class observed; not proven root cause',
      'multica_session_reconcile_required':'Unknown native session execution; effects require reconciliation before retry',
      'go_quota_usage_equivalent_usd':'Estimated Go quota usage, not billed cost',
      'multica_tool_pairing_ratio':'Matched native tool-use/result events; not operation success',
      'multica_tool_calls_observed':'Native tool-use count; not accepted delivery',
      'multica_first_observed_tool_call_seconds':'Time to first observed tool use, not first valid action',
      'multica_repeated_tool_name_calls':'Repeated tool names, not proof of an execution loop',
      'multica_tool_flow_measured':'Native tool-event collection available and identity matched',
      'multica_usage_measured':'All four native usage categories present',
    }
    reason=reasons.get(name,'Observed native run metadata; not accepted delivery')
    route='/traces/'+urllib.parse.quote(item['id'],safe='')+'/feedback-scores'
    state,_=api('PUT',route,{'name':name,'value':value,'source':'sdk','reason':reason})
    if state!=204:
      raise RuntimeError('opik_score_write_http_'+str(state))
    status,readback=api('GET','/traces/'+urllib.parse.quote(item['id'],safe=''))
    have={s.get('name'):s for s in (readback.get('feedback_scores') or []) if isinstance(s,dict)}
    if status!=200 or name not in have or have[name].get('value')!=value:
      raise RuntimeError('opik_score_readback_failed')
    previous=have

def export_one(profile,limit,dry,scan_window_days=None,quality_items=0,offset=0,fresh_window_minutes=120,workspace_root=WORKSPACE_ROOT):
  workspace=WORKSPACES[profile]
  try:
    visible=cli(workspace,'workspace','list')
  except Exception:
    print('SKIP',profile,'reason=owner_auth_unavailable' if profile=='zar' else 'reason=test_cli_unavailable')
    return 0
  if not any(x.get('id')==workspace['workspace_id'] for x in native_items(visible)):raise RuntimeError('wrong_workspace_auth')
  collected=[];native_runs={};runs_by_issue={}
  now=datetime.datetime.now(datetime.timezone.utc)
  # Stable bounds across pagination. A later update is picked up next timer cycle.
  filters=[]
  if scan_window_days is not None:
    since=now-datetime.timedelta(days=scan_window_days)
    filters=['--updated-since',since.isoformat().replace('+00:00','Z'),
             '--updated-until',now.isoformat().replace('+00:00','Z')]
  for page in range(6):
    d=cli(workspace,'issue','list','--limit','100','--offset',str(page*100),
          *filters,'--fields','id,identifier,workspace_id,status,stage,project_id')
    for issue in d.get('issues',[]):
      if issue.get('workspace_id')!=workspace['workspace_id']:raise RuntimeError('cross_workspace_issue_rejected')
      for run in native_items(cli(workspace,'issue','runs',issue['id'])):
        item=run_payload(run,issue,workspace)
        if item:
          collected.append(item)
          native_runs[item['id']]=run
          runs_by_issue.setdefault(run.get('issue_id') or issue['id'],[]).append(run)
    if not d.get('has_more'):break
  collected.sort(key=lambda x:x['start_time'],reverse=True)
  # Derive display labels from the authenticated native Multica project catalog.
  # Fail closed on foreign or inaccessible projects: never misattribute telemetry.
  if collected:
    catalog={}
    for project in native_items(cli(workspace,'project','list')):
      if project.get('workspace_id')!=workspace['workspace_id']:
        raise RuntimeError('cross_workspace_project_rejected')
      pid=safe_uuid(project['id'])
      title=project.get('title')
      if not isinstance(title,str) or not 1<=len(title)<=160:
        raise RuntimeError('invalid_project_title')
      catalog[pid]=title
    for item in collected:
      pid=item['metadata']['source_project_id']
      if pid is not None and pid not in catalog:
        raise RuntimeError('source_project_not_visible')
      item['metadata']['source_project_name']=catalog.get(pid) if pid else None
  proj=None
  if offset is None:
    # Newest completed runs go first; a rotating bounded backfill keeps older
    # eligible runs from starving as the backlog changes size.
    fresh=fresh_run_indices(collected,now,fresh_window_minutes*60)
    if not dry:
      # Verified destination state: runs already exported up to date must not
      # keep occupying every fresh slot on each timer tick.
      proj=ensure_project(workspace['project'])
      present,complete=fresh_index(proj,now,fresh_window_minutes*60)
      missing=prioritize_indexed_missing(fresh,present,complete,
                                         lambda index:collected[index]['id'])
      if missing:
        # Provable absence: dispatch it before any possibly current candidate.
        fresh=missing
      else:
        # Incomplete index or nothing absent: refine with bounded per-run reads.
        def destination(index):
          status,old=api('GET','/traces/'+urllib.parse.quote(collected[index]['id'],safe=''))
          if status==404:return None
          if status!=200:raise RuntimeError('opik_trace_read_http_'+str(status))
          return old
        fresh=prioritized_fresh_indices(collected,fresh,proj,destination,now)
    batch_indices=prioritized_batch_indices(len(collected),limit,now,fresh)
  else:
    batch_indices=range(offset,min(len(collected),offset+limit))
  if dry:
    print('DRY_RUN',profile,'eligible',len(collected),'planned_max',limit)
    return 0
  if proj is None:proj=ensure_project(workspace['project'])
  count=0;already=0
  session_frequency={}
  for entry in collected:
    thread=entry['metadata'].get('sdk_thread_id')
    if thread:session_frequency[thread]=session_frequency.get(thread,0)+1
  quality_remaining=quality_items
  timeline_cache={}
  for index in batch_indices:
    item=collected[index]
    status,old=api('GET','/traces/'+urllib.parse.quote(item['id'],safe=''))
    if status==200 and (old.get('project_id')!=proj or (old.get('metadata') or {}).get('source_run_id')!=item['id']):
      raise RuntimeError('trace_id_conflict')
    prior_meta=old.get('metadata') or {} if status==200 else {}
    thread=item['metadata'].get('sdk_thread_id')
    item['metadata'].update(correlate_sdk_traces(item,proj,session_unique=(not thread or session_frequency.get(thread,0)==1)))
    item['metadata'].update(sdk_task_evidence(item,proj))
    native=native_runs.get(item['id'])
    if native is not None:
      item['metadata'].update(opencode_evidence(native,workspace_root))
      issue_id=native.get('issue_id')
      issue_runs=runs_by_issue.get(issue_id,[]) if isinstance(issue_id,str) else []
      if issue_runs:
        # Bounded native timeline evidence for selected runs only.
        if issue_id not in timeline_cache:
          try:timeline_cache[issue_id]=native_items(cli(workspace,'issue','timeline',issue_id,'--activity-only','--action','status_changed'))
          except Exception:timeline_cache[issue_id]=None
        events=timeline_cache[issue_id]
        item['metadata'].update(handoff_metadata(
          handoff_evidence(events,issue_runs,item['id']) if events is not None
          else dict(state='unknown',reason='timeline_unavailable')))
    if quality_remaining and needs_quality_audit(prior_meta):
      quality_remaining-=1
      try:
        # Only aggregate locally; never export message content.
        items=cli(workspace,'issue','run-messages',item['id'])
        item['metadata'].update(pairing_metrics(items,item['start_time'],item['id'],item['metadata']['source_issue_id']))
      except Exception:
        item['metadata']['tool_flow_state']='unavailable'
    elif 'tool_flow_state' not in prior_meta:
      item['metadata']['tool_flow_state']='not_sampled'
    if status==200:
      if old.get('project_id')!=proj or (old.get('metadata') or {}).get('source_run_id')!=item['id']:
        raise RuntimeError('trace_id_conflict')
      # Backfill only trusted metadata derived from authenticated CLI runs.
      # Preserve other fields and the existing issue thread grouping.
      current_meta=old.get('metadata') or {}
      requested_meta=item['metadata']
      if any(current_meta.get(k)!=v for k,v in requested_meta.items()):
        updated=dict(current_meta)
        updated.update(requested_meta)
        # Drop the old unlabeled snapshot keys: they presented current issue
        # values as this run's historical status/stage.
        for key in LEGACY_ISSUE_SEGMENT_KEYS:updated.pop(key,None)
        patch_status,_=api('PATCH','/traces/'+urllib.parse.quote(item['id'],safe=''),{'project_id':proj,'metadata':updated})
        if patch_status not in (200,204):raise RuntimeError('opik_trace_metadata_patch_http_'+str(patch_status))
        verify_status,verify=api('GET','/traces/'+urllib.parse.quote(item['id'],safe=''))
        if verify_status!=200 or any((verify.get('metadata') or {}).get(k)!=v for k,v in requested_meta.items()):
          raise RuntimeError('opik_trace_metadata_patch_verify_failed')
      sync_objective_scores(item,old,proj)
      already+=1;continue
    if status!=404:raise RuntimeError('opik_trace_read_http_'+str(status))
    status,_=api('POST','/traces',item)
    if status!=201:raise RuntimeError('opik_trace_write_http_'+str(status))
    check,readback=api('GET','/traces/'+urllib.parse.quote(item['id'],safe=''))
    if check!=200 or readback.get('project_id')!=proj or readback.get('thread_id')!=item['thread_id']:
      raise RuntimeError('opik_trace_readback_failed')
    sync_objective_scores(item,readback,proj)
    count+=1
  print('EXPORT',profile,'eligible',len(collected),'created',count,'existing',already,'project',workspace['project'])
  return count
def main():
  p=argparse.ArgumentParser()
  p.add_argument('--profile',choices=['test','zar','both'],default='zar')
  p.add_argument('--max-items',type=int,default=100)
  p.add_argument('--dry-run',action='store_true')
  p.add_argument('--scan-window-days',type=int)
  p.add_argument('--quality-items',type=int,default=0)
  p.add_argument('--fresh-window-minutes',type=int,default=120,help='Completed runs newer than this are dispatched before backfill')
  p.add_argument('--offset',type=int,help='Explicit bounded backfill offset; default rotates on each timer interval')
  p.add_argument('--workspace-root',default=WORKSPACE_ROOT,help='Configured root every native task work_dir must stay under')
  args=p.parse_args()
  if args.max_items<1 or args.max_items>250:raise RuntimeError('invalid_limit')
  if args.scan_window_days is not None and not 1<=args.scan_window_days<=30:raise RuntimeError('invalid_scan_window')
  if args.quality_items<0 or args.quality_items>args.max_items:raise RuntimeError('invalid_quality_items')
  if not 1<=args.fresh_window_minutes<=1440:raise RuntimeError('invalid_fresh_window')
  if args.offset is not None and args.offset<0:raise RuntimeError('invalid_offset')
  for profile in ['test','zar'] if args.profile=='both' else [args.profile]:
    export_one(profile,args.max_items,args.dry_run,args.scan_window_days,args.quality_items,args.offset,args.fresh_window_minutes,args.workspace_root)
if __name__=='__main__':
  try:main()
  except Exception as e:
    print('EXPORTER_ERROR',type(e).__name__,str(e)[:80],file=sys.stderr)
    sys.exit(1)
