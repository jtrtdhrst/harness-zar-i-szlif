#!/usr/bin/env python3
"""Fail-closed, metadata-only Multica -> self-hosted Opik exporter.
Reads official Multica CLI as workspace-authenticated Unix users.
Never exports prompt, model response, errors, paths, comments or credentials.
"""
import argparse,datetime,json,re,subprocess,sys,time,urllib.error,urllib.parse,urllib.request,uuid
from concurrent.futures import ThreadPoolExecutor,as_completed
from pathlib import Path
from value_metrics import price_usage, objective_scores
from admission_metrics import classify_run, admission_scores
from execution_hygiene import pairing_metrics, native_items, elapsed, scores as tool_flow_scores
CLI='/usr/local/bin/multica'
BASE='http://127.0.0.1:5173/api/v1/private'
WORKSPACES={
 'test':dict(user='multica-poc',profile=None,workspace_id='f45460f5-76a8-4c2f-b3eb-5d025a8f8726',project='multica-brutal-e2e'),
 'zar':dict(user='multica-zar',profile='zar-prod',workspace_id='28378cc8-2c3a-4f8e-af1c-63e308407b17',project='multica-zar-i-szlif')
}
SAFE_ID=re.compile(r'^[A-Z][A-Z0-9-]{1,30}-[0-9]{1,8}$')
SAFE_SESSION=re.compile(r'^(?:local-[0-9a-f]{64}|ses_[A-Za-z0-9_-]{6,100})$')
FINAL={'completed','failed','cancelled'}
API_TIMEOUT_SECONDS=12
CLI_TIMEOUT_SECONDS=35
FRESH_PROBE_LIMIT=32
FRESH_PROBE_MAX_WORKERS=4
CYCLE_DEADLINE_SECONDS=200
SYSTEMD_TIMEOUT_SECONDS=240
MAX_AGENT_COUNT=16
MAX_TASK_PAGES_PER_AGENT=6
MAX_ISSUE_PAGES=6

CYCLE_DEADLINE=None
CYCLE_PROGRESS={}
TASK_CURSOR_RE=re.compile(r'More runs available; use --before "([^"]+)"')

class CycleDeadlineExceeded(RuntimeError):
  """The exporter stopped safely before systemd's hard cycle timeout."""
  def __init__(self,reason='cycle_deadline_exhausted'):
    self.reason=reason
    super().__init__(reason)

class NativeCLIError(RuntimeError):
  def __init__(self,reason):
    self.reason=reason
    super().__init__(reason)

class RunInventoryError(RuntimeError):
  def __init__(self,reason):
    self.reason=reason
    super().__init__(reason)

def ensure_cycle_budget():
  if CYCLE_DEADLINE is not None and time.monotonic()>=CYCLE_DEADLINE:
    raise CycleDeadlineExceeded('cycle_deadline_exhausted')

def call_timeout(cap_seconds):
  """Clamp each blocking operation to the same monotonic cycle budget."""
  ensure_cycle_budget()
  if CYCLE_DEADLINE is None:return cap_seconds
  remaining=CYCLE_DEADLINE-time.monotonic()
  if remaining<=0:raise CycleDeadlineExceeded('cycle_deadline_exhausted')
  return min(cap_seconds,remaining)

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

def fresh_write_limit(limit):
  """Reserve half of each timer batch for existing-trace work and backfill."""
  if type(limit)!=int or limit<1:raise ValueError('invalid_fresh_write_limit')
  return min(limit,max(1,limit//2))

def select_fresh_indices(items,limit,when,lookup,project_id,probe_limit=FRESH_PROBE_LIMIT,max_workers=FRESH_PROBE_MAX_WORKERS):
  """Probe newest completed traces and choose only not-yet-exported runs.

  ``items`` must be sorted by completion time descending. At most probe_limit
  trace reads are made; existing trace responses are returned for reuse.
  """
  if limit<1 or probe_limit<1 or not 1<=max_workers<=4:raise ValueError('invalid_fresh_probe_window')
  candidates=items[:probe_limit]
  chosen=[];cached={};existing=[]
  with ThreadPoolExecutor(max_workers=max_workers) as pool:
    for offset in range(0,len(candidates),max_workers):
      batch=candidates[offset:offset+max_workers]
      try:results=list(pool.map(lambda item:lookup(item['id']),batch))
      except CycleDeadlineExceeded:raise
      except Exception:raise RuntimeError('fresh_trace_probe_failed')
      for item,result in zip(batch,results):
        if not isinstance(result,tuple) or len(result)!=2:
          raise RuntimeError('invalid_trace_probe_result')
        status,old=result
        if status not in (200,404):raise RuntimeError('fresh_trace_probe_http_'+str(status))
        if status==200:
          metadata=old.get('metadata') or {}
          if old.get('project_id')!=project_id or metadata.get('source_run_id')!=item['id']:
            raise RuntimeError('trace_id_conflict')
          existing.append(item['id'])
        cached[item['id']]=result
        if status==404:chosen.append(item['id'])
      if len(chosen)>=limit and existing:break
  return chosen[:limit],cached,existing

def timer_backfill_indices(total,limit,when,probe_window):
  """Select a fair rotating batch strictly outside the freshness probe set."""
  if total<0 or limit<1 or probe_window<0:raise ValueError('invalid_backfill_window')
  start=min(total,probe_window)
  remaining=total-start
  if not remaining:return []
  count=min(limit,remaining)
  offset=timer_rotation_offset(remaining,count,when)
  return [start+(offset+i)%remaining for i in range(count)]

def select_existing_for_enrichment(existing_ids,when):
  """Rotate one already-exported recent run for opportunistic reconciliation."""
  if not existing_ids:return None
  if when.tzinfo is None:raise ValueError('naive_timer_clock')
  return existing_ids[int(when.timestamp()//300)%len(existing_ids)]

def timer_cycle_indices(items,fresh_ids,existing_ids,limit,when,probe_window):
  """Prioritize fresh writes, then one recent reconciliation, then backfill."""
  index_by_id={item['id']:i for i,item in enumerate(items)}
  selected=[index_by_id[trace_id] for trace_id in fresh_ids]
  if len(selected)>limit:raise ValueError('fresh_selection_exceeds_limit')
  remaining=limit-len(selected)
  if remaining and existing_ids:
    selected.append(index_by_id[select_existing_for_enrichment(existing_ids,when)])
    remaining-=1
  if remaining:
    selected.extend(timer_backfill_indices(len(items),remaining,when,probe_window))
  if len(selected)!=len(set(selected)):raise RuntimeError('duplicate_timer_selection')
  return selected

def cli(workspace,*args,with_stderr=False):
  command=['runuser','-u',workspace['user'],'--',CLI]
  if workspace['profile']:command+=['--profile',workspace['profile']]
  command+=list(args)+['--output','json']
  try:p=subprocess.run(command,capture_output=True,text=True,timeout=call_timeout(CLI_TIMEOUT_SECONDS))
  except subprocess.TimeoutExpired:
    ensure_cycle_budget()
    raise CycleDeadlineExceeded('multica_cli_timeout')
  ensure_cycle_budget()
  if p.returncode!=0:
    match=re.search(r'\b(401|403)\b',p.stderr or '')
    raise NativeCLIError('multica_http_'+match.group(1) if match else 'multica_cli_unavailable')
  result=json.loads(p.stdout)
  ensure_cycle_budget()
  return (result,p.stderr or '') if with_stderr else result
def api(method,path,body=None):
  data=None if body is None else json.dumps(body,separators=(',',':')).encode()
  req=urllib.request.Request(BASE+path,data=data,method=method,headers={'Content-Type':'application/json','Accept':'application/json'})
  try:
    with urllib.request.urlopen(req,timeout=call_timeout(API_TIMEOUT_SECONDS)) as r:
      raw=r.read(400000)
      ensure_cycle_budget()
      result=json.loads(raw) if raw else {}
      ensure_cycle_budget()
      return r.status,result
  except urllib.error.HTTPError as e:
    ensure_cycle_budget()
    e.close();return e.code,{}
  except (TimeoutError,urllib.error.URLError) as e:
    ensure_cycle_budget()
    raise CycleDeadlineExceeded('opik_request_timeout') from e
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
    if d:usage.append(d)
  attempt=run.get('attempt')
  result=run.get('result')
  candidate=result.get('session_id') if isinstance(result,dict) else None
  sdk_thread_id=candidate if isinstance(candidate,str) and SAFE_SESSION.fullmatch(candidate) else None
  meta=dict(origin='multica',source='official_cli',payload_exported=False,source_workspace_id=workspace['workspace_id'],
     source_issue_id=issue_id,source_run_id=run_id,source_project_id=project_id,agent_id=agent_id,runtime_id=runtime_id,
     run_status=status,attempt=attempt if type(attempt)==int else None,
     usage_token_counts=usage)
  for key,first,last in (
      ('queue_wait_seconds',run.get('created_at'),run.get('started_at')),
      ('dispatch_to_start_seconds',run.get('dispatched_at'),run.get('started_at')),
      ('run_elapsed_seconds',run.get('started_at'),run.get('completed_at'))):
    delta=elapsed(first,last)
    if delta is not None:meta[key]=delta
  meta.update(price_usage(meta,created))
  meta.update(classify_run(run))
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

def next_task_cursor(stderr):
  match=TASK_CURSOR_RE.search(stderr or '')
  return match.group(1) if match else None

def collect_terminal_runs(workspace,scan_window_days=None):
  """Collect bounded workspace runs by agent, then join only owned issues.

  Agent task pages replace one issue-runs subprocess per issue. The page cap is
  explicit: anything beyond it is reported incomplete, never called complete.
  """
  issues={};incomplete={}
  cutoff=(datetime.datetime.now(datetime.timezone.utc)-datetime.timedelta(days=scan_window_days)
          if scan_window_days is not None else None)
  bounds_now=datetime.datetime.now(datetime.timezone.utc).isoformat().replace('+00:00','Z')
  issue_bounds=['--updated-since','1970-01-01T00:00:00Z','--updated-until',bounds_now]
  requests=[(('issue',page),('issue','list','--limit','100','--offset',str(page*100),
             *issue_bounds,'--fields','id,identifier,workspace_id,status,project_id'))
            for page in range(MAX_ISSUE_PAGES)]
  requests.append((('agents',None),('agent','list')))
  def fetch_index(key,args):
    try:return key,cli(workspace,*args),None
    except CycleDeadlineExceeded as exc:
      if exc.reason=='cycle_deadline_exhausted':raise
      return key,None,exc.reason
    except NativeCLIError as exc:return key,None,exc.reason
    except Exception:return key,None,'multica_cli_unavailable'
  index_results={}
  with ThreadPoolExecutor(max_workers=min(FRESH_PROBE_MAX_WORKERS,len(requests))) as pool:
    futures=[pool.submit(fetch_index,key,args) for key,args in requests]
    for future in as_completed(futures):
      key,result,error=future.result()
      index_results[key]=(result,error)
  agent_response=None
  for key,_ in requests:
    result,error=index_results[key]
    if key[0]=='agents':
      if error is not None:raise RunInventoryError('agent_list_'+error)
      agent_response=result
      continue
    page=key[1]
    if error is not None:
      name='issue_page_'+str(page)+'_'+error
      incomplete[name]=incomplete.get(name,0)+1
      continue
    if not isinstance(result,dict) or not isinstance(result.get('issues'),list) or type(result.get('has_more'))!=bool:
      incomplete['issue_page_invalid']=incomplete.get('issue_page_invalid',0)+1
      continue
    if page==MAX_ISSUE_PAGES-1 and result['has_more']:
      incomplete['issue_page_cap']=incomplete.get('issue_page_cap',0)+1
    for issue in result['issues']:
      if not isinstance(issue,dict):
        incomplete['invalid_issue_record']=incomplete.get('invalid_issue_record',0)+1
        continue
      if issue.get('workspace_id')!=workspace['workspace_id']:
        raise RunInventoryError('cross_workspace_issue_rejected')
      try:issue_id=safe_uuid(issue['id'])
      except (KeyError,TypeError,ValueError):
        incomplete['invalid_issue_id']=incomplete.get('invalid_issue_id',0)+1
        continue
      issues[issue_id]=issue

  agents=[]
  for agent in native_items(agent_response):
    if not isinstance(agent,dict):
      incomplete['invalid_agent_record']=incomplete.get('invalid_agent_record',0)+1
      continue
    if agent.get('workspace_id')!=workspace['workspace_id']:
      incomplete['agent_workspace_mismatch']=incomplete.get('agent_workspace_mismatch',0)+1
      continue
    try:agent_id=safe_uuid(agent['id'])
    except (KeyError,TypeError,ValueError):
      incomplete['invalid_agent_id']=incomplete.get('invalid_agent_id',0)+1
      continue
    agents.append(agent_id)
  agents=sorted(set(agents))
  if not agents:raise RunInventoryError('no_workspace_agents')
  if len(agents)>MAX_AGENT_COUNT:
    incomplete['agent_count_cap']=len(agents)-MAX_AGENT_COUNT
    agents=agents[:MAX_AGENT_COUNT]

  collected={};identity_by_id={};conflicted=set();pending_cursors=0
  cursors={agent_id:None for agent_id in agents}
  active=set(agents)
  def fetch_agent_page(agent_id,before):
    args=['agent','tasks',agent_id,'--limit','200']
    if before is not None:args+=['--before',before]
    try:return agent_id,cli(workspace,*args,with_stderr=True),None
    except CycleDeadlineExceeded as exc:
      if exc.reason=='cycle_deadline_exhausted':raise
      return agent_id,None,exc.reason
    except NativeCLIError as exc:return agent_id,None,exc.reason
    except Exception:return agent_id,None,'agent_tasks_unavailable'
  for page in range(MAX_TASK_PAGES_PER_AGENT):
    if not active:break
    page_results={}
    with ThreadPoolExecutor(max_workers=min(FRESH_PROBE_MAX_WORKERS,len(active))) as pool:
      futures=[pool.submit(fetch_agent_page,agent_id,cursors[agent_id]) for agent_id in active]
      for future in as_completed(futures):
        agent_id,response,error=future.result()
        page_results[agent_id]=(response,error)
    next_active=set()
    for agent_id in sorted(active):
      response,error=page_results[agent_id]
      if error is not None:
        key='agent_tasks_'+error
        incomplete[key]=incomplete.get(key,0)+1
        continue
      response,stderr=response
      rows=native_items(response)
      if not isinstance(rows,list):
        incomplete['agent_tasks_invalid_page']=incomplete.get('agent_tasks_invalid_page',0)+1
        continue
      for raw in rows:
        if not isinstance(raw,dict) or raw.get('status') not in FINAL:continue
        try:
          run_id=safe_uuid(raw['id']);run_agent_id=safe_uuid(raw['agent_id'])
          issue_id=safe_uuid(raw['issue_id'])
        except (KeyError,TypeError,ValueError):
          incomplete['invalid_terminal_run_identity']=incomplete.get('invalid_terminal_run_identity',0)+1
          continue
        if run_agent_id!=agent_id:
          incomplete['agent_task_identity_mismatch']=incomplete.get('agent_task_identity_mismatch',0)+1
          continue
        try:completed_at=iso(raw.get('completed_at'))
        except Exception:
          incomplete['terminal_run_invalid_completion_time']=incomplete.get('terminal_run_invalid_completion_time',0)+1
          continue
        if not completed_at:
          incomplete['terminal_run_missing_completion_time']=incomplete.get('terminal_run_missing_completion_time',0)+1
          continue
        if cutoff is not None and completed_at<cutoff.isoformat().replace('+00:00','Z'):
          continue
        issue=issues.get(issue_id)
        if issue is None:
          incomplete['missing_workspace_issue']=incomplete.get('missing_workspace_issue',0)+1
          continue
        run=dict(raw)
        if run.get('workspace_id') not in (None,workspace['workspace_id']):
          incomplete['cross_workspace_run_rejected']=incomplete.get('cross_workspace_run_rejected',0)+1
          continue
        # Workspace ownership is established by both the listed agent and
        # issue before the native task record is normalized for run_payload.
        run['workspace_id']=workspace['workspace_id']
        identity=(run_agent_id,issue_id,run.get('status'),run.get('completed_at'),
                  run.get('started_at'),run.get('created_at'),run.get('dispatched_at'),run.get('attempt'))
        if run_id in conflicted:continue
        if run_id in identity_by_id:
          if identity_by_id[run_id]!=identity:
            collected.pop(run_id,None);conflicted.add(run_id)
            incomplete['conflicting_duplicate_run_id']=incomplete.get('conflicting_duplicate_run_id',0)+1
          continue
        identity_by_id[run_id]=identity
        try:item=run_payload(run,issue,workspace)
        except Exception:
          incomplete['invalid_terminal_run_metadata']=incomplete.get('invalid_terminal_run_metadata',0)+1
          continue
        if item is not None:collected[run_id]=item
      following=next_task_cursor(stderr)
      if following is None:
        if 'More runs available' in (stderr or ''):
          incomplete['task_cursor_unparseable']=incomplete.get('task_cursor_unparseable',0)+1
        continue
      if following==cursors[agent_id]:
        incomplete['task_cursor_repeated']=incomplete.get('task_cursor_repeated',0)+1
        continue
      if page==MAX_TASK_PAGES_PER_AGENT-1:
        pending_cursors+=1
        incomplete['agent_task_page_cap']=incomplete.get('agent_task_page_cap',0)+1
        continue
      cursors[agent_id]=following
      next_active.add(agent_id)
    active=next_active
  ordered=sorted(collected.values(),key=lambda item:item['end_time'],reverse=True)
  return ordered,incomplete,pending_cursors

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
  if not session:return {}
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
  if total>50 or len(candidates)!=total:
    return dict(sdk_join_state='too_many_or_truncated',sdk_joined_trace_count=0)
  expected={key:item['metadata'].get(key) for key in (
    'source_workspace_id','source_project_id','source_project_name',
    'source_issue_id','source_run_id','agent_id','runtime_id')}
  # Two-phase validation: a late conflicting record must not cause partial writes.
  validated=[]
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
  return dict(sdk_join_state='matched' if attributed else 'pending',
              sdk_joined_trace_count=attributed)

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

def export_one(profile,limit,dry,scan_window_days=None,quality_items=0,offset=0):
  workspace=WORKSPACES[profile]
  try:
    visible=cli(workspace,'workspace','list')
  except CycleDeadlineExceeded:
    raise
  except RuntimeError as e:
    if isinstance(e,CycleDeadlineExceeded):raise
    print('SKIP',profile,'reason=owner_auth_unavailable' if profile=='zar' else 'reason=test_cli_unavailable')
    return 0
  except Exception:
    print('SKIP',profile,'reason=owner_auth_unavailable' if profile=='zar' else 'reason=test_cli_unavailable')
    return 0
  if not any(x.get('id')==workspace['workspace_id'] for x in native_items(visible)):raise RuntimeError('wrong_workspace_auth')
  try:collected,inventory_incomplete,pending_cursors=collect_terminal_runs(workspace,scan_window_days)
  except RunInventoryError as e:
    print('EXPORT_PARTIAL',profile,'confirmed_created',CYCLE_PROGRESS.get('confirmed_created',0),
          'reason='+e.reason,'next_tick=retry_bounded_inventory',file=sys.stderr)
    return 75
  CYCLE_PROGRESS['inventory_incomplete']=inventory_incomplete
  CYCLE_PROGRESS['pending_cursors']=pending_cursors
  incomplete_summary=','.join(f'{reason}:{count}' for reason,count in sorted(inventory_incomplete.items())) or 'none'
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
  if dry:
    if inventory_incomplete:
      print('DRY_RUN_PARTIAL',profile,'eligible',len(collected),'incomplete_reasons',len(inventory_incomplete),
            'inventory='+incomplete_summary,'pending_cursors',pending_cursors,file=sys.stderr)
      return 75
    print('DRY_RUN',profile,'eligible',len(collected),'planned_max',limit)
    return 0
  proj=ensure_project(workspace['project'])
  prechecked={}
  if offset is None:
    # Probe the newest completions first. Reuse those GETs below, and use any
    # unused write capacity for a separate fair historical backfill batch.
    now=datetime.datetime.now(datetime.timezone.utc)
    fresh_ids,prechecked,existing_ids=select_fresh_indices(
      collected,fresh_write_limit(limit),now,
      lambda trace_id: api('GET','/traces/'+urllib.parse.quote(trace_id,safe='')),
      proj)
    batch_indices=timer_cycle_indices(
      collected,fresh_ids,existing_ids,limit,now,min(FRESH_PROBE_LIMIT,len(collected)))
  else:
    batch_indices=range(offset,min(len(collected),offset+limit))
  count=0;already=0
  session_frequency={}
  for entry in collected:
    thread=entry['metadata'].get('sdk_thread_id')
    if thread:session_frequency[thread]=session_frequency.get(thread,0)+1
  quality_remaining=quality_items
  for index in batch_indices:
    ensure_cycle_budget()
    item=collected[index]
    status,old=prechecked.get(item['id']) or api('GET','/traces/'+urllib.parse.quote(item['id'],safe=''))
    if status==200 and (old.get('project_id')!=proj or (old.get('metadata') or {}).get('source_run_id')!=item['id']):
      raise RuntimeError('trace_id_conflict')
    prior_meta=old.get('metadata') or {} if status==200 else {}
    thread=item['metadata'].get('sdk_thread_id')
    item['metadata'].update(correlate_sdk_traces(item,proj,session_unique=(not thread or session_frequency.get(thread,0)==1)))
    if quality_remaining and (prior_meta.get('tool_flow_state')!='measured' or 'repeated_tool_name_calls' not in prior_meta or prior_meta.get('retrieval_telemetry_version')!=1):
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
        patch_status,_=api('PATCH','/traces/'+urllib.parse.quote(item['id'],safe=''),{'project_id':proj,'metadata':updated})
        if patch_status not in (200,204):raise RuntimeError('opik_trace_metadata_patch_http_'+str(patch_status))
        verify_status,verify=api('GET','/traces/'+urllib.parse.quote(item['id'],safe=''))
        if verify_status!=200 or any((verify.get('metadata') or {}).get(k)!=v for k,v in requested_meta.items()):
          raise RuntimeError('opik_trace_metadata_patch_verify_failed')
      sync_objective_scores(item,old,proj)
      already+=1
      if CYCLE_PROGRESS:
        CYCLE_PROGRESS['confirmed_created']=count
        CYCLE_PROGRESS['confirmed_existing']=already
        CYCLE_PROGRESS['processed']=count+already
      continue
    if status!=404:raise RuntimeError('opik_trace_read_http_'+str(status))
    status,_=api('POST','/traces',item)
    if status!=201:raise RuntimeError('opik_trace_write_http_'+str(status))
    check,readback=api('GET','/traces/'+urllib.parse.quote(item['id'],safe=''))
    if check!=200 or readback.get('project_id')!=proj or readback.get('thread_id')!=item['thread_id']:
      raise RuntimeError('opik_trace_readback_failed')
    sync_objective_scores(item,readback,proj)
    count+=1
    if CYCLE_PROGRESS:
      CYCLE_PROGRESS['confirmed_created']=count
      CYCLE_PROGRESS['confirmed_existing']=already
      CYCLE_PROGRESS['processed']=count+already
  ensure_cycle_budget()
  if CYCLE_PROGRESS:
    CYCLE_PROGRESS['confirmed_created']=count
    CYCLE_PROGRESS['confirmed_existing']=already
    CYCLE_PROGRESS['processed']=count+already
  if inventory_incomplete:
    CYCLE_PROGRESS['confirmed_created']=count
    CYCLE_PROGRESS['confirmed_existing']=already
    CYCLE_PROGRESS['processed']=count+already
    print('EXPORT_PARTIAL',profile,'confirmed_created',count,'confirmed_existing',already,
          'processed',count+already,'incomplete_reasons',len(inventory_incomplete),
          'inventory='+incomplete_summary,'pending_cursors',pending_cursors,'reason=run_inventory_incomplete',
          'next_tick=retry_bounded_inventory',file=sys.stderr)
    return 75
  print('EXPORT',profile,'eligible',len(collected),'created',count,'existing',already,'project',workspace['project'])
  return count
def main():
  p=argparse.ArgumentParser()
  p.add_argument('--profile',choices=['test','zar','both'],default='zar')
  p.add_argument('--max-items',type=int,default=100)
  p.add_argument('--dry-run',action='store_true')
  p.add_argument('--scan-window-days',type=int)
  p.add_argument('--quality-items',type=int,default=0)
  p.add_argument('--offset',type=int,help='Explicit bounded backfill offset; default rotates on each timer interval')
  args=p.parse_args()
  if args.max_items<1 or args.max_items>250:raise RuntimeError('invalid_limit')
  if args.scan_window_days is not None and not 1<=args.scan_window_days<=30:raise RuntimeError('invalid_scan_window')
  if args.quality_items<0 or args.quality_items>args.max_items:raise RuntimeError('invalid_quality_items')
  if args.offset is not None and args.offset<0:raise RuntimeError('invalid_offset')
  global CYCLE_DEADLINE,CYCLE_PROGRESS
  CYCLE_DEADLINE=time.monotonic()+CYCLE_DEADLINE_SECONDS
  for profile in ['test','zar'] if args.profile=='both' else [args.profile]:
    CYCLE_PROGRESS={'profile':profile,'confirmed_created':0,'confirmed_existing':0,'processed':0}
    try:
      result=export_one(profile,args.max_items,args.dry_run,args.scan_window_days,args.quality_items,args.offset)
      if result==75:return 75
    except CycleDeadlineExceeded as e:
      print('EXPORT_PARTIAL',profile,'confirmed_created',CYCLE_PROGRESS['confirmed_created'],
            'confirmed_existing',CYCLE_PROGRESS['confirmed_existing'],'processed',CYCLE_PROGRESS['processed'],
            'reason='+e.reason,'next_tick=resume_idempotently',file=sys.stderr)
      return 75
  return 0
if __name__=='__main__':
  try:sys.exit(main())
  except Exception as e:
    print('EXPORTER_ERROR',type(e).__name__,str(e)[:80],file=sys.stderr)
    sys.exit(1)
