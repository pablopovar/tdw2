import json
from pathlib import Path
import tempfile
import sqlite3
import unittest
from unittest.mock import patch
from sa import engine
import server


class SATests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.root=Path(self.tmp.name)
        self.base=self.root/'Demo/03_processing/034_text_concatenated'
        self.base.mkdir(parents=True)
        (self.base/'a.txt').write_text('Before\nCPR CPR\nNo resuscitation performed.\nAfter\n')
        (self.base/'b.txt').write_text('cpr discussed only.\n')
        self.p=patch.object(engine,'CASES',self.root);self.p.start()
    def tearDown(self):
        self.p.stop();self.tmp.cleanup()
    def test_occurrences_and_pagination(self):
        a=engine.execute('Demo',{'action':'find','args':{'text':'CPR','limit':2}})
        b=engine.execute('Demo',{'action':'find','args':{'text':'CPR','offset':2,'limit':2}})
        self.assertEqual(a['total_occurrences'],3)
        self.assertEqual(a['next_offset'],2)
        self.assertTrue(b['complete'])
        self.assertEqual([x['match_column'] for x in a['records']],[1,5])
    def test_context_preserves_negation(self):
        r=engine.execute('Demo',{'action':'word-context','args':{'text':'CPR','file':'a.txt','before':1,'after':1}})
        self.assertIn('No resuscitation performed.',r['records'][0]['text'])
        self.assertEqual(r['records'][0]['citation'],'[a.txt:L1-L3]')
    def test_no_shell_or_path_escape(self):
        for request in [{'action':'shell','args':{'command':'pwd'}}, {'action':'read-range','args':{'file':'../../secret'}}]:
            with self.assertRaises(ValueError):engine.execute('Demo',request)
        with self.assertRaises(ValueError):engine.execute('../Demo',{'action':'list-files'})
    def test_invalid_range(self):
        with self.assertRaises(ValueError):engine.execute('Demo',{'action':'read-range','args':{'file':'a.txt','start':50,'end':51}})
    def test_index_inventory_excludes_generated_aggregate(self):
        folder=self.root/'Demo/04_retrieval_index';folder.mkdir()
        with sqlite3.connect(folder/'case_search.sqlite') as c:
            c.execute('CREATE TABLE documents(source_path TEXT)')
            c.executemany('INSERT INTO documents VALUES(?)',[('a.txt',),('b.txt',)])
        (self.base/'text_concatenated.txt').write_text('CPR CPR CPR')
        self.assertEqual(engine.execute('Demo',{'action':'find','args':{'text':'CPR'}})['total_occurrences'],3)
    def test_original_sample_counts(self):
        r=engine.execute('Demo',{'action':'match-word-files','args':{'text':'CPR'}})
        self.assertIn('a.txt: 2 occurrences',r['output'])
        self.assertIn('b.txt: 1 occurrence',r['output'])
    def test_nested_chat_envelope_is_accepted(self):
        r=engine.execute('Demo',{'action':'find','args':{'action':'find','args':{'text':'CPR','limit':1}}})
        self.assertEqual(r['total_occurrences'],3)
        self.assertEqual(len(r['records']),1)
        self.assertEqual(r['request']['args']['args']['text'],'CPR')
    def test_term_search_or_ordered_subsequence_and_and(self):
        (self.base/'a.txt').write_text('Mario and Rodriguez here. Silo later.')
        (self.base/'b.txt').write_text('Silo Cobos Rodriguez Luis Mario.')
        terms=['Mario','Luis','Rodriguez','Cobos','Silo']
        any_result=engine.execute('Demo',{'action':'find-any','args':{'terms':terms}})
        seq_result=engine.execute('Demo',{'action':'find-sequence','args':{'terms':terms,'min_terms':2}})
        all_result=engine.execute('Demo',{'action':'find-all','args':{'terms':terms}})
        self.assertEqual(any_result['documents_found'],2)
        self.assertIn('a.txt',[r['file'] for r in seq_result['records']]) # Mario before Rodriguez
        self.assertNotIn('b.txt',[r['file'] for r in seq_result['records']]) # reversed order
        self.assertEqual(all_result['documents_found'],1) # all terms, any order
    def test_all_terms_can_appear_in_separate_lines(self):
        (self.base/'split.txt').write_text('Mario\nLuis\nRodriguez\nCobos\nSilo\n')
        r=engine.execute('Demo',{'action':'find-all','args':{'terms':['Mario','Luis','Rodriguez','Cobos','Silo']}})
        self.assertIn('split.txt',[x['file'] for x in r['records']])
    def test_read_file_preserves_verbatim_text_and_hash(self):
        original='  First line\r\nSecond line  \n'
        (self.base/'verbatim.txt').write_bytes(original.encode())
        r=engine.execute('Demo',{'action':'read-file','args':{'file':'verbatim.txt'}})
        self.assertEqual(r['text'],original)
        self.assertEqual(r['bytes'],len(original.encode()))
        self.assertEqual(r['sha256'],__import__('hashlib').sha256(original.encode()).hexdigest())
    def test_permanent_document_link_survives_reprocessing(self):
        first=engine.execute('Demo',{'action':'list-files','args':{}})['records'][0]
        (self.base/'a.txt').write_text('new processed generation\n')
        second=engine.execute('Demo',{'action':'list-files','args':{}})['records'][0]
        self.assertEqual(first['document_id'],second['document_id'])
        self.assertEqual(first['permalink'],second['permalink'])
        self.assertEqual(server.read_permanent_document('Demo',first['document_id']),b'new processed generation\n')
    def test_search_results_include_permanent_links(self):
        result=engine.execute('Demo',{'action':'find','args':{'text':'CPR'}})
        self.assertTrue(result['records'][0]['permalink'].startswith('/cases/Demo/documents/'))
    def test_prompt_history_keeps_ten_and_saved_prompts_persist(self):
        db=self.root/'prompts.sqlite'
        with patch.object(server,'DB',db):
            with server.connect() as c:
                c.execute('CREATE TABLE prompt_history(id INTEGER PRIMARY KEY,case_name TEXT,kind TEXT,content TEXT,created REAL)')
                c.execute('CREATE TABLE saved_prompts(id INTEGER PRIMARY KEY,name TEXT,kind TEXT,content TEXT,created REAL,UNIQUE(kind,content))')
                c.execute('CREATE TABLE messages(id INTEGER PRIMARY KEY,case_name TEXT,speaker TEXT,body TEXT,created REAL)')
                c.execute('INSERT INTO messages VALUES(1,\'Legacy\',\'User\',?,1)',(json.dumps({'text':'Earlier question'}),))
                c.execute('INSERT INTO messages VALUES(2,\'Legacy\',\'User\',?,2)',(json.dumps({'text':'Request to SA','request':{'action':'find','args':{'text':'CPR'}}}),))
            self.assertEqual(server.prompt_libraries('Legacy','message')['history'][0]['content'],'Earlier question')
            self.assertEqual(json.loads(server.prompt_libraries('Legacy','action')['history'][0]['content'])['action'],'find')
            server.save_prompt('message','Core timeline','Build a source-cited timeline.')
            for i in range(12):server.record_prompt('Demo','message',f'Question {i}')
            library=server.prompt_libraries('Demo','message')
            self.assertEqual(len(library['history']),10)
            self.assertEqual(library['history'][0]['content'],'Question 11')
            self.assertEqual(library['history'][-1]['content'],'Question 2')
            self.assertEqual(library['saved'][0]['name'],'Core timeline')
            self.assertEqual(server.save_prompt('message','Duplicate name','Build a source-cited timeline.'),library['saved'][0]['id'])
    def test_read_only_file_view_serves_indexed_text_and_rejects_unknown_paths(self):
        (self.base/'report.txt').write_bytes(b'  report\nverbatim\n')
        self.assertEqual(server.read_indexed_file('Demo','report.txt'),b'  report\nverbatim\n')
        with self.assertRaises(ValueError):server.read_indexed_file('Demo','../secret.txt')
    def test_model_receives_sa_result_and_no_hidden_loop(self):
        captured=[]
        class Response:
            def __init__(self,payload):self.payload=payload
            def __enter__(self):return self
            def __exit__(self,*args):pass
            def read(self):return json.dumps(self.payload).encode()
        replies=[{'text':'I will search.','action':'find','args':{'text':'CPR'}},
                 {'text':'SA found 3 literal occurrences, not 3 events.','action':'find','args':{'text':'again'}}]
        def gateway(req,timeout):
            captured.append(json.loads(req.data))
            return Response({'message':{'content':json.dumps(replies.pop(0))}})
        db=self.root/'chat.sqlite'
        with patch.object(server,'DB',db),patch.object(server,'urlopen',gateway):
            with server.connect() as c:
                c.execute('CREATE TABLE messages(id INTEGER PRIMARY KEY,case_name TEXT,speaker TEXT,body TEXT,created REAL)')
                c.execute('CREATE TABLE case_onboarding(case_name TEXT PRIMARY KEY,stage TEXT,updated REAL)')
            server.set_onboarding_stage('Demo','documents')
            server.append('Demo','User',{'text':'Find CPR'})
            server.model_reply('Demo')
            events=server.history('Demo')
            self.assertEqual([e['speaker'] for e in events],['User','Model','SA','Model'])
            self.assertIn('separate Intake participant handles',captured[0]['messages'][0]['content'])
            self.assertIn('total_occurrences',json.dumps(captured[1]['messages']))
            self.assertEqual(len(captured),2)

    def test_intake_review_question_approval_and_chat_context(self):
        (self.base/'intake.txt').write_text('Facility transfer occurred on 2024-03-02.\n')
        db=self.root/'intake-chat.sqlite'
        class Response:
            def __enter__(self):return self
            def __exit__(self,*args):pass
            def read(self):return json.dumps({'message':{'content':json.dumps({
                'document_type':'facility record','summary':'Transfer noted [intake.txt:L1-L1].',
                'interpretation':'May matter to the assignment [intake.txt:L1-L1].',
                'questions':[{'question':'Which facility does this refer to?',
                    'proposed_answer':'The page does not identify it.','evidence':'[intake.txt:L1-L1]'}]})}}).encode()
        with patch.object(server,'DB',db),patch.object(server,'urlopen',lambda *a,**k:Response()):
            with server.connect() as c:
                c.execute('CREATE TABLE messages(id INTEGER PRIMARY KEY,case_name TEXT,speaker TEXT,body TEXT,created REAL)')
                c.execute('CREATE TABLE intake_documents(id INTEGER PRIMARY KEY,case_name TEXT,file TEXT,document_id TEXT,document_type TEXT,summary TEXT,interpretation TEXT,reviewed_chars INTEGER,source_truncated INTEGER,created REAL,UNIQUE(case_name,file))')
                c.execute("CREATE TABLE intake_questions(id INTEGER PRIMARY KEY,case_name TEXT,document_id INTEGER,question TEXT,proposed_answer TEXT,evidence TEXT,answer TEXT DEFAULT '',status TEXT DEFAULT 'pending',created REAL,updated REAL)")
            result=server.analyze_next_document('Demo')
            self.assertEqual(result['questions_created'],1)
            data=server.intake_data('Demo')
            q=data['questions'][0]
            self.assertEqual(q['status'],'pending')
            server.resolve_intake_question('Demo',q['id'],'answer','Channa says this is the rehab facility.')
            self.assertIn('User-approved intake context',server.approved_intake_context('Demo'))
            event=server.history('Demo')[0]
            self.assertEqual(event['speaker'],'Intake')
            self.assertIn('Channa says this is the rehab facility.',event['body']['text'])
            data=server.intake_data('Demo')
            self.assertEqual(data['questions'],[])
            self.assertEqual(data['waiting_count'],0)
            self.assertEqual(data['resolved_count'],1)

    def test_intake_accepts_ollama_provisional_interpretation_and_string_questions(self):
        (self.base/'no-question.txt').write_text('A facility record dated 2024-03-02.\n')
        db=self.root/'intake-no-questions.sqlite'
        class Response:
            def __enter__(self):return self
            def __exit__(self,*args):pass
            def read(self):return json.dumps({'message':{'content':json.dumps({
                'type':'facility record','description':'Record dated 2024-03-02 [no-question.txt:L1-L1].',
                'provisional_case_interpretation':'Relevance is not yet clear.',
                'questions':['Which facility does this refer to?']})}}).encode()
        with patch.object(server,'DB',db),patch.object(server,'urlopen',lambda *a,**k:Response()):
            with server.connect() as c:
                c.execute('CREATE TABLE intake_documents(id INTEGER PRIMARY KEY,case_name TEXT,file TEXT,document_id TEXT,document_type TEXT,summary TEXT,interpretation TEXT,reviewed_chars INTEGER,source_truncated INTEGER,created REAL,UNIQUE(case_name,file))')
                c.execute("CREATE TABLE intake_questions(id INTEGER PRIMARY KEY,case_name TEXT,document_id INTEGER,question TEXT,proposed_answer TEXT,evidence TEXT,answer TEXT DEFAULT '',status TEXT DEFAULT 'pending',created REAL,updated REAL)")
            result=server.analyze_next_document('Demo')
            self.assertEqual(result['questions_created'],1)
            self.assertEqual(server.intake_data('Demo')['documents'][0]['document_type'],'facility record')
            self.assertEqual(server.intake_data('Demo')['questions'][0]['question'],'Which facility does this refer to?')


if __name__=='__main__':unittest.main()
