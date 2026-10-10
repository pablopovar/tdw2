"""TDW group feed and orchestration. SA owns source data and actions."""
import json
import base64
from pathlib import Path
import re
import sqlite3
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs, quote
from ai_staff import MEMBERS
from chat_members import dispatch as dispatch_members
from sa.dispatcher import execute as sa_execute, contracts as sa_contracts, public_actions
from tdw_config import CONFIG, ROOT, path as config_path

WORK = config_path('workspace')
WORK.mkdir(parents=True,exist_ok=True)
DB = config_path('chat_db')
LOCKS = {}
LOCKS_LOCK = threading.Lock()
CASE_QUESTION = CONFIG['onboarding']['case_question']
DOCUMENT_QUESTION = CONFIG['onboarding']['document_question']


def connect():
    c = sqlite3.connect(DB, timeout=CONFIG['server']['sqlite_timeout_seconds'])
    c.row_factory = sqlite3.Row
    return c


with connect() as c:
    c.executescript('''CREATE TABLE IF NOT EXISTS messages
      (id INTEGER PRIMARY KEY, case_name TEXT, speaker TEXT, body TEXT, created REAL);
      CREATE TABLE IF NOT EXISTS jobs
      (case_name TEXT PRIMARY KEY, state TEXT, detail TEXT);
      CREATE TABLE IF NOT EXISTS case_onboarding
      (case_name TEXT PRIMARY KEY, stage TEXT NOT NULL, updated REAL NOT NULL);
      CREATE TABLE IF NOT EXISTS case_descriptions
      (case_name TEXT PRIMARY KEY, description TEXT NOT NULL, updated REAL NOT NULL);
      CREATE TABLE IF NOT EXISTS upload_descriptions
      (case_name TEXT NOT NULL, filename TEXT NOT NULL, description TEXT NOT NULL, updated REAL NOT NULL,
       PRIMARY KEY(case_name,filename));
      CREATE TABLE IF NOT EXISTS search_reviews
      (case_name TEXT NOT NULL, run_id TEXT NOT NULL, seq INTEGER NOT NULL,
       label TEXT NOT NULL, updated REAL NOT NULL, PRIMARY KEY(case_name,run_id,seq));
      CREATE TABLE IF NOT EXISTS prompt_history
      (id INTEGER PRIMARY KEY, case_name TEXT NOT NULL, kind TEXT NOT NULL, content TEXT NOT NULL, created REAL NOT NULL);
      CREATE INDEX IF NOT EXISTS prompt_history_lookup ON prompt_history(case_name,kind,id DESC);
      CREATE TABLE IF NOT EXISTS saved_prompts
      (id INTEGER PRIMARY KEY, name TEXT NOT NULL, kind TEXT NOT NULL, content TEXT NOT NULL, created REAL NOT NULL,
       UNIQUE(kind,content));
      CREATE TABLE IF NOT EXISTS intake_documents
      (id INTEGER PRIMARY KEY, case_name TEXT NOT NULL, file TEXT NOT NULL, document_id TEXT NOT NULL,
       document_type TEXT NOT NULL, summary TEXT NOT NULL, interpretation TEXT NOT NULL,
       reviewed_chars INTEGER NOT NULL, source_truncated INTEGER NOT NULL, created REAL NOT NULL,
       UNIQUE(case_name,file));
      CREATE TABLE IF NOT EXISTS intake_questions
      (id INTEGER PRIMARY KEY, case_name TEXT NOT NULL, document_id INTEGER NOT NULL,
       question TEXT NOT NULL, proposed_answer TEXT NOT NULL, evidence TEXT NOT NULL,
       answer TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'pending',
       created REAL NOT NULL, updated REAL NOT NULL,
       FOREIGN KEY(document_id) REFERENCES intake_documents(id));
      CREATE INDEX IF NOT EXISTS intake_questions_lookup ON intake_questions(case_name,status,id);''')
    c.execute("UPDATE jobs SET state='interrupted',detail='Server restarted; previous operation interrupted.' WHERE state='busy'")


def append(case, speaker, body):
    with connect() as c:
        cursor = c.execute('INSERT INTO messages(case_name,speaker,body,created) VALUES(?,?,?,?)',
                           (case,speaker,json.dumps(body,ensure_ascii=False),time.time()))
    return cursor.lastrowid


def history(case):
    with connect() as c:
        return [dict(r, body=json.loads(r['body'])) for r in c.execute('SELECT * FROM messages WHERE case_name=? ORDER BY id',(case,))]


def status(case, state=None, detail=''):
    with connect() as c:
        if state:
            c.execute('INSERT OR REPLACE INTO jobs VALUES(?,?,?)',(case,state,detail))
        r = c.execute('SELECT state,detail FROM jobs WHERE case_name=?',(case,)).fetchone()
    return dict(r) if r else {'state':'idle','detail':''}


def lock_for(case):
    with LOCKS_LOCK:
        return LOCKS.setdefault(case,threading.Lock())


def background(case, function):
    lock = lock_for(case)
    if not lock.acquire(blocking=False):
        raise ValueError('This case is busy. Wait for the current operation.')
    status(case,'busy','Working')
    def run():
        try:
            function()
            status(case,'idle','Ready')
        except Exception as exc:
            append(case,CONFIG['chat']['system_speaker'],{'text':str(exc)})
            status(case,'error',str(exc))
        finally:
            lock.release()
    threading.Thread(target=run,daemon=True).start()


def onboarding_stage(case):
    with connect() as c:
        try:
            row = c.execute('SELECT stage FROM case_onboarding WHERE case_name=?', (case,)).fetchone()
        except sqlite3.OperationalError:
            row = None
    return row['stage'] if row else None


def set_onboarding_stage(case, stage):
    with connect() as c:
        c.execute('INSERT OR REPLACE INTO case_onboarding VALUES(?,?,?)',
                  (case, stage, time.time()))


def prompt_libraries(case, kind):
    # Seed prompt history from the existing transcript on first use, so the
    # feature includes the last ten prompts already sent before this release.
    with connect() as c:
        try:
            c.execute('BEGIN IMMEDIATE')
            has_history=c.execute('SELECT 1 FROM prompt_history WHERE case_name=? AND kind=? LIMIT 1',
                                  (case,kind)).fetchone()
            if not has_history:
                for row in c.execute('SELECT speaker,body,created FROM messages WHERE case_name=? ORDER BY id', (case,)):
                    if row['speaker']!=CONFIG['chat']['human_speaker']:continue
                    body=json.loads(row['body'])
                    if kind=='message' and isinstance(body.get('text'),str) and body['text'].strip() and not body.get('request'):
                        content=body['text']
                    elif kind=='action' and isinstance(body.get('request'),dict):
                        content=json.dumps(body['request'],ensure_ascii=False,separators=(',',':'))
                    else:continue
                    if len(content)<=CONFIG['chat']['prompt_content_limit_chars']:
                        c.execute('INSERT INTO prompt_history(case_name,kind,content,created) VALUES(?,?,?,?)',
                                  (case,kind,content,row['created']))
                c.execute('''DELETE FROM prompt_history WHERE case_name=? AND kind=? AND id NOT IN
                             (SELECT id FROM prompt_history WHERE case_name=? AND kind=? ORDER BY id DESC LIMIT ?)''',
                          (case,kind,case,kind,CONFIG['chat']['prompt_history_limit']))
        except sqlite3.OperationalError:
            pass
        history = [dict(row) for row in c.execute(
            'SELECT id,content,created FROM prompt_history WHERE case_name=? AND kind=? ORDER BY id DESC LIMIT ?',
            (case, kind, CONFIG['chat']['prompt_history_limit']))]
        saved = [dict(row) for row in c.execute(
            'SELECT id,name,content,created FROM saved_prompts WHERE kind=? ORDER BY id DESC', (kind,))]
    return {'history': history, 'saved': saved}


def record_prompt(case, kind, content):
    if kind not in {'message', 'action'} or not isinstance(content, str) or not content.strip() or len(content)>CONFIG['chat']['prompt_content_limit_chars']:
        raise ValueError('Prompt is empty or too long to keep in history.')
    with connect() as c:
        c.execute('INSERT INTO prompt_history(case_name,kind,content,created) VALUES(?,?,?,?)',
                  (case, kind, content, time.time()))
        c.execute('''DELETE FROM prompt_history WHERE case_name=? AND kind=? AND id NOT IN
                     (SELECT id FROM prompt_history WHERE case_name=? AND kind=? ORDER BY id DESC LIMIT ?)''',
                  (case, kind, case, kind, CONFIG['chat']['prompt_history_limit']))


def save_prompt(kind, name, content):
    if kind not in {'message', 'action'} or not isinstance(content, str) or not content.strip() or len(content)>CONFIG['chat']['prompt_content_limit_chars']:
        raise ValueError('Saved prompt is empty or too long.')
    name = name.strip() if isinstance(name, str) else ''
    if not name:
        name = content.splitlines()[0][:CONFIG['chat']['saved_prompt_name_limit_chars']].strip() or 'Saved prompt'
    if len(name)>CONFIG['chat']['saved_prompt_name_limit_chars']:
        raise ValueError('Saved prompt name exceeds the configured limit.')
    with connect() as c:
        c.execute('INSERT OR IGNORE INTO saved_prompts(name,kind,content,created) VALUES(?,?,?,?)',
                  (name,kind,content,time.time()))
        row=c.execute('SELECT id FROM saved_prompts WHERE kind=? AND content=?',(kind,content)).fetchone()
    return row['id']


def case_description(case):
    with connect() as c:
        row = c.execute('SELECT description FROM case_descriptions WHERE case_name=?', (case,)).fetchone()
    return row['description'] if row else ''


def save_case_description(case, description):
    if not isinstance(description, str) or not description.strip() or len(description) > CONFIG['chat']['message_limit_chars']:
        raise ValueError('Describe the case within the configured message limit.')
    value = description.strip()
    with connect() as c:
        c.execute('INSERT OR REPLACE INTO case_descriptions(case_name,description,updated) VALUES(?,?,?)',
                  (case, value, time.time()))
    set_onboarding_stage(case, 'described')
    append(case, CONFIG['chat']['human_speaker'], {'text': 'Case description (user-provided, not source evidence):\n' + value,
                          'kind': 'case-description'})


def clear_case_feed(case):
    """Remove TDW-owned state after SA has removed the case and its searches."""
    with connect() as c:
        for table in ('intake_questions', 'intake_documents', 'messages', 'jobs',
                      'case_onboarding', 'case_descriptions', 'upload_descriptions',
                      'search_reviews', 'prompt_history'):
            c.execute(f'DELETE FROM {table} WHERE case_name=?', (case,))


def upload_descriptions(case):
    with connect() as c:
        return {r['filename']: r['description'] for r in c.execute(
            'SELECT filename,description FROM upload_descriptions WHERE case_name=?', (case,))}


REVIEW_LABELS = {**CONFIG['reviews']['legacy_labels'], **CONFIG['reviews']['labels']}


def search_review_state(case, run_id):
    summary = sa_execute(case, {'action': 'search-coverage', 'args': {'run_id': run_id, 'limit': 1}})
    with connect() as c:
        rows = c.execute('SELECT seq,label FROM search_reviews WHERE case_name=? AND run_id=?',
                         (case,run_id)).fetchall()
    reviews = {str(row['seq']):row['label'] for row in rows}
    counts = {label:sum(row['label']==label for row in rows) for label in REVIEW_LABELS}
    return {'run':summary,'reviews':reviews,'counts':counts,
            'reviewed':len(rows),'remaining':summary['total_matching_lines']-len(rows)}


def review_search_hit(case, run_id, seq, label):
    if type(seq) is not int or seq < 1 or label not in REVIEW_LABELS:
        raise ValueError('Choose a listed search hit and review label.')
    batch = sa_execute(case, {'action': 'search-batch', 'args': {'run_id': run_id, 'offset': seq-1, 'limit': 1}})
    if not batch['records'] or batch['records'][0]['seq']!=seq:
        raise ValueError('Search hit not found in this case.')
    hit = batch['records'][0]
    with connect() as c:
        earlier = c.execute('SELECT label FROM search_reviews WHERE case_name=? AND run_id=? AND seq=?',
                            (case,run_id,seq)).fetchone()
        c.execute('''INSERT INTO search_reviews(case_name,run_id,seq,label,updated) VALUES(?,?,?,?,?)
                     ON CONFLICT(case_name,run_id,seq) DO UPDATE SET label=excluded.label,updated=excluded.updated''',
                  (case,run_id,seq,label,time.time()))
    append(case, CONFIG['chat']['human_speaker'], {'kind':'search-review','run_id':run_id,'hit_id':hit['hit_id'],
                        'file':hit['file'],'citation':hit['citation'],'label':label,
                        'previous_label':earlier['label'] if earlier else None,
                        'text':f"Reviewed search hit #{seq} in {hit['file']} {hit['citation']}: {REVIEW_LABELS[label]}."})
    return search_review_state(case,run_id)



def model_reply(case, allow_action=True):
    event = 'user.message' if allow_action else 'sa.result'
    dispatch_members(case, event, history, append, sa_reply)


def sa_reply(case,request,causation_id=None,requested_by_message_id=None):
    try:
        result = sa_execute(case,request)
    except Exception as exc:
        result = {'version':CONFIG['sa']['protocol_version'],'status':'error',
                  'case':case,'action':request.get('action') if isinstance(request,dict) else None,
                  'request':request,'error':str(exc)}
    if causation_id: result['causation_id'] = causation_id
    if requested_by_message_id is not None:
        result['requested_by_message_id'] = requested_by_message_id
    append(case,CONFIG['chat']['sa_speaker'],result)
    return result


def run_member_request(case, message_id):
    """Run one human-clicked, structured request created by an AI member."""
    if type(message_id) is not int or message_id < 1:
        raise ValueError('Choose a valid proposed SA request.')
    with connect() as c:
        row = c.execute('SELECT speaker,body FROM messages WHERE id=? AND case_name=?',
                        (message_id,case)).fetchone()
        if not row:
            raise ValueError('The proposed SA request was not found in this case.')
        body = json.loads(row['body'])
        request = body.get('request')
        if (not body.get('member_id') or body.get('request_delivery') != 'one_click' or
            body.get('request_status') != 'pending_user' or not isinstance(request,dict) or
            request.get('action') not in public_actions() or not isinstance(request.get('args'),dict)):
            raise ValueError('This proposed SA request is no longer available.')
        body['request_status'] = 'running'
        c.execute('UPDATE messages SET body=? WHERE id=? AND case_name=?',
                  (json.dumps(body,ensure_ascii=False),message_id,case))
    result = sa_reply(case,request,body.get('causation_id'),message_id)
    with connect() as c:
        row = c.execute('SELECT body FROM messages WHERE id=? AND case_name=?',(message_id,case)).fetchone()
        if row:
            body = json.loads(row['body'])
            body['request_status'] = 'executed' if result.get('status') == 'ok' else 'failed'
            c.execute('UPDATE messages SET body=? WHERE id=? AND case_name=?',
                      (json.dumps(body,ensure_ascii=False),message_id,case))
    if result.get('status') == 'ok' and sa_contracts()[request['action']].get('notify_members'):
        model_reply(case,False)
    return result


def process(case):
    result = sa_reply(case, {'action': 'process-case', 'args': {}})
    if result['status'] != 'ok': raise ValueError(result['error'])
    append(case, CONFIG['chat']['system_speaker'],
           {'text': f'Processing finished. {result["searchable_files"]} searchable text files.',
            'warnings': result['warnings'], 'warning_count': result['warning_count']})


class Handler(BaseHTTPRequestHandler):
    def send_json(self,data,code=200):
        payload=json.dumps(data,ensure_ascii=False).encode()
        self.send_response(code);self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(payload)));self.end_headers();self.wfile.write(payload)

    def do_GET(self):
        try:
            url = urlparse(self.path)
            if url.path=='/':
                payload=(ROOT/'web/index.html').read_bytes()
                self.send_response(200);self.send_header('Content-Type','text/html; charset=utf-8');self.end_headers();self.wfile.write(payload);return
            if url.path=='/intake':
                self.send_response(302);self.send_header('Location','/?'+url.query if url.query else '/')
                self.end_headers();return
            if url.path=='/api/cases':
                inventory=sa_execute('system', {'action':'case-inventory','args':{'list_cases':True}})
                self.send_json({'cases':inventory['cases'], 'members':[
                    {'id':m['id'],'display_name':m['display_name'],'model':m['model']} for m in MEMBERS.values()],
                    'actions':public_actions(), 'theme':CONFIG['theme'], 'dashboard':CONFIG['dashboard'],
                    'case_question':CASE_QUESTION,'document_question':DOCUMENT_QUESTION,
                    'review_labels':CONFIG['reviews']['labels'],
                    'document_description_limit':CONFIG['onboarding']['document_description_limit_chars'],
                    'message_limit':CONFIG['chat']['message_limit_chars'],
                    'poll_interval_ms':CONFIG['server']['poll_interval_ms'],
                    'speakers':{'human':CONFIG['chat']['human_speaker'],'sa':CONFIG['chat']['sa_speaker'],'system':CONFIG['chat']['system_speaker']},
                    'upload_extensions':CONFIG['uploads']['extensions']});return
            if url.path=='/health':
                self.send_json({'ok':True,'members':list(MEMBERS)});return
            if url.path.startswith('/cases/'):
                parts=url.path.strip('/').split('/')
                if len(parts)!=4 or parts[0]!='cases' or parts[2]!='documents':
                    self.send_json({'error':'Not found'},404);return
                case_name,document_id=parts[1],parts[3]
                first=sa_execute(case_name, {'action':'document-chunk','args':{
                    'document_id':document_id,'offset':0,
                    'length':CONFIG['server']['document_stream_chunk_bytes']}})
                filename=first['filename']
                self.send_response(200)
                self.send_header('Content-Type','text/plain; charset=utf-8')
                self.send_header('Content-Length',str(first['bytes']))
                self.send_header('Content-Disposition',f"inline; filename*=UTF-8''{quote(filename)}")
                self.send_header('X-Content-Type-Options','nosniff')
                self.send_header('Cache-Control','no-store')
                self.end_headers()
                chunk=first
                while True:
                    self.wfile.write(base64.b64decode(chunk['content_base64']))
                    if chunk['next_offset'] is None: break
                    chunk=sa_execute(case_name, {'action':'document-chunk','args':{
                        'document_id':document_id,'offset':chunk['next_offset'],
                        'length':CONFIG['server']['document_stream_chunk_bytes']}})
                return
            case=parse_qs(url.query).get('case',[''])[0]
            if url.path=='/file':
                name=parse_qs(url.query).get('file',[''])[0]
                ref=sa_execute(case,{'action':'document-link','args':{'file':name}})
                self.send_response(302);self.send_header('Location',ref['permalink'])
                self.send_header('Cache-Control','no-store');self.end_headers();return
            if url.path=='/api/chat':
                inventory=sa_execute(case, {'action':'case-inventory','args':{}})
                events=history(case)
                latest_run=next((m['body'].get('run_id') for m in reversed(events)
                                 if m['speaker']==CONFIG['chat']['sa_speaker']
                                 and m['body'].get('run_id') and m['body'].get('status')=='ok'
                                 and 'document_coverage' in m['body']),None)
                search=search_review_state(case,latest_run) if latest_run else None
                self.send_json({'messages':events,'job':status(case),'searchable_files':inventory['searchable_files'],
                    'documents':inventory['documents'],'onboarding':onboarding_stage(case),
                    'search':search,
                    'case_question':CASE_QUESTION,'case_description':case_description(case),
                    'document_question':DOCUMENT_QUESTION,'upload_descriptions':upload_descriptions(case),
                    'prompt_libraries':{kind:prompt_libraries(case,kind) for kind in ('message','action')},
                    'uploads':inventory['uploads']});return
            if url.path=='/api/log':
                result=sa_execute(case,{'action':'processing-log','args':{}})
                self.send_json({'log':result['log']});return
            self.send_json({'error':'Not found'},404)
        except Exception as exc:
            self.send_json({'error':str(exc)},400)

    def do_POST(self):
        try:
            url=urlparse(self.path)
            size=int(self.headers.get('Content-Length','0'))
            if url.path=='/api/upload':
                query=parse_qs(url.query,keep_blank_values=True)
                case=query.get('case',[''])[0];name=query.get('name',[''])[0]
                description=query.get('description',[''])[0]
                sa_execute(case, {'action':'case-inventory','args':{}})
                if not isinstance(description,str) or len(description)>CONFIG['onboarding']['document_description_limit_chars']:
                    raise ValueError('Document description exceeds the configured limit.')
                if not 0<size<=CONFIG['server']['upload_limit_bytes']:
                    raise ValueError('Upload size is outside the allowed range.')
                lock=lock_for(case)
                if not lock.acquire(blocking=False):raise ValueError('Case is busy.')
                transfer_dir=Path(CONFIG['sa']['transfer_dir'])
                transfer_dir.mkdir(parents=True,exist_ok=True)
                transfer_id=uuid.uuid4().hex
                temporary=transfer_dir/transfer_id
                try:
                    with temporary.open('xb') as f:
                        remaining=size
                        while remaining:
                            chunk=self.rfile.read(min(CONFIG['server']['upload_chunk_bytes'],remaining))
                            if not chunk:raise ValueError('Incomplete upload.')
                            f.write(chunk);remaining-=len(chunk)
                    result=sa_reply(case,{'action':'upload-document','args':{'name':name,'transfer_id':transfer_id}})
                    if result['status']!='ok':raise ValueError(result['error'])
                    if description.strip():
                        value=description.strip()
                        with connect() as c:
                            c.execute('INSERT INTO upload_descriptions(case_name,filename,description,updated) VALUES(?,?,?,?)',
                                      (case,name,value,time.time()))
                        append(case,CONFIG['chat']['human_speaker'],{'text':f'Document description for {name} (user-provided, not source evidence):\n{value}',
                                            'file':name,'kind':'document-description'})
                    # Prevent querying a stale index after new uploads.
                    status(case,'needs_processing','New documents uploaded. Process before searching.')
                finally:
                    temporary.unlink(missing_ok=True);lock.release()
                self.send_json({'ok':True});return
            if size>CONFIG['server']['request_limit_bytes']:raise ValueError('Request too large.')
            body=json.loads(self.rfile.read(size))
            case=body.get('case','')
            if url.path=='/api/prompts/save':
                sa_execute(case,{'action':'case-inventory','args':{}})
                kind=body.get('kind');content=body.get('content');name=body.get('name','')
                if kind=='action':
                    try:request=json.loads(content)
                    except (ValueError,TypeError):raise ValueError('Save a valid SA action prompt.')
                    if not isinstance(request,dict) or request.get('action') not in public_actions() or not isinstance(request.get('args',{}),dict):
                        raise ValueError('Save a valid SA action prompt.')
                saved_id=save_prompt(kind,name,content)
                self.send_json({'ok':True,'id':saved_id});return
            if url.path=='/api/cases':
                sa_execute(case,{'action':'create-case','args':{}})
                set_onboarding_stage(case, 'foundation')
                append(case,CONFIG['chat']['system_speaker'],{'text':CASE_QUESTION,'kind':'case-question'})
                self.send_json({'ok':True},202);return
            inventory=sa_execute(case,{'action':'case-inventory','args':{}})
            if url.path=='/api/cases/delete':
                if body.get('confirm_name') != case:
                    raise ValueError('Type the exact case name to confirm deletion.')
                lock=lock_for(case)
                if not lock.acquire(blocking=False):
                    raise ValueError('This case is busy. Wait for the current operation.')
                try:
                    result=sa_execute(case,{'action':'delete-case','args':{}})
                    clear_case_feed(case)
                finally:
                    lock.release()
                self.send_json({'ok':True,'case_deleted':case,
                                'deleted_search_runs':result['deleted_search_runs']});return
            if url.path=='/api/case-description':
                save_case_description(case,body.get('description'))
                self.send_json({'ok':True});return
            if url.path=='/api/search/review':
                result=review_search_hit(case,body.get('run_id'),body.get('seq'),body.get('label'))
                self.send_json(result);return
            if url.path=='/api/process':
                background(case,lambda:process(case));self.send_json({'ok':True},202);return
            if url.path not in ['/api/message','/api/action','/api/member-request']:raise ValueError('Unknown endpoint.')
            if onboarding_stage(case)=='foundation':
                raise ValueError(CASE_QUESTION)
            if status(case)['state'] in {'needs_processing','interrupted','error'} and not inventory['searchable_files'] and onboarding_stage(case)!='foundation':raise ValueError('Process documents before starting the investigation.')
            if status(case)['state']=='needs_processing':raise ValueError('Process newly uploaded documents first.')
            if url.path=='/api/member-request':
                message_id=body.get('message_id')
                background(case,lambda:run_member_request(case,message_id))
            elif url.path=='/api/message':
                text=body.get('text','')
                if not isinstance(text,str) or not text.strip() or len(text)>CONFIG['chat']['message_limit_chars']:raise ValueError('Enter a message within the configured limit.')
                record_prompt(case,'message',text)
                def chat():
                    append(case,CONFIG['chat']['human_speaker'],{'text':text});model_reply(case)
                background(case,chat)
            else:
                request=body.get('request',{})
                if not isinstance(request,dict) or request.get('action') not in public_actions():
                    raise ValueError('Choose a public SA action.')
                record_prompt(case,'action',json.dumps(request,ensure_ascii=False,separators=(',',':')))
                def action():
                    append(case,CONFIG['chat']['human_speaker'],{'text':'Request to SA','request':request})
                    result=sa_reply(case,request)
                    if result.get('status')=='ok' and sa_contracts()[request['action']].get('notify_members'):
                        model_reply(case,False)
                background(case,action)
            self.send_json({'ok':True},202)
        except Exception as exc:
            self.send_json({'error':str(exc)},400)


if __name__=='__main__':
    config_path('cases').mkdir(parents=True,exist_ok=True)
    ThreadingHTTPServer((CONFIG['server']['host'],CONFIG['server']['port']),Handler).serve_forever()
