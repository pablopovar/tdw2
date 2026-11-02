"""SA contract, scope, permalink, and TDW feed regressions."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]


class ProtocolTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='tdw-protocol-');self.addCleanup(self.temp.cleanup)
        self.work=Path(self.temp.name);config=json.loads((ROOT/'config/tdw.conf.json').read_text())
        config['paths'].update(workspace=str(self.work),cases=str(self.work/'cases'),chat_db=str(self.work/'chat.sqlite'),sa_search_db=str(self.work/'search.sqlite'))
        config['sa']['transfer_dir']=str(self.work/'transfers')
        config['debug']['trace_directory']=str(self.work/'logs'/'traces')
        config['debug']['container_log_directory']=str(self.work/'logs'/'docker')
        (self.work/'logs'/'traces').mkdir(parents=True)
        (self.work/'logs'/'docker').mkdir(parents=True)
        self.config_path=self.work/'tdw.conf.json';self.config_path.write_text(json.dumps(config))
        self.env={**os.environ,'TDW_CONFIG':str(self.config_path),'PYTHONDONTWRITEBYTECODE':'1'}
        self.case='Demo';base=self.work/'cases'/self.case
        self.docs=base/'03_processing'/'034_text_concatenated';self.pages=base/'03_processing'/'033_text_extracted'
        self.docs.mkdir(parents=True);self.pages.mkdir(parents=True);(base/'01_uploaded_records').mkdir();(base/'05_debug').mkdir()
        (base/'README.txt').write_text('Test case workspace.\n')
        (self.docs/'record.txt').write_text('A full repair and hip care for the patient.\nFall reported.\nHippo and fallen together.\nFall, hip.\n')
        (self.docs/'other.txt').write_text('No fall documented. Hip precaution.\n')
        (self.pages/'record__page-0001.txt').write_text('A full repair and hip care for the patient.\n')
        (self.pages/'record__page-0002.txt').write_text('Fall reported.\nHippo and fallen together.\nFall, hip.\n')
        (self.pages/'other__page-0001.txt').write_text('No fall documented. Hip precaution.\n')

    def call(self,action,args,case=None,through_tdw=False):
        case=case or self.case
        if through_tdw:
            code='import json;from sa.dispatcher import execute;print(json.dumps(execute(%r,%r)))'%(case,{'action':action,'args':args})
            proc=subprocess.run(['python3','-B','-c',code],cwd=ROOT,env=self.env,text=True,capture_output=True)
        else:
            proc=subprocess.run([str(ROOT/'sa'/'actions'/action)],input=json.dumps({'version':1,'case':case,'args':args}),cwd=ROOT,env=self.env,text=True,capture_output=True)
        result=json.loads(proc.stdout) if proc.stdout else {}
        return proc,result

    def direct(self,action,args,case=None):
        proc,result=self.call(action,args,case);self.assertEqual(proc.returncode,0,result);return result

    def tdw(self,action,args,case=None):
        proc,result=self.call(action,args,case,True);self.assertEqual(proc.returncode,0,proc.stderr);return result

    def test_public_actions_run_directly_and_through_tdw(self):
        page_id=self.direct('list-pages',{'offset':0,'limit':10})['records'][0]['page_id']
        requests=[
            ('list-documents',{'offset':0,'limit':10}),('list-pages',{'offset':0,'limit':10}),
            ('find',{'search_unit':'page','text':'fall','offset':0,'limit':10,'before':0,'after':0}),
            ('find-any',{'search_unit':'document','terms':['fall','hip'],'offset':0,'limit':10}),
            ('find-all',{'search_unit':'page','terms':['fall','hip'],'offset':0,'limit':10}),
            ('find-sequence',{'search_unit':'document','terms':['fall','hip'],'offset':0,'limit':10,'min_terms':2}),
            ('find-lines',{'search_unit':'page','terms':['fall','hip'],'whole_word':True,'offset':0,'limit':10,'before':0,'after':0}),
            ('find-near',{'search_unit':'page','terms':['full','hip','patient'],'whole_word':True,'max_word_distance':10,'offset':0,'limit':10,'before':0,'after':0}),
            ('count-occurrences',{'text':'fall'}),
            ('word-context',{'search_unit':'page','text':'fall','offset':0,'limit':10,'before':0,'after':0}),
            ('read-range',{'search_unit':'page','page_id':page_id,'start':1,'end':1}),
            ('read-ranges',{'search_unit':'page','ranges':[{'page_id':page_id,'start':1,'end':1},{'page_id':self.direct('list-pages',{'offset':1,'limit':10})['records'][0]['page_id'],'start':1,'end':1}]}),
            ('processing-log',{})]
        for action,args in requests:
            with self.subTest(action=action):self.assertEqual(self.direct(action,args),self.tdw(action,args))

    def test_count_occurrences_is_read_only_and_returns_only_page_totals(self):
        registry=self.work/'cases'/self.case/'07_documents'/'permalinks.sqlite'
        self.assertFalse(registry.exists())
        result=self.direct('count-occurrences',{'text':'fall'})
        self.assertEqual(result['pages_searched'],3)
        self.assertEqual(result['pages_with_matches'],2)
        self.assertEqual(result['total_occurrences'],4)
        self.assertEqual(set(result),{'version','status','case','action','request','term',
                                      'pages_searched','pages_with_matches','total_occurrences','elapsed_seconds'})
        self.assertFalse(registry.exists())

    def test_count_occurrences_is_always_four_line_summary_without_offset(self):
        result=self.direct('count-occurrences',{'text':'fall'})
        self.assertEqual(result['pages_searched'],3)
        self.assertEqual(result['pages_with_matches'],2)
        self.assertEqual(result['total_occurrences'],4)
        self.assertGreaterEqual(float(result['elapsed_seconds']),0)

        from workbench_presentation import present_sa_result
        contract=json.loads((ROOT/'sa/actions/count-occurrences.json').read_text())
        rendered=present_sa_result(result,contract)
        self.assertRegex(rendered,r'^Pages searched: 3\nPages with matches: 2\nTotal occurrences: 4\nElapsed: [0-9.]+ seconds$')
        self.assertNotIn('offset',rendered)

    def test_read_ranges_return_only_requested_cited_text_without_link_sync(self):
        registry=self.work/'cases'/self.case/'07_documents'/'permalinks.sqlite'
        pages=self.direct('list-pages',{'offset':0,'limit':10})
        # A read follows an existing explicit link but must not rewrite its map.
        before=registry.read_bytes()
        result=self.tdw('read-range',{'search_unit':'page','page_id':pages['records'][0]['page_id'],'start':1,'end':1})
        self.assertIn('text',result['record'])
        self.assertIn('citation',result['record'])
        self.assertNotIn('sha256',result['record'])
        self.assertEqual(registry.read_bytes(),before)

    def test_processing_log_marks_when_the_returned_tail_is_truncated(self):
        config=json.loads(self.config_path.read_text())
        path=self.work/'cases'/self.case/config['paths']['case_debug']/config['sa']['processing_log_name']
        path.parent.mkdir(parents=True,exist_ok=True)
        limit=config['sa']['processing_log_chars']
        path.write_text('x'*(limit+7))
        result=self.direct('processing-log',{})
        self.assertEqual(len(result['log']),limit)
        self.assertTrue(result['log_truncated'])
        path.write_text('short log')
        self.assertFalse(self.direct('processing-log',{})['log_truncated'])

    def test_processing_result_does_not_hide_failure_or_warning_details(self):
        from workbench_presentation import present_sa_result
        contract=json.loads((ROOT/'sa/actions/process-case.json').read_text())
        result={'version':1,'status':'ok','action':'process-case','case':'Demo',
                'searchable_documents':4,'warning_count':2,'warnings':['warning one'],
                'warnings_truncated':True,'document_failures':['document a failed'],
                'log_available':True}
        rendered=present_sa_result(result,contract)
        self.assertIn('warning one',rendered)
        self.assertIn('Warning list truncated: Yes',rendered)
        self.assertIn('document a failed',rendered)

    def test_explicit_list_documents_is_surfaced_as_an_sa_feed_turn(self):
        code='''
import server
result=server.sa_reply('Demo',{'action':'list-documents','args':{'offset':0,'limit':10}})
assert result['status']=='ok' and result['documents_available']==2
feed=server.history('Demo')
assert feed[-1]['speaker']=='SA' and feed[-1]['body']['action']=='list-documents'
assert len(feed[-1]['body']['records'])==2
print('explicit document listing is surfaced')
'''
        p=subprocess.run(['python3','-B','-c',code],cwd=ROOT,env=self.env,text=True,capture_output=True)
        self.assertEqual(p.returncode,0,p.stderr);self.assertIn('surfaced',p.stdout)

    def test_feed_displays_the_action_and_arguments_requested_from_sa(self):
        code='''
import server
message_id=server.append('Demo','User',{
 'text':'Request to SA',
 'request':{'action':'count-occurrences','args':{'text':'run'}}})
turn=next(item for item in server.feed_view(server.history('Demo')) if item['id']==message_id)
assert turn['display_text']=='Search Authority request: count-occurrences\\nArguments:\\n{\\n  "text": "run"\\n}'
print(turn['display_text'])
'''
        p=subprocess.run(['python3','-B','-c',code],cwd=ROOT,env=self.env,text=True,capture_output=True)
        self.assertEqual(p.returncode,0,p.stderr)
        self.assertIn('Search Authority request: count-occurrences',p.stdout)
        self.assertIn('"text": "run"',p.stdout)

    def test_document_and_page_listing_build_permalink_maps_once(self):
        code='''
import importlib.util
from importlib.machinery import SourceFileLoader
from pathlib import Path
from unittest.mock import patch
def load(name):
 path=Path('sa/actions')/name
 spec=importlib.util.spec_from_file_location('fixture_'+name.replace('-','_'),path,
  loader=SourceFileLoader('fixture_'+name.replace('-','_'),str(path)))
 module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
 module.bounded=lambda args,key:args[key]
 return module
for name,scan,map_fn,key,expected in (
 ('list-documents','files','sync_permalinks','documents_available',2),
 ('list-pages','pages','sync_page_permalinks','pages_available',3)):
 module=load(name)
 with patch.object(module,scan,wraps=getattr(module,scan)) as scan_call, \\
      patch.object(module,map_fn,wraps=getattr(module,map_fn)) as map_call:
  result=module.main('Demo',{'offset':0,'limit':100})
 assert result[key]==expected and len(result['records'])==expected
 assert scan_call.call_count==1 and map_call.call_count==1,(name,scan_call.call_count,map_call.call_count)
 assert all('bytes' not in row for row in result['records'])
print('list actions scan their own unit once')
'''
        p=subprocess.run(['python3','-B','-c',code],cwd=ROOT,env=self.env,text=True,capture_output=True)
        self.assertEqual(p.returncode,0,p.stderr);self.assertIn('once',p.stdout)

    def test_case_registry_and_chat_refresh_do_not_call_search_authority(self):
        code='''
from unittest.mock import patch
import server
server.register_case('Demo')
class Fake:
 def __init__(self,path):self.path=path;self.sent=[]
 def send_json(self,*args):self.sent.append(args)
cases=Fake('/api/cases')
chat=Fake('/api/chat?case=Demo')
with patch.object(server,'sa_operation',side_effect=AssertionError('unexpected SA operation')):
 server.Handler.do_GET(cases)
 server.Handler.do_GET(chat)
assert cases.sent[0][0]['cases']==['Demo']
assert chat.sent[0][0]['messages']==[]
# A surfaced saved-search result is projected locally; polling must not ask SA
# for coverage behind the user's back.
run={'status':'ok','action':'start-search','run_id':'a'*32,'search_unit':'document',
     'total_matching_lines':2,'documents_searched':1,'sources_not_searched':[],
     'records':[],'source_coverage':[],'source_coverage_truncated':False}
server.append('Demo','SA',run)
chat_with_search=Fake('/api/chat?case=Demo')
with patch.object(server,'sa_operation',side_effect=AssertionError('unexpected SA operation')):
 server.Handler.do_GET(chat_with_search)
assert chat_with_search.sent[0][0]['search']['run']['run_id']=='a'*32
print('registry and refresh are SA-free')
'''
        p=subprocess.run(['python3','-B','-c',code],cwd=ROOT,env=self.env,text=True,capture_output=True)
        self.assertEqual(p.returncode,0,p.stderr);self.assertIn('SA-free',p.stdout)

    def test_successful_chat_and_health_poll_access_logs_are_quiet(self):
        code='''
from unittest.mock import patch
import server
class Fake(server.Handler):
 def __init__(self,path):self.path=path;self.requestline='GET '+path+' HTTP/1.1'
with patch.object(server.Handler,'log_message') as log:
 server.Handler.log_request(Fake('/api/chat?case=Demo'),200,'-')
 server.Handler.log_request(Fake('/health'),200,'-')
 assert not log.called
 server.Handler.log_request(Fake('/api/chat?case=Demo'),400,'-')
 assert log.call_count==1
 server.Handler.log_request(Fake('/api/message'),202,'-')
 assert log.call_count==2
print('routine access logs are suppressed; errors and actions stay logged')
'''
        p=subprocess.run(['python3','-B','-c',code],cwd=ROOT,env=self.env,text=True,capture_output=True)
        self.assertEqual(p.returncode,0,p.stderr);self.assertIn('suppressed',p.stdout)

    def test_feed_updates_use_one_event_stream_instead_of_timed_chat_polling(self):
        html=(ROOT/'web/index.html').read_text()
        config=json.loads((ROOT/'config/tdw.conf.json').read_text())
        self.assertNotIn('setInterval(',html)
        self.assertNotIn('poll_interval_ms',html)
        self.assertNotIn('poll_interval_ms',config['server'])
        self.assertNotIn('keepalive',Path(ROOT/'server.py').read_text())
        self.assertNotIn('source.onopen=',html)
        code='''
import server
server.register_case('Demo')
start=server.FEED_REVISIONS.get('Demo',0)
server.append('Demo','User',{'text':'hello'})
assert server.FEED_REVISIONS['Demo']==start+1
job_start=server.JOB_REVISIONS.get('Demo',0)
server.status('Demo','busy','Working')
assert server.FEED_REVISIONS['Demo']==start+1
assert server.JOB_REVISIONS['Demo']==job_start+1
class BrokenPipeWriter:
 def __init__(self):self.data=b''
 def write(self,data):self.data+=data
 def flush(self):raise BrokenPipeError()
class Fake(server.Handler):
 def __init__(self):self.path='/api/events?case=Demo';self.wfile=BrokenPipeWriter();self.headers=[]
 def send_response(self,code):self.code=code
 def send_header(self,name,value):self.headers.append((name,value))
 def end_headers(self):pass
fake=Fake();server.Handler.do_GET(fake)
assert fake.code==200
assert ('Content-Type','text/event-stream; charset=utf-8') in fake.headers
assert b': connected\\n\\n' in fake.wfile.data
print('change notifications and server-sent feed stream verified')
'''
        p=subprocess.run(['python3','-B','-c',code],cwd=ROOT,env=self.env,text=True,capture_output=True)
        self.assertEqual(p.returncode,0,p.stderr);self.assertIn('server-sent feed stream verified',p.stdout)

    def test_case_creation_registers_only_after_success(self):
        code='''
import io,json
from unittest.mock import patch
import server
class Fake:
 def __init__(self,name):
  self.path='/api/cases';self.headers={'Content-Length':str(len(json.dumps({'case':name})))}
  self.rfile=io.BytesIO(json.dumps({'case':name}).encode());self.sent=[]
 def send_json(self,*args):self.sent.append(args)
failed=Fake('Failed')
with patch.object(server,'sa_operation',side_effect=ValueError('create failed')):
 server.Handler.do_POST(failed)
assert not server.case_exists('Failed')
created=Fake('Created')
with patch.object(server,'sa_operation',return_value={'status':'ok','case_created':'Created'}):
 server.Handler.do_POST(created)
assert server.case_exists('Created') and created.sent[0][0]=={'ok':True}
print('case registration follows successful creation')
'''
        p=subprocess.run(['python3','-B','-c',code],cwd=ROOT,env=self.env,text=True,capture_output=True)
        self.assertEqual(p.returncode,0,p.stderr);self.assertIn('successful creation',p.stdout)

    def test_request_status_is_an_appended_event_not_a_message_edit(self):
        code='''
import json,server
from unittest.mock import patch
body={'member_id':'detective','request_delivery':'one_click','request_status':'pending_user',
 'request':{'action':'list-documents','args':{'offset':0,'limit':10}}}
request_id=server.append('Demo','User',body)
with patch.object(server,'sa_reply',return_value={'status':'ok','action':'list-documents'}):
 server.run_member_request('Demo',request_id)
feed=server.history('Demo')
assert len(feed)==1 and feed[0]['body']['request_status']=='executed'
with server.connect() as c:
 raw=json.loads(c.execute('SELECT body FROM messages WHERE id=?',(request_id,)).fetchone()[0])
 assert raw['request_status']=='pending_user'
 assert c.execute("SELECT COUNT(*) FROM messages WHERE case_name=? AND body LIKE '%request-status-event%'",('Demo',)).fetchone()[0]==2
print('request status is append-only')
'''
        p=subprocess.run(['python3','-B','-c',code],cwd=ROOT,env=self.env,text=True,capture_output=True)
        self.assertEqual(p.returncode,0,p.stderr);self.assertIn('append-only',p.stdout)

    def test_presentation_refresh_appends_a_revision(self):
        code='''
import json,server
from unittest.mock import patch
source=server.append('Demo','SA',{'action':'list-documents','status':'ok','records':[]})
with patch.object(server,'present_sa_result',return_value='presentation one'):
 first=server.present_sa_message('Demo',source)['message_id']
with patch.object(server,'present_sa_result',return_value='presentation two'):
 second=server.present_sa_message('Demo',source)['message_id']
assert second>first
with server.connect() as c:
 old=json.loads(c.execute('SELECT body FROM messages WHERE id=?',(first,)).fetchone()[0])
 assert old['text']=='presentation one'
 assert c.execute('SELECT presentation_message_id FROM presentations WHERE source_message_id=?',(source,)).fetchone()[0]==second
assert [item['id'] for item in server.history('Demo')]==[source,second]
print('presentation revisions append')
'''
        p=subprocess.run(['python3','-B','-c',code],cwd=ROOT,env=self.env,text=True,capture_output=True)
        self.assertEqual(p.returncode,0,p.stderr);self.assertIn('append',p.stdout)

    def test_document_and_page_results_are_distinct(self):
        args={'text':'fall','offset':0,'limit':10,'before':0,'after':0}
        registry=self.work/'cases'/self.case/'07_documents'/'permalinks.sqlite'
        doc=self.tdw('find',dict(args,search_unit='document'));page=self.tdw('find',dict(args,search_unit='page'))
        self.assertEqual(doc['documents_searched'],2);self.assertEqual(page['pages_searched'],3)
        self.assertNotIn('page_number',doc['records'][0]);self.assertIn('page_number',page['records'][0])
        self.assertNotIn('document',page['records'][0]);self.assertIn('page',page['records'][0])
        self.assertIn('citation',page['records'][0])
        self.assertNotIn('sha256',doc['records'][0])
        self.assertNotIn('document_counts',doc);self.assertNotIn('page_counts',page)
        self.assertFalse(registry.exists())

    def test_find_any_returns_only_matching_sources_without_link_sync(self):
        registry=self.work/'cases'/self.case/'07_documents'/'permalinks.sqlite'
        result=self.tdw('find-any',{'search_unit':'document','terms':['fall','hip'],'offset':0,'limit':10})
        self.assertEqual(result['documents_found'],2)
        self.assertEqual({row['document'] for row in result['records']},{'record.txt','other.txt'})
        self.assertTrue(all(set(row)=={'document','matched_terms'} for row in result['records']))
        self.assertNotIn('document_counts_by_term',result)
        self.assertNotIn('term_locations',json.dumps(result))
        self.assertFalse(registry.exists())

    def test_find_all_returns_only_sources_containing_every_term(self):
        registry=self.work/'cases'/self.case/'07_documents'/'permalinks.sqlite'
        result=self.tdw('find-all',{'search_unit':'document','terms':['fall','hip'],'offset':0,'limit':10})
        self.assertEqual(result['documents_found'],2)
        self.assertEqual({row['document'] for row in result['records']},{'record.txt','other.txt'})
        self.assertTrue(all(set(row)=={'document','matched_terms'} for row in result['records']))
        self.assertNotIn('term_locations',json.dumps(result))
        self.assertFalse(registry.exists())

    def test_find_sequence_returns_only_sources_and_ordered_terms(self):
        registry=self.work/'cases'/self.case/'07_documents'/'permalinks.sqlite'
        result=self.tdw('find-sequence',{'search_unit':'document','terms':['patient','fall'],
                                         'min_terms':2,'offset':0,'limit':10})
        self.assertEqual(result['documents_found'],1)
        self.assertEqual(result['records'],[{'document':'record.txt','matched_terms':['patient','fall']}])
        self.assertFalse(registry.exists())

    def test_find_lines_returns_cited_matching_lines_without_file_count_table(self):
        registry=self.work/'cases'/self.case/'07_documents'/'permalinks.sqlite'
        result=self.tdw('find-lines',{'search_unit':'page','terms':['fall','hip'],
                                      'whole_word':True,'offset':0,'limit':10,'before':0,'after':0})
        self.assertEqual(result['total_matching_lines'],4)
        self.assertTrue(all('citation' in row and 'text' in row for row in result['records']))
        self.assertNotIn('page_counts',result)
        self.assertFalse(registry.exists())

    def test_word_context_returns_requested_passages_without_link_sync_or_extra_counts(self):
        registry=self.work/'cases'/self.case/'07_documents'/'permalinks.sqlite'
        result=self.tdw('word-context',{'search_unit':'page','text':'fall','offset':0,'limit':10,'before':0,'after':0})
        self.assertEqual(result['total_occurrences'],4)
        self.assertTrue(all('citation' in row and 'text' in row for row in result['records']))
        self.assertNotIn('page_counts',result)
        self.assertFalse(registry.exists())

    def test_word_proximity_requires_unit_and_distance(self):
        args={'search_unit':'page','terms':['full','hip','patient'],
              'whole_word':True,'max_word_distance':10,'offset':0,'limit':10,'before':0,'after':0}
        result=self.tdw('find-near',args)
        self.assertEqual(result['total_proximity_windows'],1);self.assertEqual(result['records'][0]['page_number'],1)
        self.assertNotIn('Hippo',json.dumps(result['records']))
        self.assertNotIn('page_id',result['records'][0]);self.assertIn('citation',result['records'][0])
        self.assertNotIn('page_counts',result)
        self.assertFalse((self.work/'cases'/self.case/'07_documents'/'permalinks.sqlite').exists())
        args.pop('search_unit');proc,error=self.call('find-near',args)
        self.assertNotEqual(proc.returncode,0);self.assertEqual(error['status'],'error')

    def test_search_batch_and_coverage_retain_saved_unit(self):
        registry=self.work/'cases'/self.case/'07_documents'/'permalinks.sqlite'
        args={'search_unit':'page','terms':['fall'],'whole_word':True,'before':0,'after':0,'limit':1}
        run=self.direct('start-search',args);run_id=run['run_id'];via=self.tdw('start-search',args)
        for result in (run,via):
            result.pop('run_id',None);result.pop('created',None)
            for hit in result.get('records',[]):hit.pop('hit_id',None)
        self.assertEqual(run,via)
        self.assertEqual(run['pages_searched'],3);follow={'run_id':run_id,'search_unit':'page','offset':0,'limit':1}
        batch=self.tdw('search-batch',follow);coverage=self.tdw('search-coverage',follow)
        self.assertEqual(batch['search_unit'],'page');self.assertIn('page_number',batch['records'][0])
        self.assertNotIn('page_id',batch['records'][0]);self.assertIn('citation',batch['records'][0])
        self.assertNotIn('source_coverage',batch)
        self.assertEqual(set(batch),{'version','status','case','action','request','run_id','search_unit',
                                     'offset','limit','records','complete','next_offset'})
        self.assertFalse(registry.exists())
        self.assertEqual(coverage['total_sources'],3);self.assertTrue(coverage['records'])
        self.assertIn('page',coverage['records'][0]);self.assertNotIn('page_id',coverage['records'][0])
        wrong=dict(follow,search_unit='document');proc,error=self.call('search-batch',wrong)
        self.assertNotEqual(proc.returncode,0);self.assertEqual(error['status'],'error')

    def test_page_permalinks_are_stable_and_case_scoped(self):
        first=self.tdw('list-pages',{'offset':0,'limit':10})['records'][0]
        second=self.tdw('list-pages',{'offset':0,'limit':10})['records'][0]
        self.assertEqual(first['page_id'],second['page_id']);self.assertEqual(first['permalink'],second['permalink'])
        self.assertNotIn('page',first);self.assertNotIn('document',first)
        self.assertTrue(self.tdw('page-chunk',{'page_id':first['page_id'],'offset':0,'length':65536})['complete'])
        other=self.work/'cases'/'Other';(other/'03_processing/033_text_extracted').mkdir(parents=True)
        (other/'03_processing/033_text_extracted/record__page-0001.txt').write_text('different case\n')
        proc,result=self.call('page-chunk',{'page_id':first['page_id'],'offset':0,'length':65536},'Other')
        self.assertNotEqual(proc.returncode,0);self.assertEqual(result['status'],'error')

    def test_public_contracts_have_no_action_defaults(self):
        from sa.dispatcher import public_actions
        for name,contract in public_actions().items():self.assertEqual(contract['args'].get('defaults',{}),{},name)

    def test_model_contracts_separate_schema_metadata_from_flat_runtime_args(self):
        code='''
from chat_members import model_action_contract
from chat_members import surfaced_source_selectors
from sa.dispatcher import public_actions
view=model_action_contract(public_actions()['find-lines'])
assert view['example_request']['action']=='find-lines'
args=view['example_request']['args']
assert args['offset']==0 and args['limit']==50 and args['search_unit']=='page'
assert not {'fields','optional','defaults','bounds','example','example_request','argument_schema'} & set(args)
assert view['argument_schema']['offset']['required'] is True
events=[
 {'speaker':'SA','body':{'status':'ok','records':[{'document':'processed.txt','page_id':'a'*32}]}},
 {'speaker':'SA','body':{'status':'error','request':{'args':{'document':'UPLOADED.PDF'}}}},
 {'speaker':'User','body':{'text':'Use GUESSED.PDF'}}]
assert surfaced_source_selectors(events)=={'documents':['processed.txt'],'pages':['a'*32]}
print('model contract is flat')
'''
        p=subprocess.run(['python3','-B','-c',code],cwd=ROOT,env=self.env,text=True,capture_output=True)
        self.assertEqual(p.returncode,0,p.stderr);self.assertIn('flat',p.stdout)

    def test_dispatcher_enforces_contract_bounds_before_action_execution(self):
        from sa.common import validate_action_args
        from sa.dispatcher import public_actions
        contract=public_actions()['find-lines']
        valid={'search_unit':'document','document':'record.txt','terms':['fall'],
               'whole_word':True,'offset':0,'limit':50,'before':2,'after':2}
        validate_action_args(contract,valid)
        with self.assertRaisesRegex(ValueError,'limit must be an integer from 1 to 50'):
            validate_action_args(contract,dict(valid,limit=100))
        read=public_actions()['read-range']
        validate_action_args(read,{'search_unit':'document','document':'record.txt','start':220,'end':419})
        with self.assertRaisesRegex(ValueError,'read at most 200 lines'):
            validate_action_args(read,{'search_unit':'document','document':'record.txt','start':220,'end':460})

    def test_temporary_action_is_discovered_without_dispatcher_changes(self):
        from unittest.mock import patch
        import sa.dispatcher as dispatcher
        actions=Path(self.temp.name)/'actions';actions.mkdir()
        contract={'version':1,'name':'fixture-action','visibility':'chat','description':'Temporary discovery fixture.',
                  'args':{'fields':{'value':{'type':'string','required':True}},'optional':{},'defaults':{}},
                  'result':{'fields':{'value':'string'}}}
        (actions/'fixture-action.json').write_text(json.dumps(contract))
        program=actions/'fixture-action'
        program.write_text('#!/usr/bin/env python3\nimport json,sys\nr=json.load(sys.stdin)\nprint(json.dumps({"version":1,"status":"ok","case":r["case"],"action":"fixture-action","value":r["args"]["value"]}))\n')
        program.chmod(0o755)
        with patch.object(dispatcher,'ACTIONS_DIR',actions):
            self.assertIn('fixture-action',dispatcher.public_actions())
            result=dispatcher.execute('Demo',{'action':'fixture-action','args':{'value':'discovered'}})
        self.assertEqual(result['value'],'discovered')

    def test_readable_view_and_review_queue_are_platform_features(self):
        code='''
import json,server
from pathlib import Path
case='Demo'
server.MEMBERS['fixture-reviewer']={'id':'fixture-reviewer','display_name':'Fixture Reviewer','can_submit_review_items':True}
result={'version':1,'status':'ok','case':case,'action':'read-range',
 'record':{'file':'record.txt','start':1,'end':2,'citation':'[record.txt:L1-L2]',
 'text':'A synthetic passage.\\nSecond line.','text_truncated':False}}
source_a=server.append(case,'SA',result)
result_b=dict(result,record=dict(result['record'],file='other.txt',citation='[other.txt:L1-L2]',text='Another synthetic passage.'))
source_b=server.append(case,'SA',result_b)
view_a=server.present_sa_message(case,source_a);assert view_a['message_id'] and not view_a['already_presented']
view_b=server.present_sa_message(case,source_b);assert view_b['message_id'] and not view_b['already_presented']
replayed=server.present_sa_message(case,source_a)
assert replayed['already_presented'] and not replayed['refreshed'] and replayed['message_id']==view_a['message_id']
assert server.present_sa_message(case,source_a)['already_presented'] and not server.present_sa_message(case,source_a)['refreshed']
feed={item['id']:item for item in server.history(case)}
assert feed[view_a['message_id']]['body']['source_message_id']==source_a
assert feed[view_b['message_id']]['body']['source_message_id']==source_b
readable=feed[view_a['message_id']]['body']['text']
assert readable.startswith('Source passage\\n')
assert 'Document: record.txt' in readable and 'Source location: [record.txt:L1-L2]' in readable
assert 'Passage:\\nA synthetic passage.\\nSecond line.' in readable
assert 'Passage was truncated: No' in readable
assert 'explicitly bounded' not in readable and 'Protocol version' not in readable and 'Content checksum' not in readable
process_result={'version':1,'status':'ok','case':case,'action':'process-case',
 'request':{'action':'process-case','args':{}},'searchable_files':13,
 'warning_count':0,'warnings':[],'log_available':True}
process_source=server.append(case,'SA',process_result)
process_view=server.present_sa_message(case,process_source)
process_text=next(item['body']['text'] for item in server.history(case) if item['id']==process_view['message_id'])
assert process_text.startswith('Processing complete\\n')
assert 'Searchable documents: 13' in process_text and 'Warnings found: 0' in process_text
assert 'Processing log available: Yes' in process_text
assert 'Warnings: None' in process_text
assert 'Request:' not in process_text and 'Protocol version' not in process_text
feed_item=server.feed_view([item for item in server.history(case) if item['id']==source_a])[0]
assert feed_item['display_text'].startswith('Source passage\\n')
assert '"version"' not in feed_item['display_text'] and 'Request:' not in feed_item['display_text']
from workbench_presentation import present_sa_result
current_process=dict(process_result,searchable_documents=14)
assert 'Searchable documents: 14' in present_sa_result(current_process,server.sa_contracts()['process-case'])
failed_read=present_sa_result({'version':1,'status':'error','case':case,'action':'read-range',
 'error':'end must be an integer from 220 to 419.'},server.sa_contracts()['read-range'])
assert failed_read=='Source passage\\nCould not complete: end must be an integer from 220 to 419.'
fallback=present_sa_result({'version':1,'status':'ok','case':case,'action':'fixture-action',
 'request':{'action':'fixture-action','args':{}},'result_count':2})
assert 'Completed successfully.' in fallback and 'Result count: 2' in fallback and 'Request:' not in fallback
server.append(case,'Fixture Reviewer',{'text':'The fixture reviewer updated the human review queue.','kind':'review-queue-update',
 'review_items':[{'kind':'question','content':'Which date is supported?','proposed_answer':'','source_turn_ids':[source_a]}], 'review_updates':[]})
item=server.get_review_queue(case)[0];assert item['status']=='pending'
deferred=server.decide_review_item(case,item['id'],'defer',note='Wait for another record.')
assert deferred['status']=='pending' and len(server.get_review_queue(case))==1
rejected=server.decide_review_item(case,item['id'],'reject',note='Do not infer a date; identify what the cited passage actually says.')
assert rejected['status']=='rejected_pending_revision' and len(server.get_review_queue(case))==1
server.append(case,'Fixture Reviewer',{'text':'The fixture reviewer revised the queued item.','kind':'review-queue-update','review_items':[],
 'review_updates':[{'queue_id':item['id'],'proposed_answer':'The record does not state a date.','source_turn_ids':[source_a]}]})
assert server.get_review_queue(case)[0]['status']=='resolved_pending_approval'
approved=server.decide_review_item(case,item['id'],'approve',answer='The passage states March 4.')
assert approved['status']=='approved';feed=server.history(case)
assert feed[-1]['speaker']=='User' and 'March 4' in feed[-1]['body']['text']
print('queue/presentation passed')
'''
        p=subprocess.run(['python3','-B','-c',code],cwd=ROOT,env=self.env,text=True,capture_output=True)
        self.assertEqual(p.returncode,0,p.stderr);self.assertIn('passed',p.stdout)

    def test_feed_turn_numbers_restart_per_case_and_review_links_use_them(self):
        code='''
import json,server
server.MEMBERS['fixture-reviewer']={'id':'fixture-reviewer','display_name':'Fixture Reviewer','can_submit_review_items':True}
server.append('Other','User',{'text':'Other case turn one'})
first=server.append('Demo','SA',{'action':'find','status':'ok','text':'first case result'})
server.append('Other','User',{'text':'Other case turn two'})
second=server.append('Demo','SA',{'action':'find','status':'ok','text':'second case result'})
assert first != 1 and second != 2
assert [(m['id'],m['turn_number']) for m in server.history('Demo')]==[(first,1),(second,2)]
assert [m['turn_number'] for m in server.history('Other')]==[1,2]
server.append('Demo','Fixture Reviewer',{'text':'Review item','kind':'review-queue-update',
 'review_items':[{'kind':'question','content':'Check this result','proposed_answer':'','source_turn_ids':[2]}],
 'review_updates':[]})
item=server.get_review_queue('Demo')[0]
assert item['source_turn_ids']==[2]
with server.connect() as c:
 stored=json.loads(c.execute('SELECT source_turn_ids FROM review_queue WHERE id=?',(item['id'],)).fetchone()[0])
assert stored==[second]
print('case-local turns passed')
'''
        p=subprocess.run(['python3','-B','-c',code],cwd=ROOT,env=self.env,text=True,capture_output=True)
        self.assertEqual(p.returncode,0,p.stderr);self.assertIn('passed',p.stdout)

    def test_living_member_replaces_its_turn_and_moves_to_feed_end(self):
        code='''
import server
server.MEMBERS['mapper']={'id':'mapper','display_name':'Mapper','feed_turn_mode':'living',
 'living_key':'case-map','can_submit_review_items':False}
first=server.append('Demo','Mapper',{'text':'Map revision one'})
user=server.append('Demo','User',{'text':'New evidence arrived'})
second=server.append('Demo','Mapper',{'text':'Map revision two'})
feed=server.history('Demo')
assert second > user > first
assert [(item['speaker'],item['body']['text']) for item in feed]==[
 ('User','New evidence arrived'),('Mapper','Map revision two')]
assert feed[-1]['body']['kind']=='living-member-artifact'
assert feed[-1]['body']['artifact_key']=='case-map'
assert feed[-1]['body']['revision']==2
assert server.append('Other','Mapper',{'text':'Other case map'})
assert len(server.history('Other'))==1 and len(server.history('Demo'))==2
with server.connect() as c:
 row=c.execute("SELECT message_id,revision FROM living_turns WHERE case_name='Demo' AND member_id='mapper'").fetchone()
 assert row['message_id']==second and row['revision']==2
 assert [item['id'] for item in c.execute('SELECT id FROM messages WHERE case_name=? ORDER BY id',('Demo',))]==[first,user,second]
print('living turn passed')
'''
        p=subprocess.run(['python3','-B','-c',code],cwd=ROOT,env=self.env,text=True,capture_output=True)
        self.assertEqual(p.returncode,0,p.stderr);self.assertIn('passed',p.stdout)

    def test_member_handoff_is_structured_and_explicitly_scoped(self):
        code='''
from unittest.mock import patch
import json
import chat_members
member=dict(chat_members.MEMBERS['detective']);chat_members.MEMBERS={'detective':member}
turns=[];replies=[]
def append(case,speaker,body):turns.append((speaker,body));return len(turns)
def reply(case,request,causation_id=None,requested_by_message_id=None):replies.append((request,causation_id,requested_by_message_id));return {'status':'ok'}
def history(case):return [
 {'id':1,'speaker':'User','body':{'text':'Find fall reports.','request':{'action':'find','args':{'text':'fall'}},'request_status':'recorded'}},
 {'id':2,'speaker':'SA','body':{'action':'find','status':'ok'}},
 {'id':3,'speaker':'Pumbaa','body':{'kind':'review-queue-update','text':'Pumbaa updated the queue.',
  'review_items':[{'kind':'question','content':'Visible pending item','source_turn_ids':[2]}],'review_updates':[]} }]
answer={'text':'Searching pages.','action':'find','args':{'search_unit':'page','text':'fall','offset':0,'limit':5,'before':0,'after':0},'review_items':[],'review_updates':[]}
with patch.object(chat_members,'invoke',return_value=answer) as mocked:chat_members.dispatch('Demo','user.message',history,append,reply)
assert turns[0][1]['request']['args']['search_unit']=='page' and turns[0][1]['request_delivery']=='automatic'
assert replies[0][2]==1
context_messages=mocked.call_args.args[2]
context_text=json.dumps(context_messages)
assert 'Visible pending item' in context_text
events=[json.loads(message['content']) for message in context_messages if message['content'].startswith('{\"speaker\":')]
assert events and all('turn_number' in event and 'message_id' not in event for event in events)
assert all('request' not in event['body'] and 'request_status' not in event['body'] for event in events)
print('member handoff passed')
'''
        p=subprocess.run(['python3','-B','-c',code],cwd=ROOT,env=self.env,text=True,capture_output=True)
        self.assertEqual(p.returncode,0,p.stderr);self.assertIn('passed',p.stdout)

    def test_failed_sa_result_returns_to_detective_without_triggering_auditor(self):
        code='''
from unittest.mock import patch
import chat_members
members={name:chat_members.MEMBERS[name] for name in ('detective','auditor')}
turns=[];replies=[]
def append(case,speaker,body):turns.append((speaker,body));return len(turns)
def history(case):
 return [{'id':index+1,'turn_number':index+1,'speaker':speaker,'body':body}
         for index,(speaker,body) in enumerate(turns)]
def invoke(case,member,messages,structured):
 if member['id']=='auditor':raise ValueError('Auditor returned an empty discussion.')
 if any('final SA feed event' in message.get('content','') for message in messages):
  return {'text':'The request failed; I will correct it.','action':'','args':{},'contains_claims':False,'review_items':[],'review_updates':[]}
 return {'text':'Reading a bounded passage.','action':'read-range','args':{'search_unit':'document','document':'record.txt','start':1,'end':20},'contains_claims':False,'review_items':[],'review_updates':[]}
def reply(case,request,causation_id=None,requested_by_message_id=None):
 replies.append((request,requested_by_message_id));turns.append(('SA',{'status':'error','action':'read-range','error':'fixture failure'}));return {'status':'error'}
turns.append(('User',{'text':'How is the case captioned?'}))
with patch.object(chat_members,'MEMBERS',members),patch.object(chat_members,'invoke',side_effect=invoke):
 chat_members.dispatch('Demo','user.message',history,append,reply)
assert replies==[({'action':'read-range','args':{'search_unit':'document','document':'record.txt','start':1,'end':20}},2)]
assert [speaker for speaker,_ in turns]==['User','Detective','SA','Detective'],turns
assert turns[-1][1]['text'].startswith('The request failed')
print('failed result delivery passed')
'''
        p=subprocess.run(['python3','-B','-c',code],cwd=ROOT,env=self.env,text=True,capture_output=True)
        self.assertEqual(p.returncode,0,p.stderr);self.assertIn('passed',p.stdout)

    def test_member_response_normalization_and_action_validation(self):
        code='''
import json
import chat_members
member=dict(chat_members.MEMBERS['detective'])
valid={'contains_claims':False,'text':'I will retrieve a bounded passage.','action':'read-range','args':{
 'search_unit':'document','document':'record.txt','start':1,'end':35}}
assert chat_members.structured_answer(member,json.dumps(valid))==valid
wrapped=json.dumps({'response':dict(valid,unexpected='discarded')})
assert chat_members.structured_answer(member,wrapped)==valid
fenced='```json\\n'+json.dumps(valid)+'\\n```'
assert chat_members.structured_answer(member,fenced)==valid
feed_envelope=json.dumps({'speaker':'Detective','turn_number':31,'body':{
 'contains_claims':False,'text':'I will retrieve a bounded passage.','member_id':'detective','request':{
  'action':'read-range','args':valid['args']},'request_delivery':'automatic'}})
assert chat_members.structured_answer(member,feed_envelope)==valid
body_envelope=json.dumps({'speaker':'Detective','turn_number':31,'body':valid})
assert chat_members.structured_answer(member,body_envelope)==valid
try:chat_members.structured_answer(member,json.dumps(dict(valid,args={'start':1,'end':35})))
except ValueError as exc:assert 'search_unit' in str(exc)
else:raise AssertionError('invalid action arguments were accepted')
print('member response normalization passed')
'''
        p=subprocess.run(['python3','-B','-c',code],cwd=ROOT,env=self.env,text=True,capture_output=True)
        self.assertEqual(p.returncode,0,p.stderr);self.assertIn('passed',p.stdout)

    def test_member_generation_options_and_citation_governance_are_declarative(self):
        code='''
import json
from unittest.mock import patch
import chat_members
member=chat_members.MEMBERS['detective']
captured={}
class Reply:
 def __enter__(self):return self
 def __exit__(self,*args):pass
 def read(self,*args):return b''
def fake_urlopen(request,timeout):
 captured.update(json.loads(request.data))
 return Reply()
with patch.object(chat_members,'urlopen',fake_urlopen),patch.object(chat_members.json,'load',return_value={'message':{'content':'Grounded response.'}}):
 answer=chat_members.invoke('Demo',member,[{'role':'system','content':member['prompt']}],False)
assert answer['text']=='Grounded response.'
assert captured['options']==member['model_options']
assert member['model_options']=={'temperature':0,'top_k':1,'top_p':0.1,'seed':7}
prompt=member['prompt']
assert 'opaque identifier' in prompt
assert 'Copy it character-for-character' in prompt
assert 'Numbers printed inside OCR text' in prompt
assert 'request a narrower bounded SA result' in prompt
print('member generation controls passed')
'''
        p=subprocess.run(['python3','-B','-c',code],cwd=ROOT,env=self.env,text=True,capture_output=True)
        self.assertEqual(p.returncode,0,p.stderr);self.assertIn('passed',p.stdout)

    def test_member_definition_is_loaded_from_its_json_file(self):
        code='''
import json,tempfile
from pathlib import Path
from unittest.mock import patch
import ai_staff,chat_members
member=json.loads((ai_staff.DIRECTORY/'detective.json').read_text())
member.update({'id':'fixture-member','display_name':'Fixture Member','events':['user.message'],
 'request_events':[],'action_delivery':{},'max_sa_actions_per_turn':0,'can_request_actions':False,
 'can_submit_review_items':False,'permitted_requests':[],'response_schema':None})
member['activation']={'mode':'always'};member['context_policy']={'source':'thread','include_speakers':[],
 'include_triggering_user':True,'include_sa_contracts':False,'exclude_kinds':[]}
with tempfile.TemporaryDirectory() as d:
 path=Path(d)/'fixture-member.json';path.write_text(json.dumps(member))
 with patch.object(ai_staff,'DIRECTORY',Path(d)):
  discovered=ai_staff.load_members()
 assert list(discovered)==['fixture-member']
 turns=[]
 def history(case):return [{'id':1,'speaker':'User','body':{'text':'Please observe this turn.'}}]
 def append(case,speaker,body):turns.append((speaker,body));return 2
 with patch.object(chat_members,'MEMBERS',discovered),patch.object(chat_members,'invoke',return_value={'text':'Seen.','action':'','args':{},'review_items':[],'review_updates':[]}):
  chat_members.dispatch('Demo','user.message',history,append,lambda *a:None)
 assert turns[0][0]=='Fixture Member' and turns[0][1]['text']=='Seen.'
 print('file-discovered member passed')
'''
        p=subprocess.run(['python3','-B','-c',code],cwd=ROOT,env=self.env,text=True,capture_output=True)
        self.assertEqual(p.returncode,0,p.stderr);self.assertIn('passed',p.stdout)

    def test_auditor_and_casebook_follow_the_claim_chain_and_teacher_is_mention_only(self):
        code='''
from unittest.mock import patch
import chat_members
members={name:chat_members.MEMBERS[name] for name in ('auditor','casebook','detective','teacher')}
assert members['auditor']['events']==['member.claim']
assert members['auditor']['event_sources']=={'member.claim':['detective']}
assert members['casebook']['feed_turn_mode']=='living'
assert members['casebook']['event_sources']=={'member.claim':['auditor']}
assert members['teacher']['activation']=={'mode':'mention','token':'@teacher'}
assert members['auditor']['context_policy']['include_speakers']==[]
assert members['teacher']['context_policy']['include_speakers']==[]
assert "normal job is to compare the Detective's latest substantive answer" in members['auditor']['prompt']
assert 'complete visible feed' in members['teacher']['prompt']
turns=[]
def append(case,speaker,body):turns.append((speaker,body));return len(turns)
def history(case):
 return [{'id':index+1,'turn_number':index+1,'speaker':speaker,'body':body}
         for index,(speaker,body) in enumerate(turns)]
def invoke(case,member,messages,structured):
 texts={'auditor':'No material audit issue found.','casebook':'# Casebook\\n\\nCurrent case picture.',
        'teacher':'Here is how to use TDW.','detective':'Detective response.'}
 return {'text':texts[member['id']],
         'action':'','args':{},'review_items':[],'review_updates':[]}
with patch.object(chat_members,'MEMBERS',members),patch.object(chat_members,'invoke',side_effect=invoke):
 turns.append(('User',{'text':'Investigate this.'}))
 chat_members.dispatch('Demo','user.message',history,append,lambda *a:{'status':'ok'})
 assert [speaker for speaker,_ in turns]==['User','Detective','Auditor','Casebook']
 turns[:]=[('User',{'text':'@teacher how do I use the feed?'})]
 chat_members.dispatch('Demo','user.message',history,append,lambda *a:{'status':'ok'})
 assert [speaker for speaker,_ in turns]==['User','Teacher']
 for prompt,expected in [('@auditor audit #44',['User','Auditor','Casebook']),
                         ('@AUDITOR audit #44',['User','Auditor','Casebook']),
                         ('@casebook review',['User','Auditor','Casebook']),
                         ('@auditor-extra audit #44',['User','System']),
                         ('@auditor @teacher help',['User','Auditor','Casebook','Teacher']),
                         ('Email a@auditor.example',['User','Detective','Auditor','Casebook'])]:
  turns[:]=[('User',{'text':prompt})]
  chat_members.dispatch('Demo','user.message',history,append,lambda *a:{'status':'ok'})
  assert [speaker for speaker,_ in turns]==expected, (prompt,turns)
print('auditor, casebook, and teacher routing passed')
'''
        p=subprocess.run(['python3','-B','-c',code],cwd=ROOT,env=self.env,text=True,capture_output=True)
        self.assertEqual(p.returncode,0,p.stderr);self.assertIn('passed',p.stdout)

    def test_auditor_knows_runtime_contract_facts_and_control_markup_is_rejected(self):
        code='''
import json
from unittest.mock import patch
import chat_members
auditor=chat_members.MEMBERS['auditor']
assert "normal job is to compare the Detective's latest substantive answer" in auditor['prompt']
assert "do not audit action choice" in auditor['prompt']
responses=iter([
 '<|start|>assistant<|channel|>analysis<|message|>private reasoning',
 json.dumps({'speaker':'Auditor','turn_number':51,'body':{'text':'No material audit issue found.'}})
])
class Reply:
 def __enter__(self):return self
 def __exit__(self,*args):pass
 def read(self):return b''
def fake_open(*args,**kwargs):
 class Response:
  def __enter__(self):return self
  def __exit__(self,*args):pass
  def read(self):return json.dumps({'message':{'content':next(responses)}}).encode()
 return Response()
with patch.object(chat_members,'urlopen',side_effect=fake_open),patch.object(chat_members,'record_failure') as failure:
 result=chat_members.invoke('Demo',auditor,[{'role':'system','content':'audit'}],False)
assert result['text']=='No material audit issue found.'
assert failure.call_count==1
assert 'model-control markup' in failure.call_args.args[-1]
print('auditor grounding and markup rejection passed')
'''
        p=subprocess.run(['python3','-B','-c',code],cwd=ROOT,env=self.env,text=True,capture_output=True)
        self.assertEqual(p.returncode,0,p.stderr);self.assertIn('passed',p.stdout)

    def test_claim_routing_is_independent_of_action_and_markup_is_checked(self):
        code="""
import json
from unittest.mock import patch
import chat_members
members={name:chat_members.MEMBERS[name] for name in ('detective','auditor')}
for claims,action,expected in [(True,'list-documents',True),(False,'',False),(False,'list-documents',False),(True,'',True)]:
 turns=[('User',{'text':'Question'})]
 def history(case):return [{'id':i+1,'speaker':a,'body':b} for i,(a,b) in enumerate(turns)]
 def append(case,speaker,body):turns.append((speaker,body));return len(turns)
 def invoke(case,member,messages,structured):
  if member['id']=='auditor':return {'text':'Audit','action':'','args':{}}
  return {'text':'Response','contains_claims':claims,'action':action,'args':{'offset':0,'limit':20} if action else {}}
 with patch.object(chat_members,'MEMBERS',members),patch.object(chat_members,'invoke',side_effect=invoke):
  chat_members.dispatch('Demo','user.message',history,append,lambda *a:{'status':'error'})
 assert any(speaker=='Auditor' for speaker,_ in turns)==expected
member=members['detective']
for text,flag in [('<|channel|>analysis',True),('Hello','false')]:
 try:chat_members.structured_answer(member,json.dumps({'text':text,'contains_claims':flag,'action':'','args':{}}))
 except ValueError:pass
 else:raise AssertionError('invalid output accepted')
print('claim routing and structured markup passed')
"""
        p=subprocess.run(['python3','-B','-c',code],cwd=ROOT,env=self.env,text=True,capture_output=True)
        self.assertEqual(p.returncode,0,p.stderr);self.assertIn('passed',p.stdout)

    def test_embeddable_foundation_and_active_profile_are_composed_per_member(self):
        code='''
import ai_staff
from pathlib import Path
foundation=ai_staff.embedded_prompt('tdw-foundation')
profile=ai_staff.embedded_prompt('active-use-profile')
assert 'only component permitted to access case source data' in foundation
assert "Channa's work as an expert witness" in profile
for member in ai_staff.MEMBERS.values():
 assert member['prompt_refs']==['tdw-foundation','active-use-profile']
 assert member['prompt'].startswith(foundation)
 assert profile in member['prompt']
try:ai_staff.embedded_prompt('missing-prompt')
except RuntimeError as exc:assert 'Unknown embeddable prompt' in str(exc)
else:raise AssertionError('unknown prompt reference was accepted')
print('embeddable prompts passed')
'''
        p=subprocess.run(['python3','-B','-c',code],cwd=ROOT,env=self.env,text=True,capture_output=True)
        self.assertEqual(p.returncode,0,p.stderr);self.assertIn('passed',p.stdout)

    def test_upload_batch_creates_one_sa_feed_turn_and_hide_is_presentation_only(self):
        code='''
import json,server
from pathlib import Path
case='Demo';transfer=Path(server.CONFIG['sa']['transfer_dir']);transfer.mkdir(parents=True,exist_ok=True)
items=[]
for transfer_id,name,text in [('a'*32,'batch-one.txt','one'),('b'*32,'batch-two.txt','two')]:
 (transfer/transfer_id).write_text(text)
 items.append({'name':name,'transfer_id':transfer_id})
before=len(server.history(case))
result=server.sa_reply(case,{'action':'upload-documents','args':{'documents':items}})
assert result['status']=='ok' and result['uploaded_documents']==2
assert result['processed'] is False
after=server.history(case);assert len(after)==before+1
assert after[-1]['speaker']=='SA' and after[-1]['body']['action']=='upload-documents'
assert (server.config_path('cases')/case/server.CONFIG['paths']['case_uploads']/'batch-one.txt').read_text()=='one'
index=(server.ROOT/'web/index.html').read_text()
assert "hiddenFeedTurns.add(m.id)" in index
assert 'The turn and its dependencies are unchanged.' in index
assert '/api/upload/stage' in index and '/api/upload-batch' in index
assert 'id="expand-visible"' in index and 'id="collapse-visible"' in index
assert 'if(!turn.hidden)turn.open=open' in index
assert 'id="toggle-sidebar"' in index and 'sidebar-collapsed' in index
assert '#chat details:not([open])' in index
assert "pre.textContent=m.display_text||m.body.text||''" in index
assert 'JSON.stringify(m.body,null,2)' not in index
assert 'Run Search Authority request' in index and "p.textContent=JSON.stringify(m.body.request" not in index
assert index.count('class="panel collapsible-panel" open')==4
assert index.index('<summary>Case</summary>') < index.index('<summary>Documents</summary>') < index.index('<summary>Search Authority</summary>') < index.index('class="panel feed-panel"')
assert index.index('<summary>Search Authority</summary>') < index.index('<summary>Message prompts</summary>') < index.index('class="panel feed-panel"')
assert '<details id="composer" class="chat-composer" aria-label="Message the team" open>' in index
assert "tdw-composer-collapsed" in index
assert '<aside class="tools">' not in index
print('batch upload and local hide passed')
'''
        p=subprocess.run(['python3','-B','-c',code],cwd=ROOT,env=self.env,text=True,capture_output=True)
        self.assertEqual(p.returncode,0,p.stderr);self.assertIn('passed',p.stdout)

    def test_processing_diagnostics_stay_out_of_shared_feed(self):
        code='''
from unittest.mock import patch
import server
turns=[]
result={'version':1,'status':'ok','case':'Demo','action':'process-case',
 'searchable_documents':13,'warnings':['WARNING: /app/workspace/cases/Demo/private-path.pdf: damaged'],
 'warning_count':1,'log_available':True}
with patch.object(server,'sa_operation',return_value=result),patch.object(server,'append',side_effect=lambda case,speaker,body:turns.append((speaker,body))):
 server.process('Demo')
assert turns==[('System',{'text':'Processing completed with 1 processing warning(s). 13 searchable documents were indexed. Open the processing log for file names, timestamps, and details.','kind':'processing-incomplete'})]
assert '/app/' not in str(turns) and 'WARNING' not in str(turns) and 'warnings' not in turns[0][1]
print('processing feed is clean')
'''
        p=subprocess.run(['python3','-B','-c',code],cwd=ROOT,env=self.env,text=True,capture_output=True)
        self.assertEqual(p.returncode,0,p.stderr);self.assertIn('clean',p.stdout)

    def test_debug_turn_deletion_is_isolated_and_cascades_explicit_dependencies(self):
        code='''
import json,server
from pathlib import Path
case='Demo'
first=server.append(case,'User',{'text':'Keep this turn.'})
source=server.append(case,'SA',{'version':1,'status':'ok','case':case,'action':'read-range',
 'record':{'file':'record.txt','start':1,'end':1,'citation':'[record.txt:L1-L1]','text':'Passage','text_truncated':False}})
presented=server.present_sa_message(case,source)['message_id']
last=server.append(case,'User',{'text':'Keep this too.'})
plan=server.preview_debug_turn_deletion(case,[2])
assert plan['feed_turns']==[
 {'turn_number':2,'speaker':'SA','reason':'selected turn'},
 {'turn_number':3,'speaker':'TDW','reason':'readable view created from turn #2'}]
combined=server.preview_debug_turn_deletion(case,[1,2,3])
assert [item['turn_number'] for item in combined['feed_turns']]==[1,2,3]
assert all(item['reason']=='selected turn' for item in combined['feed_turns'])
result=server.delete_debug_turn(case,[2])
assert result['deleted_turn_numbers']==[2,3]
try:
 server.present_sa_message(case,source)
except ValueError as exc:
 assert 'hidden from the current feed' in str(exc)
else:
 raise AssertionError('hidden SA data was presented again')
remaining=server.history(case)
assert [item['id'] for item in remaining]==[first,last]
assert [item['turn_number'] for item in remaining]==[1,2]
with server.connect() as c:
 assert c.execute('SELECT COUNT(*) FROM messages WHERE case_name=?',(case,)).fetchone()[0]==5
 assert c.execute('SELECT 1 FROM presentations WHERE case_name=?',(case,)).fetchone()
trace_paths=list(Path(server.CONFIG['debug']['trace_directory']).glob('Demo-*.json'))
assert len(trace_paths)==1
events=json.loads(trace_paths[0].read_text())
assert any(event['event']=='feed.turn.appended' for event in events)
assert any(event['event']=='debug.turns.hidden' for event in events)
index=(server.ROOT/'web/index.html').read_text()
assert '/api/feed/turn/delete' in index and '/api/feed/turn/delete-preview' in index and '/debug' not in index
assert 'hiddenFeedSpeakers' in index and 'navigator.clipboard.writeText' in index
assert not (server.ROOT/'web/debug.html').exists()
print('debug deletion passed')
'''
        p=subprocess.run(['python3','-B','-c',code],cwd=ROOT,env=self.env,text=True,capture_output=True)
        self.assertEqual(p.returncode,0,p.stderr);self.assertIn('passed',p.stdout)

    def test_case_registry_does_not_inventory_workspace_and_trace_never_creates_case_paths(self):
        ghost=self.work/'cases'/'DeletedCase';ghost.mkdir();(ghost/'05_debug').mkdir()
        code='''
import server
server.register_case('Demo')
assert server.case_names()==['Demo']
assert not server.case_exists('DeletedCase')
assert 'case-inventory' not in server.sa_contracts()
print('case registry passed')
'''
        p=subprocess.run(['python3','-B','-c',code],cwd=ROOT,env=self.env,text=True,capture_output=True)
        self.assertEqual(p.returncode,0,p.stderr);self.assertIn('passed',p.stdout)
        code="from tdw_debug import trace;trace('NeverExisted','test.event',value=1)"
        p=subprocess.run(['python3','-B','-c',code],cwd=ROOT,env=self.env,text=True,capture_output=True)
        self.assertEqual(p.returncode,0,p.stderr)
        self.assertFalse((self.work/'cases'/'NeverExisted').exists())
        traces=list((self.work/'logs'/'traces').glob('NeverExisted-*.json'))
        self.assertEqual(len(traces),1)
        self.assertEqual(json.loads(traces[0].read_text())[0]['case'],'NeverExisted')

    def test_debug_container_log_path_is_configured_and_bounded(self):
        code='''
import json
from container_entrypoint import container_log_path
from tdw_config import CONFIG
path=container_log_path(CONFIG,'20261010T230000.000000Z')
assert path.name=='docker-compose-20261010T230000.000000Z.log'
assert path.parent==__import__('pathlib').Path(CONFIG['debug']['container_log_directory'])
print(path)
'''
        p=subprocess.run(['python3','-B','-c',code],cwd=ROOT,env=self.env,text=True,capture_output=True)
        self.assertEqual(p.returncode,0,p.stderr)
        self.assertIn('docker-compose-20261010T230000.000000Z.log',p.stdout)


if __name__=='__main__':unittest.main()
