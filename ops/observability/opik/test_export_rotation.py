#!/usr/bin/env python3
"""Bounded backfill rotation regressions; no external services required."""
from contextlib import redirect_stdout
from io import StringIO
from unittest.mock import patch
import export
from export import rotation_offset, issue_scan_batch

def test_rotation_covers_every_item():
    total, limit = 17, 5
    seen = set()
    for slot in range(total - limit + 1):
        offset = rotation_offset(total, limit, slot)
        seen.update(range(offset, min(total, offset + limit)))
    assert seen == set(range(total))

def test_rotation_bounds_small_or_empty_sets():
    assert rotation_offset(0, 40, 999) == 0
    assert rotation_offset(3, 40, 999) == 0
    assert rotation_offset(6, 4, 2) == 2

def test_rotation_rejects_invalid_inputs():
    for args in ((-1, 4, 0), (4, 0, 0), (4, 2, -1), (True, 2, 0)):
        try:
            rotation_offset(*args)
        except ValueError:
            pass
        else:
            raise AssertionError(f'accepted invalid rotation input: {args!r}')

def test_main_default_offset_reaches_rotation_without_network():
    workspace = export.WORKSPACES['test']
    calls = []
    real_rotation = export.rotation_offset
    def observed_rotation(total, limit, slot):
        calls.append((total, limit))
        return real_rotation(total, limit, slot)
    def fake_cli(_workspace, *args):
        if args[:2] == ('workspace', 'list'):
            return [{'id': workspace['workspace_id']}]
        if args[:2] == ('issue', 'list'):
            return {'issues': [], 'has_more': False}
        raise AssertionError(f'unexpected CLI call: {args!r}')
    with patch.object(export.sys, 'argv', ['export.py', '--profile', 'test', '--max-items', '1', '--dry-run']), \
         patch.object(export, 'cli', side_effect=fake_cli), \
         patch.object(export, 'rotation_offset', side_effect=observed_rotation), \
         redirect_stdout(StringIO()):
        export.main()
    assert calls == [(0, 1)]

def test_main_rejects_explicit_negative_offset():
    with patch.object(export.sys, 'argv', ['export.py', '--profile', 'test', '--offset', '-1']):
        try:
            export.main()
        except RuntimeError as exc:
            assert str(exc) == 'invalid_offset'
        else:
            raise AssertionError('explicit negative offset was accepted')

def test_bounded_issue_scan_covers_all_without_duplicate_per_tick():
    issues=list(range(53))
    seen=set()
    for slot in range(4):
        selected=issue_scan_batch(issues,20,slot)
        assert len(selected)==20
        assert len(set(selected))==20
        seen.update(selected)
    assert seen==set(issues)
    assert issue_scan_batch([],20,1)==[]
    assert issue_scan_batch(issues[:2],20,1)==issues[:2]

def test_bounded_issue_scan_rejects_bad_inputs():
    for args in (([],0,1), ([],2,-1), ([],True,0), ('not a list',2,1)):
        try:issue_scan_batch(*args)
        except ValueError:pass
        else:raise AssertionError(f'accepted bad issue scan input {args!r}')

def test_export_scans_at_most_budget_and_denies_foreign_issue():
    workspace=export.WORKSPACES['test']
    issues=[dict(id=str(n),identifier=f'ZARI-{n}',workspace_id=workspace['workspace_id'],project_id=None) for n in range(53)]
    calls=[]
    def cli(_workspace,*args):
        if args[:2]==('workspace','list'):return [{'id':workspace['workspace_id']}]
        if args[:2]==('issue','list'):return {'issues':issues,'has_more':False}
        if args[:2]==('issue','runs'):
            calls.append(args[2])
            return []
        raise AssertionError(args)
    with patch.object(export,'cli',side_effect=cli),redirect_stdout(StringIO()):
        export.export_one('test',10,True,issue_scan_limit=20)
    assert len(calls)==20 and len(set(calls))==20
    issues[0]['workspace_id']='foreign'
    with patch.object(export,'cli',side_effect=cli),redirect_stdout(StringIO()):
        try:export.export_one('test',10,True,issue_scan_limit=20)
        except RuntimeError as err:assert str(err)=='cross_workspace_issue_rejected'
        else:raise AssertionError('foreign issue not rejected')

def test_partial_issue_scan_blocks_unproven_sdk_session_join():
    import uuid
    workspace=export.WORKSPACES['test']
    project_id=str(uuid.UUID(int=301))
    opik_id=str(uuid.UUID(int=302))
    agent_id=str(uuid.UUID(int=303))
    issues=[dict(id=str(uuid.UUID(int=i+1)),identifier=f'ZARI-{i+1}',
                 workspace_id=workspace['workspace_id'],project_id=project_id)
            for i in range(53)]
    session='local-'+'a'*64
    run=dict(id=str(uuid.UUID(int=304)),agent_id=agent_id,
             workspace_id=workspace['workspace_id'],status='completed',
             started_at='2026-11-30T00:00:00Z',
             completed_at='2026-11-30T00:03:00Z',result={'session_id':session})
    calls=[]
    created={}
    def cli(_workspace,*args):
        if args[:2]==('workspace','list'):return [{'id':workspace['workspace_id']}]
        if args[:2]==('issue','list'):return {'issues':issues,'has_more':False}
        if args[:2]==('issue','runs'):
            calls.append(args[2])
            if args[2]==issues[35]['id']:
                raise AssertionError('unselected duplicate session issue was scanned')
            return [run] if args[2]==issues[0]['id'] else []
        if args[:2]==('project','list'):
            return [{'id':project_id,'workspace_id':workspace['workspace_id'],'title':'Isolated test'}]
        raise AssertionError(args)
    def api(method,path,body=None):
        if method=='GET' and path=='/projects?size=100':
            return 200,{'content':[{'id':opik_id,'name':workspace['project']}]}
        if method=='GET' and path=='/traces/'+run['id']:
            return (200,created) if created else (404,{})
        if method=='POST' and path=='/traces':
            created.update(dict(body,project_id=opik_id))
            return 201,{}
        raise AssertionError('unapproved Opik request '+method+' '+path)
    with patch.object(export,'cli',side_effect=cli), \
         patch.object(export,'api',side_effect=api), \
         patch.object(export,'issue_scan_batch',side_effect=lambda xs,n,t: xs[:20]), \
         patch.object(export,'sync_objective_scores',return_value=None), \
         redirect_stdout(StringIO()):
        assert export.export_one('test',10,False,issue_scan_limit=20)==1
    assert len(calls)==20 and len(set(calls))==20
    assert created['metadata']['sdk_join_state']=='ambiguous_native_session'
    assert created['metadata']['sdk_joined_trace_count']==0

if __name__ == '__main__':
    test_rotation_covers_every_item()
    test_rotation_bounds_small_or_empty_sets()
    test_rotation_rejects_invalid_inputs()
    test_main_default_offset_reaches_rotation_without_network()
    test_main_rejects_explicit_negative_offset()
    test_bounded_issue_scan_covers_all_without_duplicate_per_tick()
    test_bounded_issue_scan_rejects_bad_inputs()
    test_export_scans_at_most_budget_and_denies_foreign_issue()
    test_partial_issue_scan_blocks_unproven_sdk_session_join()
    print('BOUNDED_BACKFILL_ROTATION_TESTS PASS (9)')