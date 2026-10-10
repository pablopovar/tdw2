"""Contract and migration regressions against isolated SA case data."""
import copy
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
VERSION = 1


class ProtocolTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='tdw-protocol-')
        self.addCleanup(self.temporary.cleanup)
        self.work = Path(self.temporary.name)
        config = json.loads((ROOT / 'config/tdw.conf.json').read_text())
        config['paths'].update(workspace=str(self.work), cases=str(self.work / 'cases'),
                               chat_db=str(self.work / 'chat.sqlite'),
                               sa_search_db=str(self.work / 'search.sqlite'))
        config['sa']['transfer_dir'] = str(self.work / 'transfers')
        self.config_path = self.work / 'tdw.conf.json'
        self.config_path.write_text(json.dumps(config))
        self.env = {**os.environ, 'TDW_CONFIG': str(self.config_path),
                    'PYTHONDONTWRITEBYTECODE': '1'}
        self.case = 'Demo'
        base = self.work / 'cases' / self.case
        self.text = base / '03_processing' / '034_text_concatenated'
        self.text.mkdir(parents=True)
        (base / '01_uploaded_records').mkdir()
        (base / '05_debug').mkdir()
        (self.text / 'a.txt').write_text('Relationship to deceased\nFall reported\nHip pain noted\n'
                                          'Hippo and fallen together\nFall, hip\n')
        (self.text / 'b.txt').write_text('No fall documented\nCare plan hip precaution\n')

    def direct(self, action, args, case=None):
        request = {'version': VERSION, 'case': case or self.case, 'args': args}
        proc = subprocess.run([str(ROOT / 'sa' / 'actions' / action)],
                              input=json.dumps(request), text=True, capture_output=True, env=self.env)
        return proc, json.loads(proc.stdout)

    def tdw(self, action, args, case=None):
        code = ('import json; from sa.dispatcher import execute; '
                'print(json.dumps(execute(%r, %r)))' %
                (case or self.case, {'action': action, 'args': args}))
        proc = subprocess.run(['python3', '-c', code], cwd=ROOT,
                              text=True, capture_output=True, env=self.env)
        if proc.returncode:
            raise AssertionError(proc.stderr)
        return json.loads(proc.stdout)

    def test_contracts_and_standalone_parity(self):
        requests = [
            ('list-files', {}), ('find', {'text': 'fall'}),
            ('find-any', {'terms': ['fall', 'hip']}),
            ('find-all', {'terms': ['fall', 'hip']}),
            ('find-sequence', {'terms': ['fall', 'hip']}),
            ('find-lines', {'terms': ['fall', 'hip'], 'before': 0, 'after': 0}),
            ('find-near', {'terms': ['fall', 'hip'], 'before': 0, 'after': 0, 'max_gap_lines': 1}),
            ('word-context', {'text': 'fall'}),
            ('match-word-files', {'text': 'fall'}),
            ('read-range', {'file': 'a.txt', 'start': 2, 'end': 3}),
            ('read-ranges', {'ranges': [{'file': 'a.txt', 'start': 2, 'end': 3},
                                       {'file': 'b.txt', 'start': 1, 'end': 2}]}),
            ('case-inventory', {}), ('processing-log', {}),
        ]
        for action, args in requests:
            with self.subTest(action=action):
                proc, direct = self.direct(action, args)
                self.assertEqual(proc.returncode, 0, direct)
                via_tdw = self.tdw(action, args)
                self.assertEqual(direct, via_tdw)
        first = self.tdw('list-files', {})['records'][0]
        for action, args in [('document-link', {'file': first['file']}),
                             ('document-chunk', {'document_id': first['document_id']})]:
            with self.subTest(action=action):
                self.assertEqual(self.direct(action, args)[1], self.tdw(action, args))
        run_proc, run = self.direct('start-search', {'terms': ['fall', 'hip'], 'before': 0, 'after': 0})
        self.assertEqual(run_proc.returncode, 0)
        via_tdw = self.tdw('start-search', {'terms': ['fall', 'hip'], 'before': 0, 'after': 0})
        self.assertEqual(run['total_matching_lines'], via_tdw['total_matching_lines'])
        self.assertEqual(run['files_searched'], via_tdw['files_searched'])
        self.assertEqual([x['matching_line'] for x in run['records']],
                         [x['matching_line'] for x in via_tdw['records']])
        for action in ('search-batch', 'search-coverage'):
            args = {'run_id': run['run_id']}
            self.assertEqual(self.direct(action, args)[1], self.tdw(action, args))

    def test_fall_hip_whole_word_and_proximity(self):
        lines = self.tdw('find-lines', {'terms': ['hip'], 'file': 'a.txt',
                                        'before': 0, 'after': 0})
        self.assertEqual([x['match_line'] for x in lines['records']], [3, 5])
        near = self.tdw('find-near', {'terms': ['fall', 'hip'], 'file': 'a.txt',
                                     'before': 0, 'after': 0, 'max_gap_lines': 1})
        self.assertEqual(near['total_proximity_pairs'], 2)
        self.assertEqual([x['citation'] for x in near['records']],
                         ['[a.txt:L2-L3]', '[a.txt:L5-L5]'])
        self.assertNotIn('Hippo', json.dumps(near['records']))

    def test_errors_and_nested_requests(self):
        proc, error = self.direct('find', {'text': ''})
        self.assertNotEqual(proc.returncode, 0)
        self.assertEqual(error['status'], 'error')
        self.assertEqual(error['version'], VERSION)
        code = ("from sa.dispatcher import execute; "
                "execute('Demo', {'action':'find','args':{'text':''}})")
        rejected = subprocess.run(['python3', '-c', code], cwd=ROOT, env=self.env,
                                  capture_output=True, text=True)
        self.assertNotEqual(rejected.returncode, 0)
        self.assertIn(error['error'], rejected.stderr)
        args = {'action': 'find', 'args': {'text': 'fall', 'limit': 1}}
        self.assertEqual(self.direct('find', args)[1]['total_occurrences'],
                         self.tdw('find', args)['total_occurrences'])

    def test_lifecycle_and_permalinks(self):
        direct_case = self.direct('create-case', {}, 'NewCase')[1]
        tdw_case = self.tdw('create-case', {}, 'SecondCase')
        self.assertEqual(direct_case['status'], tdw_case['status'])
        transfer = self.work / 'transfers'
        transfer.mkdir()
        transfer_id = 'a' * 32
        second_id = 'b' * 32
        (transfer / transfer_id).write_text('Fall observed in April.\n')
        (transfer / second_id).write_text('Fall observed in April.\n')
        uploaded = self.direct('upload-document',
                               {'name': 'record.txt', 'transfer_id': transfer_id}, 'NewCase')[1]
        uploaded_via_tdw = self.tdw('upload-document',
                                    {'name': 'record.txt', 'transfer_id': second_id}, 'SecondCase')
        self.assertEqual(uploaded['bytes'], uploaded_via_tdw['bytes'])
        self.assertEqual(uploaded['processed'], uploaded_via_tdw['processed'])
        processed = self.direct('process-case', {}, 'NewCase')[1]
        processed_via_tdw = self.tdw('process-case', {}, 'SecondCase')
        self.assertEqual(processed['status'], 'ok')
        self.assertEqual(processed['searchable_files'], processed_via_tdw['searchable_files'])
        self.assertEqual(processed['warnings'], processed_via_tdw['warnings'])
        before = self.direct('document-link', {'file': 'record.txt'}, 'NewCase')[1]['permalink']
        processed_again = self.tdw('process-case', {}, 'NewCase')
        self.assertEqual(processed_again['status'], 'ok')
        after = self.tdw('document-link', {'file': 'record.txt'}, 'NewCase')['permalink']
        self.assertEqual(before, after)
        self.assertEqual(self.tdw('case-inventory', {}, 'NewCase')['searchable_files'], 1)

    def test_all_cases_are_managed_and_deletable(self):
        base = self.work / 'cases' / self.case
        registry = base / '07_documents' / 'permalinks.sqlite'
        registry.parent.mkdir()
        with sqlite3.connect(registry) as db:
            db.execute('CREATE TABLE documents(document_id TEXT PRIMARY KEY, source_key TEXT UNIQUE)')
            db.execute('INSERT INTO documents VALUES(?,?)', ('a' * 32, 'a.txt'))
            db.execute('INSERT INTO documents VALUES(?,?)', ('b' * 32, 'b.txt'))
        before = registry.stat().st_mtime_ns
        inventory = self.tdw('case-inventory', {})
        self.assertNotIn('read_only', inventory)
        self.assertEqual(inventory['documents'][0]['document_id'], 'a' * 32)
        self.assertEqual(registry.stat().st_mtime_ns, before)
        deleted = self.tdw('delete-case', {})
        self.assertEqual(deleted['case_deleted'], self.case)
        self.assertFalse(base.exists())
        self.assertNotIn(self.case, self.tdw('case-inventory', {'list_cases': True})['cases'])
        recreated = self.tdw('create-case', {})
        self.assertEqual(recreated['case_created'], self.case)
        self.assertTrue(base.is_dir())

    def test_new_action_and_member_are_discovered(self):
        action_dir = self.work / 'actions'
        action_dir.mkdir()
        action = action_dir / 'ping'
        action.write_text('#!/usr/bin/env python3\nimport json,sys\nr=json.load(sys.stdin)\n'
                          'print(json.dumps(dict(version=r["version"],status="ok",action="ping",'
                          'case=r["case"],request={"action":"ping","args":r["args"]},pong=True)))\n')
        action.chmod(0o755)
        (action_dir / 'ping.json').write_text(json.dumps({
            'version': VERSION, 'name': 'ping', 'visibility': 'chat',
            'description': 'Echo a safe result.', 'args': {'fields': {}, 'optional': {},
            'defaults': {}, 'example': {}}, 'result': {'pong': 'boolean'}, 'notify_members': True}))
        member_dir = self.work / 'ai-staff'
        member_dir.mkdir()
        member = json.loads((ROOT / 'ai-staff' / 'detective.json').read_text())
        member.update(id='observer', display_name='Observer', events=['sa.result'],
                      request_events=[], action_delivery={}, can_request_actions=False, permitted_requests=[])
        (member_dir / 'observer.json').write_text(json.dumps(member))
        code = '''
import json
from pathlib import Path
from unittest.mock import patch
import sa.dispatcher as sa
import ai_staff
import chat_members
import server
sa.ACTIONS_DIR = Path(%r)
ai_staff.DIRECTORY = Path(%r)
assert 'ping' in sa.contracts()
assert 'ping' in server.public_actions()
assert sa.execute('Demo', {'action':'ping','args':{}})['pong']
members = ai_staff.load_members()
assert list(members) == ['observer']
chat_members.MEMBERS = members
with patch.object(chat_members, 'invoke', return_value={'text':'Observed.', 'action':'', 'args':{}}):
    output = []
    chat_members.dispatch('Demo', 'sa.result',
        lambda case: [{'id':1,'speaker':'SA','body':{'pong':True}}],
        lambda case,speaker,body: output.append((speaker,body)),
        lambda *args: (_ for _ in ()).throw(AssertionError('unexpected SA request')))
assert len(output) == 1 and output[0][0] == 'Observer'
print('discovered')
''' % (str(action_dir), str(member_dir))
        result = subprocess.run(['python3', '-c', code], cwd=ROOT, env=self.env,
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('discovered', result.stdout)

    def test_member_request_delivery_is_structured_and_linked(self):
        code = '''
from unittest.mock import patch
import chat_members
member = dict(chat_members.MEMBERS['detective'])
member['events'] = ['user.message', 'sa.result']
member['request_events'] = ['user.message', 'sa.result']
member['action_delivery'] = {'user.message':'automatic', 'sa.result':'one_click'}
chat_members.MEMBERS = {'detective': member}
turns=[]; replies=[]
def append(case,speaker,body):
    turns.append((speaker,body)); return len(turns)
def reply(case,request,causation_id=None,requested_by_message_id=None):
    replies.append((request,causation_id,requested_by_message_id)); return {'status':'ok'}
with patch.object(chat_members, 'invoke', return_value={'text':'I will search.', 'action':'find', 'args':{'text':'fall'}}):
    chat_members.dispatch('Demo','user.message',lambda case:[],append,reply)
assert turns[0][1]['request'] == {'action':'find','args':{'text':'fall'}}
assert turns[0][1]['request_delivery'] == 'automatic'
assert turns[0][1]['request_status'] == 'dispatched'
assert replies[0][2] == 1
turns.clear(); replies.clear()
with patch.object(chat_members, 'invoke', return_value={'text':'Review these next.', 'action':'find', 'args':{'text':'hip'}}):
    chat_members.dispatch('Demo','sa.result',lambda case:[],append,reply)
assert turns[0][1]['request_delivery'] == 'one_click'
assert turns[0][1]['request_status'] == 'pending_user'
assert not replies
print('linked')
'''
        result = subprocess.run(['python3', '-c', code], cwd=ROOT, env=self.env,
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('linked', result.stdout)


if __name__ == '__main__':
    unittest.main()
