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
from workbench_presentation import present_sa_result
from tdw_debug import enabled as debug_enabled, trace as debug_trace

WORK = config_path('workspace')
WORK.mkdir(parents=True,exist_ok=True)
DB = config_path('chat_db')
LOCKS = {}
LOCKS_LOCK = threading.Lock()
FEED_CHANGES = threading.Condition()
FEED_REVISIONS = {}
JOB_REVISIONS = {}
CASE_REMOVAL_REVISIONS = {}
CASE_QUESTION = CONFIG['onboarding']['case_question']
DOCUMENT_QUESTION = CONFIG['onboarding']['document_question']


def notify_feed_changed(case, event='turn'):
    with FEED_CHANGES:
        revisions = {'turn':FEED_REVISIONS,'job':JOB_REVISIONS,'case-removed':CASE_REMOVAL_REVISIONS}
        revisions[event][case] = revisions[event].get(case, 0) + 1
        FEED_CHANGES.notify_all()


def sa_operation(case, request, origin):
    """Trace TDW-to-SA operations that do not necessarily create a feed turn."""
    started = time.time()
    debug_trace(case, 'sa.operation.started', origin=origin, request=request)
    try:
        result = sa_execute(case, request)
    except Exception as exc:
        debug_trace(case, 'sa.operation.failed', origin=origin, request=request,
                    elapsed_ms=round((time.time()-started)*1000, 3), error=str(exc))
        raise
    debug_trace(case, 'sa.operation.completed', origin=origin, request=request, result=result,
                elapsed_ms=round((time.time()-started)*1000, 3))
    return result


def connect():
    c = sqlite3.connect(DB, timeout=CONFIG['server']['sqlite_timeout_seconds'])
    c.row_factory = sqlite3.Row
    return c


with connect() as c:
    c.executescript('''CREATE TABLE IF NOT EXISTS messages
      (id INTEGER PRIMARY KEY, case_name TEXT, speaker TEXT, body TEXT, created REAL);
      CREATE TABLE IF NOT EXISTS case_registry
      (case_name TEXT PRIMARY KEY, created REAL NOT NULL);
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
      CREATE TABLE IF NOT EXISTS presentations
      (case_name TEXT NOT NULL, source_message_id INTEGER NOT NULL,
       presentation_message_id INTEGER NOT NULL, created REAL NOT NULL,
       PRIMARY KEY(case_name,source_message_id), UNIQUE(presentation_message_id));
      CREATE TABLE IF NOT EXISTS review_queue
      (id INTEGER PRIMARY KEY, case_name TEXT NOT NULL, source_message_id INTEGER NOT NULL,
       member_id TEXT NOT NULL, item_index INTEGER NOT NULL, kind TEXT NOT NULL,
       content TEXT NOT NULL, proposed_answer TEXT NOT NULL DEFAULT '', source_turn_ids TEXT NOT NULL,
       status TEXT NOT NULL DEFAULT 'pending', human_answer TEXT NOT NULL DEFAULT '',
       decision_note TEXT NOT NULL DEFAULT '', created REAL NOT NULL, updated REAL NOT NULL,
       UNIQUE(case_name,source_message_id,item_index));
      CREATE TABLE IF NOT EXISTS living_turns
      (case_name TEXT NOT NULL, member_id TEXT NOT NULL, artifact_key TEXT NOT NULL,
       message_id INTEGER NOT NULL UNIQUE, revision INTEGER NOT NULL, updated REAL NOT NULL,
       PRIMARY KEY(case_name,member_id,artifact_key));
      CREATE INDEX IF NOT EXISTS review_queue_lookup ON review_queue(case_name,status,id);
      CREATE INDEX IF NOT EXISTS intake_questions_lookup ON intake_questions(case_name,status,id);''')
    c.execute("UPDATE jobs SET state='interrupted',detail='Server restarted; previous operation interrupted.' WHERE state='busy'")


def case_names():
    with connect() as c:
        return [row['case_name'] for row in c.execute(
            'SELECT case_name FROM case_registry ORDER BY case_name')]


def case_exists(case):
    if not isinstance(case, str) or not case:
        return False
    with connect() as c:
        return c.execute('SELECT 1 FROM case_registry WHERE case_name=?', (case,)).fetchone() is not None


def require_case(case):
    if not case_exists(case):
        raise ValueError('Choose an existing case.')


def register_case(case):
    with connect() as c:
        c.execute('INSERT INTO case_registry(case_name,created) VALUES(?,?)', (case,time.time()))


def append(case, speaker, body):
    member = next((m for m in MEMBERS.values() if m['display_name'] == speaker), None)
    living = bool(member and member.get('feed_turn_mode') == 'living')
    stored_body = dict(body)
    with connect() as c:
        prior_history = _history_with_connection(c, case)
        local_to_internal = {item['turn_number']: item['id'] for item in prior_history}
        previous = None
        revision = 1
        if living:
            previous = c.execute('''SELECT message_id,revision FROM living_turns
                                    WHERE case_name=? AND member_id=? AND artifact_key=?''',
                                 (case, member['id'], member['living_key'])).fetchone()
            revision = previous['revision'] + 1 if previous else 1
            stored_body.update(kind='living-member-artifact', artifact_key=member['living_key'],
                               revision=revision)
        cursor = c.execute('INSERT INTO messages(case_name,speaker,body,created) VALUES(?,?,?,?)',
                           (case,speaker,json.dumps(stored_body,ensure_ascii=False),time.time()))
        if living:
            c.execute('''INSERT INTO living_turns(case_name,member_id,artifact_key,message_id,revision,updated)
                         VALUES(?,?,?,?,?,?)
                         ON CONFLICT(case_name,member_id,artifact_key) DO UPDATE SET
                         message_id=excluded.message_id,revision=excluded.revision,updated=excluded.updated''',
                      (case,member['id'],member['living_key'],cursor.lastrowid,revision,time.time()))
        if member and member.get('can_submit_review_items'):
            source_ids = set()
            review_items = body.get('review_items', [])
            review_updates = body.get('review_updates', [])
            if (not isinstance(review_items, list) or not isinstance(review_updates, list) or
                len(review_items) > CONFIG['review_queue']['max_items_per_turn'] or
                len(review_updates) > CONFIG['review_queue']['max_items_per_turn']):
                raise ValueError('The review specialist returned too many or malformed review items.')
            for item in review_items:
                if not isinstance(item,dict) or not isinstance(item.get('source_turn_ids'),list):
                    raise ValueError('The review specialist returned an invalid review item.')
                if any(type(turn_id) is not int or turn_id < 1 for turn_id in item['source_turn_ids']):
                    raise ValueError('The review specialist returned an invalid source turn reference.')
                source_ids.update(item['source_turn_ids'])
            for update in review_updates:
                if not isinstance(update,dict) or not isinstance(update.get('source_turn_ids'),list):
                    raise ValueError('The review specialist returned an invalid proposed resolution.')
                if any(type(turn_id) is not int or turn_id < 1 for turn_id in update['source_turn_ids']):
                    raise ValueError('The review specialist returned an invalid source turn reference.')
                source_ids.update(update['source_turn_ids'])
            if any(type(value) is not int or value < 1 for value in source_ids):
                raise ValueError('A review proposal referenced an invalid feed turn.')
            if source_ids:
                if any(turn not in local_to_internal for turn in source_ids):
                    raise ValueError('A review proposal referenced a missing or non-SA feed turn.')
                internal_source_ids = {local_to_internal[turn] for turn in source_ids}
                placeholders = ','.join('?' for _ in internal_source_ids)
                rows = c.execute(f'SELECT id FROM messages WHERE case_name=? AND speaker=? AND id IN ({placeholders})',
                                  (case, CONFIG['chat']['sa_speaker'], *sorted(internal_source_ids))).fetchall()
                if {row['id'] for row in rows} != internal_source_ids:
                    raise ValueError('A review proposal referenced a missing or non-SA feed turn.')
            else:
                internal_source_ids = set()
            for index, item in enumerate(review_items):
                if (not isinstance(item, dict) or item.get('kind') not in {'question', 'interpretation'} or
                    not isinstance(item.get('content'), str) or not item['content'].strip() or
                    len(item['content']) > CONFIG['review_queue']['item_text_limit_chars'] or
                    not isinstance(item.get('source_turn_ids'), list) or not item['source_turn_ids']):
                    raise ValueError('The review specialist returned an invalid review item.')
                if item['kind'] == 'question' and item.get('proposed_answer'):
                    raise ValueError('A clarification question cannot include a proposed answer.')
                if item['kind'] == 'interpretation' and (not isinstance(item.get('proposed_answer'), str) or not item['proposed_answer'].strip()):
                    raise ValueError('An interpretation needs a proposed answer for human review.')
                c.execute('''INSERT INTO review_queue
                    (case_name,source_message_id,member_id,item_index,kind,content,proposed_answer,source_turn_ids,created,updated)
                    VALUES(?,?,?,?,?,?,?,?,?,?)''',
                    (case,cursor.lastrowid,member['id'],index,item['kind'],item['content'],
                     item.get('proposed_answer',''),json.dumps(sorted(local_to_internal[t] for t in item['source_turn_ids'])),time.time(),time.time()))
            for update in review_updates:
                if (not isinstance(update, dict) or type(update.get('queue_id')) is not int or
                    not isinstance(update.get('proposed_answer'), str) or not update['proposed_answer'].strip() or
                    len(update['proposed_answer']) > CONFIG['review_queue']['item_text_limit_chars'] or
                    not isinstance(update.get('source_turn_ids'), list) or not update['source_turn_ids']):
                    raise ValueError('The review specialist returned an invalid proposed resolution.')
                current=c.execute("SELECT source_turn_ids FROM review_queue WHERE id=? AND case_name=? AND status IN ('pending','rejected_pending_revision')",
                                   (update['queue_id'],case)).fetchone()
                if not current: raise ValueError('The review specialist tried to update an unavailable queue item.')
                if any(turn not in local_to_internal for turn in update['source_turn_ids']):
                    raise ValueError('A review proposal referenced a missing or non-SA feed turn.')
                update_internal_ids = [local_to_internal[t] for t in update['source_turn_ids']]
                valid = c.execute('SELECT id FROM messages WHERE case_name=? AND speaker=? AND id IN (' + ','.join('?' for _ in update_internal_ids) + ')',
                                  (case, CONFIG['chat']['sa_speaker'], *update_internal_ids)).fetchall()
                if {row['id'] for row in valid} != set(update_internal_ids):
                    raise ValueError('A review proposal referenced a missing or non-SA feed turn.')
                preserved=sorted(set(json.loads(current['source_turn_ids'])+update_internal_ids))
                changed = c.execute('''UPDATE review_queue SET proposed_answer=?,source_turn_ids=?,status='resolved_pending_approval',updated=?
                                       WHERE id=? AND case_name=? AND status IN ('pending','rejected_pending_revision') ''',
                                    (update['proposed_answer'],json.dumps(preserved),time.time(),
                                     update['queue_id'],case)).rowcount
                if not changed:
                    raise ValueError('The review specialist tried to update an unavailable queue item.')
    message_id = cursor.lastrowid
    notify_feed_changed(case)
    debug_trace(case, 'feed.turn.appended',
                message_id=message_id, previous_message_id=previous['message_id'] if previous else None,
                speaker=speaker, body=stored_body)
    return message_id


def _history_with_connection(c, case):
    rows = c.execute('SELECT * FROM messages WHERE case_name=? ORDER BY id',(case,)).fetchall()
    living_ids = {row['message_id'] for row in c.execute(
        'SELECT message_id FROM living_turns WHERE case_name=?',(case,))}
    current_presentations = {row['presentation_message_id'] for row in c.execute(
        'SELECT presentation_message_id FROM presentations WHERE case_name=?',(case,))}
    hidden = set()
    request_status = {}
    for row in rows:
        body = json.loads(row['body'])
        if not isinstance(body, dict):
            continue
        kind = body.get('kind')
        if kind == 'feed-tombstone':
            hidden.update(value for value in body.get('message_ids', []) if type(value) is int)
        elif kind == 'living-member-artifact' and row['id'] not in living_ids:
            hidden.add(row['id'])
        elif kind == 'sa-presentation' and row['id'] not in current_presentations:
            hidden.add(row['id'])
        elif kind == 'request-status-event':
            request_status[body.get('request_message_id')] = body.get('request_status')
            hidden.add(row['id'])
    hidden.update(row['id'] for row in rows
                  if isinstance(json.loads(row['body']),dict) and
                  json.loads(row['body']).get('kind') in {'feed-tombstone','request-status-event'})
    visible_rows = [row for row in rows if row['id'] not in hidden]
    id_to_turn = {row['id']: turn for turn, row in enumerate(visible_rows, 1)}
    result = []
    for turn, row in enumerate(visible_rows, 1):
        body = json.loads(row['body'])
        if isinstance(body, dict):
            if row['id'] in request_status:
                body['request_status'] = request_status[row['id']]
            if body.get('requested_by_message_id') in id_to_turn:
                body['requested_by_turn_number'] = id_to_turn[body['requested_by_message_id']]
            if body.get('kind') == 'sa-presentation' and body.get('source_message_id') in id_to_turn:
                body['source_turn_number'] = id_to_turn[body['source_message_id']]
            if body.get('kind') == 'review-decision':
                body['source_turn_ids'] = [id_to_turn[mid] for mid in body.get('source_turn_ids', []) if mid in id_to_turn]
        result.append(dict(row, turn_number=turn, body=body))
    return result


def history(case):
    with connect() as c:
        return _history_with_connection(c, case)


def feed_view(events):
    """Add deterministic human rendering without changing stored turns/results."""
    specs = sa_contracts()
    rendered = []
    for event in events:
        item = dict(event)
        if item['speaker'] == CONFIG['chat']['sa_speaker']:
            body = item['body']
            item['display_text'] = present_sa_result(body, specs.get(body.get('action')))
        elif isinstance(item.get('body'), dict) and isinstance(item['body'].get('request'), dict):
            body = item['body']
            request = item['body']['request']
            action = request.get('action')
            args = request.get('args', {})
            if isinstance(action, str) and isinstance(args, dict):
                description = specs.get(action, {}).get('description', action)
                lines = [body.get('text', '').strip(), f"Search Authority request: {description}"]
                for name, value in args.items():
                    if name in {'offset', 'limit', 'run_id'}:
                        continue
                    label = name.replace('_', ' ').capitalize()
                    if isinstance(value, list):
                        shown = '; '.join(str(part) for part in value)
                    elif isinstance(value, bool):
                        shown = 'yes' if value else 'no'
                    else:
                        shown = str(value)
                    lines.append(f"{label}: {shown}")
                item['display_text'] = '\n'.join(line for line in lines if line)
        rendered.append(item)
    return rendered


def get_review_queue(case):
    with connect() as c:
        rows = c.execute('''SELECT id,source_message_id,member_id,kind,content,proposed_answer,
                                   source_turn_ids,status,human_answer,decision_note,created,updated
                            FROM review_queue WHERE case_name=? ORDER BY
                            CASE status WHEN 'pending' THEN 0 WHEN 'resolved_pending_approval' THEN 0 WHEN 'rejected_pending_revision' THEN 0 ELSE 1 END,
                            id''', (case,)).fetchall()
    visible = {message['id']: message['turn_number'] for message in history(case)}
    result = []
    for row in rows:
        source_ids = json.loads(row['source_turn_ids'])
        if row['source_message_id'] not in visible or any(mid not in visible for mid in source_ids):
            continue
        result.append(dict(row, source_turn_ids=[visible[mid] for mid in source_ids]))
    return result


def decide_review_item(case, queue_id, decision, answer='', note=''):
    if type(queue_id) is not int or queue_id < 1:
        raise ValueError('Choose a valid review item.')
    if decision not in {'approve','reject','defer'}:
        raise ValueError('Choose approve, reject, or defer.')
    if not isinstance(answer, str) or len(answer) > CONFIG['review_queue']['item_text_limit_chars']:
        raise ValueError('The human answer is too long.')
    if not isinstance(note, str) or len(note) > CONFIG['review_queue']['item_text_limit_chars']:
        raise ValueError('The review note is too long.')
    with connect() as c:
        c.execute('BEGIN IMMEDIATE')
        row = c.execute('SELECT * FROM review_queue WHERE id=? AND case_name=?',
                        (queue_id,case)).fetchone()
        if not row or row['status'] not in {'pending','resolved_pending_approval','rejected_pending_revision'}:
            raise ValueError('This review item is no longer waiting for a decision.')
        accepted = answer.strip() or row['proposed_answer'].strip()
        if decision == 'approve' and not accepted:
            raise ValueError('Enter an answer before approving this item.')
        status_value = {'approve':'approved','reject':'rejected_pending_revision','defer':'pending'}[decision]
        c.execute('UPDATE review_queue SET status=?,human_answer=?,decision_note=?,updated=? WHERE id=? AND case_name=?',
                  (status_value,accepted if decision=='approve' else '',note.strip(),time.time(),queue_id,case))
        label = {'question':'clarification','interpretation':'interpretation'}[row['kind']]
        if decision == 'approve':
            text = f"Human-approved {label} from review item #{queue_id}:\n{accepted}"
        elif decision == 'reject':
            text = f"Human rejected {label} from review item #{queue_id}; it remains in the review queue for revision."
            if note.strip(): text += f"\nCorrection or reason: {note.strip()}"
        else:
            text = f"Human left {label} from review item #{queue_id} in the review queue."
            if note.strip(): text += f"\nNote: {note.strip()}"
        body = {'kind':'review-decision','review_item_id':queue_id,'decision':decision,
                'text':text,'source_turn_ids':json.loads(row['source_turn_ids'])}
        cursor = c.execute('INSERT INTO messages(case_name,speaker,body,created) VALUES(?,?,?,?)',
                           (case,CONFIG['chat']['human_speaker'],json.dumps(body,ensure_ascii=False),time.time()))
        result = {'message_id':cursor.lastrowid,'status':status_value,'human_answer':accepted}
    notify_feed_changed(case)
    return result


def present_sa_message(case, source_message_id):
    """Append one deterministic readable view of an existing SA turn."""
    if type(source_message_id) is not int or source_message_id < 1:
        raise ValueError('Choose a valid Search Authority turn.')
    with connect() as c:
        c.execute('BEGIN IMMEDIATE')
        row = c.execute('SELECT speaker,body FROM messages WHERE id=? AND case_name=?',
                        (source_message_id, case)).fetchone()
        if not row or row['speaker'] != CONFIG['chat']['sa_speaker']:
            raise ValueError('The selected turn is not a Search Authority result in this case.')
        visible_ids = {item['id'] for item in _history_with_connection(c, case)}
        if source_message_id not in visible_ids:
            raise ValueError('The selected Search Authority result is hidden from the current feed.')
        result = json.loads(row['body'])
        contract = sa_contracts().get(result.get('action'))
        readable = present_sa_result(result, contract)
        body = {'kind': 'sa-presentation', 'source_message_id': source_message_id,
                'action': result.get('action'), 'text': readable}
        existing = c.execute('SELECT presentation_message_id FROM presentations WHERE case_name=? AND source_message_id=?',
                              (case, source_message_id)).fetchone()
        if existing:
            presentation_id = existing['presentation_message_id']
            saved = c.execute('SELECT body FROM messages WHERE id=? AND case_name=?',
                              (presentation_id, case)).fetchone()
            if saved and json.loads(saved['body']) == body and presentation_id in visible_ids:
                return {'message_id': presentation_id, 'already_presented': True, 'refreshed': False}
            else:
                cursor = c.execute('INSERT INTO messages(case_name,speaker,body,created) VALUES(?,?,?,?)',
                                   (case, CONFIG['chat']['workbench_speaker'],
                                    json.dumps(body, ensure_ascii=False), time.time()))
                presentation_id = cursor.lastrowid
                c.execute('UPDATE presentations SET presentation_message_id=? WHERE case_name=? AND source_message_id=?',
                          (presentation_id, case, source_message_id))
            notify_feed_changed(case)
            return {'message_id': presentation_id, 'already_presented': True, 'refreshed': True}
        cursor = c.execute('INSERT INTO messages(case_name,speaker,body,created) VALUES(?,?,?,?)',
                           (case, CONFIG['chat']['workbench_speaker'],
                            json.dumps(body, ensure_ascii=False), time.time()))
        c.execute('INSERT INTO presentations(case_name,source_message_id,presentation_message_id,created) VALUES(?,?,?,?)',
                  (case, source_message_id, cursor.lastrowid, time.time()))
        notify_feed_changed(case)
        return {'message_id': cursor.lastrowid, 'already_presented': False}


def _debug_turn_deletion_plan(c, case, turn_numbers):
    if (not isinstance(turn_numbers, list) or not turn_numbers or
            any(type(turn) is not int or turn < 1 for turn in turn_numbers)):
        raise ValueError('Choose one or more valid case-local turn numbers.')
    turn_numbers = sorted(set(turn_numbers))
    rows = c.execute('SELECT id,speaker,body FROM messages WHERE case_name=? ORDER BY id', (case,)).fetchall()
    visible = _history_with_connection(c, case)
    if any(turn > len(visible) for turn in turn_numbers):
        raise ValueError('A selected turn does not exist in this case.')
    original_turns = {row['id']: row['turn_number'] for row in visible}
    targets = {visible[turn - 1]['id'] for turn in turn_numbers}
    to_delete, reasons = set(targets), {target: 'selected turn' for target in targets}
    changed = True
    while changed:
        changed = False
        for row in rows:
            if row['id'] in to_delete:
                continue
            body = json.loads(row['body'])
            direct_parent = body.get('requested_by_message_id')
            presentation_parent = body.get('source_message_id') if body.get('kind') == 'sa-presentation' else None
            review_sources = body.get('source_turn_ids', []) if body.get('kind') == 'review-decision' else []
            reason = None
            if direct_parent in to_delete:
                reason = f"SA result requested by turn #{original_turns.get(direct_parent, '?')}"
            elif presentation_parent in to_delete:
                reason = f"readable view created from turn #{original_turns.get(presentation_parent, '?')}"
            elif any(mid in to_delete for mid in review_sources):
                cited = next(mid for mid in review_sources if mid in to_delete)
                reason = f"review decision citing turn #{original_turns.get(cited, '?')}"
            if reason:
                to_delete.add(row['id']); reasons[row['id']] = reason; changed = True
    review_rows = c.execute('SELECT id,source_message_id,source_turn_ids FROM review_queue WHERE case_name=?', (case,)).fetchall()
    review_ids = [row['id'] for row in review_rows if row['source_message_id'] in to_delete or
                  any(mid in to_delete for mid in json.loads(row['source_turn_ids']))]
    visible_by_id = {row['id']: row for row in visible}
    feed_turns = [{'turn_number': original_turns[mid], 'speaker': visible_by_id[mid]['speaker'],
                   'reason': reasons[mid]} for mid in to_delete if mid in visible_by_id]
    feed_turns.sort(key=lambda item: item['turn_number'])
    return {'target_message_ids': sorted(targets), 'message_ids': sorted(to_delete),
            'feed_turns': feed_turns,
            'review_items': [{'queue_id': item_id, 'reason': 'references a removed feed turn'} for item_id in review_ids]}


def preview_debug_turn_deletion(case, turn_numbers):
    if not debug_enabled():
        raise FileNotFoundError('Not found')
    with connect() as c:
        return _debug_turn_deletion_plan(c, case, turn_numbers)


def delete_debug_turn(case, turn_numbers):
    """Append a tombstone that hides one feed turn and its dependents. Debug mode only."""
    if not debug_enabled():
        raise FileNotFoundError('Not found')
    with connect() as c:
        c.execute('BEGIN IMMEDIATE')
        plan = _debug_turn_deletion_plan(c, case, turn_numbers)
        ids = plan['message_ids']
        review_ids = [item['queue_id'] for item in plan['review_items']]
        tombstone = {'kind':'feed-tombstone','message_ids':ids,
                     'requested_turn_numbers':sorted(set(turn_numbers))}
        c.execute('INSERT INTO messages(case_name,speaker,body,created) VALUES(?,?,?,?)',
                  (case,CONFIG['chat']['workbench_speaker'],json.dumps(tombstone),time.time()))
    notify_feed_changed(case)
    result = {'deleted_message_ids': ids,
              'deleted_turn_numbers': [item['turn_number'] for item in plan['feed_turns']],
              'deleted_review_items': review_ids}
    debug_trace(case, 'debug.turns.hidden', requested_turn_numbers=turn_numbers, **result)
    return result


def status(case, state=None, detail=''):
    with connect() as c:
        if state:
            c.execute('INSERT OR REPLACE INTO jobs VALUES(?,?,?)',(case,state,detail))
        r = c.execute('SELECT state,detail FROM jobs WHERE case_name=?',(case,)).fetchone()
    if state:
        notify_feed_changed(case,'job')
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
    with connect() as c:
        started = c.execute("SELECT 1 FROM messages WHERE case_name=? AND body LIKE '%\"kind\": \"challenge-start\"%' LIMIT 1", (case,)).fetchone()
    if not started:
        challenge = CONFIG['challenges']['first']
        append(case, CONFIG['chat']['system_speaker'],
               {'kind':'challenge-start','title':challenge['title'],'text':challenge['text']})


def clear_case_feed(case):
    """Remove TDW-owned state after SA has removed the case and its searches."""
    with connect() as c:
        for table in ('review_queue','presentations','living_turns','intake_questions', 'intake_documents', 'messages', 'jobs',
                      'case_onboarding', 'case_descriptions', 'upload_descriptions',
                      'search_reviews', 'prompt_history','case_registry'):
            c.execute(f'DELETE FROM {table} WHERE case_name=?', (case,))
    notify_feed_changed(case,'case-removed')


def upload_descriptions(case):
    with connect() as c:
        return {r['filename']: r['description'] for r in c.execute(
            'SELECT filename,description FROM upload_descriptions WHERE case_name=?', (case,))}


REVIEW_LABELS = {**CONFIG['reviews']['legacy_labels'], **CONFIG['reviews']['labels']}


def search_review_state(case, run_id):
    source_turn=next((m for m in reversed(history(case)) if m['speaker']==CONFIG['chat']['sa_speaker'] and m['body'].get('run_id')==run_id),None)
    if not source_turn: raise ValueError('Saved search source turn was not found in this case feed.')
    # Refresh is a read-only projection of surfaced feed data. Coverage not
    # included in the triggering SA result is available only through an
    # explicit Search Authority action, never by polling /api/chat.
    summary = source_turn['body']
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
    source_turn=next((m for m in reversed(history(case)) if m['speaker']==CONFIG['chat']['sa_speaker'] and m['body'].get('run_id')==run_id),None)
    if not source_turn: raise ValueError('Saved search source turn was not found in this case feed.')
    unit=source_turn['body'].get('search_unit')
    batch = sa_operation(case, {'action': 'search-batch', 'args': {'run_id': run_id,'search_unit':unit,'offset':seq-1,'limit':1}}, 'review-search-hit')
    if not batch['records'] or batch['records'][0]['seq']!=seq:
        raise ValueError('Search hit not found in this case.')
    hit = batch['records'][0]
    with connect() as c:
        earlier = c.execute('SELECT label FROM search_reviews WHERE case_name=? AND run_id=? AND seq=?',
                            (case,run_id,seq)).fetchone()
        c.execute('''INSERT INTO search_reviews(case_name,run_id,seq,label,updated) VALUES(?,?,?,?,?)
                     ON CONFLICT(case_name,run_id,seq) DO UPDATE SET label=excluded.label,updated=excluded.updated''',
                  (case,run_id,seq,label,time.time()))
    key=unit
    append(case, CONFIG['chat']['human_speaker'], {'kind':'search-review','run_id':run_id,'hit_id':hit['hit_id'],
                        key:hit[key],'citation':hit['citation'],'label':label,
                        'previous_label':earlier['label'] if earlier else None,
                        'text':f"Reviewed search hit #{seq} in {hit[unit]} {hit['citation']}: {REVIEW_LABELS[label]}."})
    return search_review_state(case,run_id)



def model_reply(case, allow_action=True):
    event = 'user.message' if allow_action else 'sa.result'
    debug_trace(case, 'orchestrator.member_handoff', event_type=event, allow_action=allow_action)
    dispatch_members(case, event, history, append, sa_reply)


def sa_reply(case,request,causation_id=None,requested_by_message_id=None):
    started = time.time()
    debug_trace(case, 'sa.request.received', request=request, causation_id=causation_id,
                requested_by_message_id=requested_by_message_id)
    try:
        result = sa_operation(case,request,'feed-request')
    except Exception as exc:
        result = {'version':CONFIG['sa']['protocol_version'],'status':'error',
                  'case':case,'action':request.get('action') if isinstance(request,dict) else None,
                  'request':request,'error':str(exc)}
    if causation_id: result['causation_id'] = causation_id
    if requested_by_message_id is not None:
        result['requested_by_message_id'] = requested_by_message_id
    debug_trace(case, 'sa.result.returned', request=request, result=result,
                elapsed_ms=round((time.time()-started)*1000, 3), causation_id=causation_id,
                requested_by_message_id=requested_by_message_id)
    append(case,CONFIG['chat']['sa_speaker'],result)
    return result


def _record_request_status(case, message_id, status):
    body = {'kind':'request-status-event','request_message_id':message_id,'request_status':status}
    with connect() as c:
        c.execute('INSERT INTO messages(case_name,speaker,body,created) VALUES(?,?,?,?)',
                  (case,CONFIG['chat']['workbench_speaker'],json.dumps(body,ensure_ascii=False),time.time()))
    notify_feed_changed(case)


def run_member_request(case, message_id):
    """Run one human-clicked, structured request created by an AI member."""
    if type(message_id) is not int or message_id < 1:
        raise ValueError('Choose a valid proposed SA request.')
    entry = next((item for item in history(case) if item['id']==message_id),None)
    if not entry:
        raise ValueError('The proposed SA request was not found in this case.')
    body = entry['body']
    if entry['speaker'] != CONFIG['chat']['human_speaker']:
        raise ValueError('The selected turn is not a user-visible SA request.')
    request = body.get('request')
    if (not body.get('member_id') or body.get('request_delivery') != 'one_click' or
        body.get('request_status') != 'pending_user' or not isinstance(request,dict) or
        request.get('action') not in public_actions() or not isinstance(request.get('args'),dict)):
        raise ValueError('This proposed SA request is no longer available.')
    _record_request_status(case,message_id,'running')
    result = sa_reply(case,request,body.get('causation_id'),message_id)
    _record_request_status(case,message_id,'executed' if result.get('status') == 'ok' else 'failed')
    if sa_contracts()[request['action']].get('notify_members'):
        model_reply(case,False)
    return result


def process(case):
    result = sa_operation(case, {'action': 'process-case', 'args': {}}, 'case-processing')
    failures = result.get('document_failures', [])
    warning_count = result.get('warning_count', 0)
    if failures or warning_count:
        details = []
        if failures:
            details.append(f'{len(failures)} document failure(s); affected documents were excluded from extracted text')
        if warning_count:
            details.append(f'{warning_count} processing warning(s)')
        text = (f'Processing completed with {" and ".join(details)}. '
                f'{result["searchable_documents"]} searchable documents were indexed. Open the processing log for file names, timestamps, and details.')
        kind = 'processing-incomplete'
    else:
        text = f'Processing finished. {result["searchable_documents"]} searchable documents.'
        kind = 'processing-complete'
    append(case, CONFIG['chat']['system_speaker'], {'text': text, 'kind': kind})


class Handler(BaseHTTPRequestHandler):
    def log_request(self, code='-', size='-'):
        try:
            successful = 200 <= int(code) < 300
        except (TypeError, ValueError):
            successful = False
        quiet_paths = CONFIG['server'].get('quiet_success_access_log_paths', [])
        if successful and urlparse(self.path).path in quiet_paths:
            return
        super().log_request(code, size)

    def send_json(self,data,code=200):
        payload=json.dumps(data,ensure_ascii=False).encode()
        self.send_response(code);self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(payload)));self.end_headers();self.wfile.write(payload)

    def stream_feed_changes(self, case):
        require_case(case)
        self.send_response(200)
        self.send_header('Content-Type','text/event-stream; charset=utf-8')
        self.send_header('Cache-Control','no-cache, no-transform')
        self.send_header('Connection','keep-alive')
        self.send_header('X-Accel-Buffering','no')
        self.end_headers()
        try:
            self.wfile.write(b': connected\n\n')
            self.wfile.flush()
            with FEED_CHANGES:
                turn_revision = FEED_REVISIONS.get(case, 0)
                job_revision = JOB_REVISIONS.get(case, 0)
                removal_revision = CASE_REMOVAL_REVISIONS.get(case, 0)
            last_event_id = ''
            request_headers = getattr(self, 'headers', {})
            if hasattr(request_headers, 'get'):
                last_event_id = request_headers.get('Last-Event-ID', '')
            try:
                last_event_id = int(last_event_id) if last_event_id else None
            except (TypeError, ValueError):
                last_event_id = None
            with connect() as c:
                row = c.execute('SELECT MAX(id) AS id FROM messages WHERE case_name=?',(case,)).fetchone()
                current_turn_id = row['id'] or 0
            delivered_turn_id = current_turn_id if last_event_id is None else last_event_id
            if last_event_id is not None and current_turn_id > last_event_id:
                self.wfile.write(f'id: {current_turn_id}\nevent: turn\ndata: {{}}\n\n'.encode())
                self.wfile.flush()
                delivered_turn_id = current_turn_id
            state = status(case)
            self.wfile.write(('event: job\ndata: '+json.dumps(state,ensure_ascii=False)+'\n\n').encode())
            self.wfile.flush()
            if not case_exists(case):
                self.wfile.write(b'event: case-removed\ndata: {}\n\n')
                self.wfile.flush()
                return
            while True:
                with FEED_CHANGES:
                    FEED_CHANGES.wait_for(lambda:
                        FEED_REVISIONS.get(case, 0) != turn_revision or
                        JOB_REVISIONS.get(case, 0) != job_revision or
                        CASE_REMOVAL_REVISIONS.get(case, 0) != removal_revision)
                    current_turn = FEED_REVISIONS.get(case, 0)
                    current_job = JOB_REVISIONS.get(case, 0)
                    current_removal = CASE_REMOVAL_REVISIONS.get(case, 0)
                if current_removal != removal_revision or not case_exists(case):
                    self.wfile.write(b'event: case-removed\ndata: {}\n\n')
                    self.wfile.flush()
                    return
                if current_job != job_revision:
                    job_revision = current_job
                    self.wfile.write(('event: job\ndata: '+json.dumps(status(case),ensure_ascii=False)+'\n\n').encode())
                    self.wfile.flush()
                if current_turn != turn_revision:
                    turn_revision = current_turn
                    with connect() as c:
                        row = c.execute('SELECT MAX(id) AS id FROM messages WHERE case_name=?',(case,)).fetchone()
                        current_turn_id = row['id'] or 0
                    if current_turn_id > delivered_turn_id:
                        delivered_turn_id = current_turn_id
                        self.wfile.write(f'id: {current_turn_id}\nevent: turn\ndata: {{}}\n\n'.encode())
                        self.wfile.flush()
                removal_revision = current_removal
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            return

    def do_GET(self):
        try:
            url = urlparse(self.path)
            if url.path=='/':
                payload=(ROOT/'web/index.html').read_bytes()
                self.send_response(200);self.send_header('Content-Type','text/html; charset=utf-8');self.end_headers();self.wfile.write(payload);return
            if url.path=='/api/cases':
                self.send_json({'cases':case_names(), 'members':[
                    {'id':m['id'],'display_name':m['display_name'],'model':m['model']} for m in MEMBERS.values()],
                    'actions':public_actions(), 'theme':CONFIG['theme'], 'dashboard':CONFIG['dashboard'],
                    'case_question':CASE_QUESTION,'document_question':DOCUMENT_QUESTION,
                    'review_labels':CONFIG['reviews']['labels'],
                    'document_description_limit':CONFIG['onboarding']['document_description_limit_chars'],
                    'message_limit':CONFIG['chat']['message_limit_chars'],
                    'speakers':{'human':CONFIG['chat']['human_speaker'],'sa':CONFIG['chat']['sa_speaker'],
                                'system':CONFIG['chat']['system_speaker'],'workbench':CONFIG['chat']['workbench_speaker']},
                    'upload_extensions':CONFIG['uploads']['extensions'],
                    **({'debug':{'delete_confirmation':CONFIG['debug']['delete_confirmation'],
                                 'remove_turn_confirmation':CONFIG['debug']['remove_turn_confirmation'],
                                 'remove_turn_final_question':CONFIG['debug']['remove_turn_final_question']}} if debug_enabled() else {})});return
            if url.path=='/health':
                self.send_json({'ok':True,'members':list(MEMBERS)});return
            if url.path.startswith('/cases/'):
                parts=url.path.strip('/').split('/')
                if len(parts)!=4 or parts[0]!='cases' or parts[2] not in {'documents','pages'}:
                    self.send_json({'error':'Not found'},404);return
                case_name,source_id=parts[1],parts[3]
                require_case(case_name)
                action='document-chunk' if parts[2]=='documents' else 'page-chunk'
                id_field='document_id' if parts[2]=='documents' else 'page_id'
                filename_field='filename' if parts[2]=='documents' else 'page'
                first=sa_operation(case_name, {'action':action,'args':{
                    id_field:source_id,'offset':0,
                    'length':CONFIG['server']['document_stream_chunk_bytes']}}, 'source-stream')
                filename=first[filename_field]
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
                    chunk=sa_operation(case_name, {'action':action,'args':{
                        id_field:source_id,'offset':chunk['next_offset'],
                        'length':CONFIG['server']['document_stream_chunk_bytes']}}, 'source-stream')
                return
            case=parse_qs(url.query).get('case',[''])[0]
            if url.path=='/api/events':
                self.stream_feed_changes(case);return
            if url.path=='/file':
                require_case(case)
                name=parse_qs(url.query).get('file',[''])[0]
                ref=sa_operation(case,{'action':'document-link','args':{'document':name}}, 'legacy-file-redirect')
                self.send_response(302);self.send_header('Location',ref['permalink'])
                self.send_header('Cache-Control','no-store');self.end_headers();return
            if url.path=='/api/chat':
                if case: require_case(case)
                events=history(case)
                latest_run=next((m['body'].get('run_id') for m in reversed(events)
                                 if m['speaker']==CONFIG['chat']['sa_speaker']
                                 and m['body'].get('run_id') and m['body'].get('status')=='ok'
                                 and 'search_unit' in m['body']),None)
                search=search_review_state(case,latest_run) if latest_run else None
                self.send_json({'messages':feed_view(events),'job':status(case),'onboarding':onboarding_stage(case),
                    'search':search,
                    'case_question':CASE_QUESTION,'case_description':case_description(case),
                    'document_question':DOCUMENT_QUESTION,'upload_descriptions':upload_descriptions(case),
                    'prompt_libraries':{kind:prompt_libraries(case,kind) for kind in ('message','action')}});return
            if url.path=='/api/log':
                require_case(case)
                result=sa_operation(case,{'action':'processing-log','args':{}}, 'api.processing-log')
                self.send_json({'log':result['log']});return
            self.send_json({'error':'Not found'},404)
        except Exception as exc:
            self.send_json({'error':str(exc)},400)

    def do_POST(self):
        try:
            url=urlparse(self.path)
            size=int(self.headers.get('Content-Length','0'))
            if url.path=='/api/upload/stage':
                query=parse_qs(url.query,keep_blank_values=True)
                case=query.get('case',[''])[0]
                require_case(case)
                if not 0<size<=CONFIG['server']['upload_limit_bytes']:
                    raise ValueError('Upload size is outside the allowed range.')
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
                except Exception:
                    temporary.unlink(missing_ok=True)
                    raise
                self.send_json({'transfer_id':transfer_id,'bytes':size});return
            if url.path=='/api/upload':
                query=parse_qs(url.query,keep_blank_values=True)
                case=query.get('case',[''])[0];name=query.get('name',[''])[0]
                description=query.get('description',[''])[0]
                require_case(case)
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
                                            'document':name,'kind':'document-description'})
                    # Prevent querying a stale index after new uploads.
                    status(case,'needs_processing','New documents uploaded. Process before searching.')
                finally:
                    temporary.unlink(missing_ok=True);lock.release()
                self.send_json({'ok':True});return
            if size>CONFIG['server']['request_limit_bytes']:raise ValueError('Request too large.')
            body=json.loads(self.rfile.read(size))
            case=body.get('case','')
            if url.path=='/api/upload-batch':
                require_case(case)
                documents=body.get('documents')
                if (not isinstance(documents,list) or
                    not 1<=len(documents)<=CONFIG['uploads']['batch_limit']):
                    raise ValueError(f'Choose 1 to {CONFIG["uploads"]["batch_limit"]} documents.')
                request_documents=[];descriptions=[];transfer_ids=[]
                for item in documents:
                    if not isinstance(item,dict) or set(item)!={'name','transfer_id','description'}:
                        raise ValueError('The upload batch is malformed.')
                    description=item['description']
                    if not isinstance(description,str) or len(description)>CONFIG['onboarding']['document_description_limit_chars']:
                        raise ValueError('Document description exceeds the configured limit.')
                    request_documents.append({'name':item['name'],'transfer_id':item['transfer_id']})
                    descriptions.append((item['name'],description.strip()))
                    transfer_ids.append(item['transfer_id'])
                lock=lock_for(case)
                if not lock.acquire(blocking=False):raise ValueError('Case is busy.')
                try:
                    result=sa_reply(case,{'action':'upload-documents','args':{'documents':request_documents}})
                    if result['status']!='ok':raise ValueError(result['error'])
                    described=[{'document':name,'description':description} for name,description in descriptions if description]
                    if described:
                        with connect() as c:
                            for item in described:
                                c.execute('INSERT INTO upload_descriptions(case_name,filename,description,updated) VALUES(?,?,?,?)',
                                          (case,item['document'],item['description'],time.time()))
                        append(case,CONFIG['chat']['human_speaker'],{
                            'kind':'document-description-batch','documents':described,
                            'text':'User-provided document descriptions (not source evidence):\n'+
                                   '\n'.join(f"{item['document']}: {item['description']}" for item in described)})
                    status(case,'needs_processing','New documents uploaded. Process before searching.')
                finally:
                    transfer_dir=Path(CONFIG['sa']['transfer_dir'])
                    for transfer_id in transfer_ids:
                        if isinstance(transfer_id,str) and re.fullmatch(r'[a-f0-9]{32}',transfer_id):
                            (transfer_dir/transfer_id).unlink(missing_ok=True)
                    lock.release()
                self.send_json({'ok':True,'result':result});return
            if url.path=='/api/feed/turn/delete-preview':
                if not debug_enabled(): self.send_json({'error':'Not found'},404);return
                require_case(case)
                self.send_json(preview_debug_turn_deletion(case,body.get('turn_numbers')));return
            if url.path=='/api/feed/turn/delete':
                if not debug_enabled(): self.send_json({'error':'Not found'},404);return
                require_case(case)
                if body.get('confirmation') != CONFIG['debug']['delete_confirmation']:
                    raise ValueError('Enter the configured debug deletion phrase.')
                lock=lock_for(case)
                if not lock.acquire(blocking=False): raise ValueError('This case is busy.')
                try: result=delete_debug_turn(case,body.get('turn_numbers'))
                finally: lock.release()
                self.send_json({'ok':True,**result});return
            if url.path=='/api/prompts/save':
                require_case(case)
                kind=body.get('kind');content=body.get('content');name=body.get('name','')
                if kind=='action':
                    try:request=json.loads(content)
                    except (ValueError,TypeError):raise ValueError('Save a valid SA action prompt.')
                    if not isinstance(request,dict) or request.get('action') not in public_actions() or not isinstance(request.get('args',{}),dict):
                        raise ValueError('Save a valid SA action prompt.')
                saved_id=save_prompt(kind,name,content)
                self.send_json({'ok':True,'id':saved_id});return
            if url.path=='/api/cases':
                if case_exists(case): raise ValueError('Case already exists.')
                sa_operation(case,{'action':'create-case','args':{}}, 'api.case.create')
                try:
                    register_case(case)
                    set_onboarding_stage(case, 'foundation')
                    append(case,CONFIG['chat']['system_speaker'],{'text':CASE_QUESTION,'kind':'case-question'})
                except Exception:
                    try: sa_operation(case,{'action':'delete-case','args':{}},'api.case.create.rollback')
                    finally: clear_case_feed(case)
                    raise
                self.send_json({'ok':True},202);return
            require_case(case)
            if url.path=='/api/present':
                result=present_sa_message(case,body.get('message_id'))
                self.send_json({'ok':True,**result});return
            if url.path=='/api/cases/delete':
                if body.get('confirm_name') != case:
                    raise ValueError('Type the exact case name to confirm deletion.')
                lock=lock_for(case)
                if not lock.acquire(blocking=False):
                    raise ValueError('This case is busy. Wait for the current operation.')
                try:
                    result=sa_operation(case,{'action':'delete-case','args':{}}, 'api.case.delete')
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
                    if sa_contracts()[request['action']].get('notify_members'):
                        model_reply(case,False)
                background(case,action)
            self.send_json({'ok':True},202)
        except Exception as exc:
            self.send_json({'error':str(exc)},400)


if __name__=='__main__':
    config_path('cases').mkdir(parents=True,exist_ok=True)
    ThreadingHTTPServer((CONFIG['server']['host'],CONFIG['server']['port']),Handler).serve_forever()
