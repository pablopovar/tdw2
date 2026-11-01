"""TDW event dispatch for configurable AI chat members."""
import hashlib
import json
import re
import sys
import time
from urllib.request import Request, urlopen

from ai_staff import MEMBERS
from sa.dispatcher import public_actions, contracts
from sa.common import validate_action_args
from tdw_config import CONFIG, path as config_path
from tdw_debug import trace as debug_trace

def model_action_contract(spec):
    """Render contract metadata without making its sections look like runtime args."""
    args = spec['args']
    fields = {**args.get('optional', {}), **args.get('fields', {})}
    return {
        'description': spec['description'],
        'argument_schema': fields,
        'bounds': args.get('bounds', {}),
        'example_request': {'action': spec['name'], 'args': args.get('example', {})},
    }

def surfaced_source_selectors(events):
    """Return only selectors visibly published by successful SA feed turns."""
    documents, pages = set(), set()
    def visit(value):
        if isinstance(value, dict):
            if isinstance(value.get('document'), str): documents.add(value['document'])
            if isinstance(value.get('page_id'), str): pages.add(value['page_id'])
            for child in value.values(): visit(child)
        elif isinstance(value, list):
            for child in value: visit(child)
    for event in events:
        if (event['speaker'] == CONFIG['chat']['sa_speaker'] and
                event['body'].get('status') == 'ok'):
            visit(event['body'])
    return {'documents': sorted(documents), 'pages': sorted(pages)}

def context(member, case, history, event_type):
    instructions = member['prompt']
    allowed = set(member['permitted_requests'])
    available = {name: model_action_contract(spec)
                 for name, spec in public_actions().items() if name in allowed}
    messages = [{'role': 'system', 'content': instructions +
                 (member['contracts_intro'] + json.dumps(available) if member['context_policy']['include_sa_contracts'] else '')}]
    remaining = member['context_chars']
    selected = []
    policy = member['context_policy']
    excluded_kinds = set(policy['exclude_kinds'])
    events = [event for event in history(case)
              if event['speaker'] not in CONFIG['chat']['excluded_legacy_speakers']
              and event['body'].get('kind') not in CONFIG['chat']['excluded_context_kinds']
              and event['body'].get('kind') not in excluded_kinds]
    allowed_speakers = set(policy['include_speakers'])
    trigger_id = next((event['id'] for event in reversed(events)
                       if event_type == 'user.message' and
                       event['speaker'] == CONFIG['chat']['human_speaker']), None)
    events = [event for event in events if
              (not allowed_speakers or event['speaker'] in allowed_speakers) or
              (policy['include_triggering_user'] and event['id'] == trigger_id)]
    if member['context_policy']['include_sa_contracts']:
        selectors = surfaced_source_selectors(events)
        messages[0]['content'] += ('\n\nCURRENT SOURCE SELECTORS SURFACED BY SUCCESSFUL SA TURNS: ' +
                                  json.dumps(selectors, ensure_ascii=False) +
                                  '\nA document or page selector in a request must be copied exactly from this inventory. '
                                  'An uploaded filename, description, guessed name, or path is not a processed source selector. '
                                  'If the required selector is absent, request list-documents or list-pages first.')
    local_turns = {event['id']: index for index, event in enumerate(events, 1)}
    for event in reversed(events):
        body = event['body']
        if event['speaker'] == CONFIG['chat']['sa_speaker'] and body.get('action') in CONFIG['chat']['hidden_legacy_actions']:
            body = {'notice': CONFIG['chat']['hidden_legacy_notice']}
        if isinstance(body, dict):
            body = dict(body)
            for internal_key in ('request', 'request_delivery', 'request_status', 'causation_id',
                                 'requested_by_message_id', 'requested_by_turn_number', 'member_id'):
                body.pop(internal_key, None)
            if body.get('kind') == 'sa-presentation' and body.get('source_message_id') is not None:
                source_id = body.pop('source_message_id', None)
                body['source_turn_number'] = body.pop('source_turn_number', local_turns.get(source_id))
        content = {'speaker': event['speaker'], 'turn_number': event.get('turn_number', local_turns[event['id']]), 'body': body}
        rendered = json.dumps(content, ensure_ascii=False)
        max_event = CONFIG['chat']['member_event_limit_chars']
        if len(rendered) > max_event and isinstance(body, dict) and isinstance(body.get('records'), list):
            reduced = {key: value for key, value in body.items() if key != 'records'}
            reduced['records'] = []
            reduced['model_context_truncated'] = True
            reduced['records_available_in_feed'] = len(body['records'])
            for row in body['records']:
                candidate = dict(reduced, records=[*reduced['records'], row])
                trial = json.dumps({**content, 'body': candidate}, ensure_ascii=False)
                if len(trial) > max_event: break
                reduced['records'].append(row)
            content['body'] = reduced
            rendered = json.dumps(content, ensure_ascii=False)
        if len(rendered) > max_event:
            rendered = rendered[:max_event] + '\n' + CONFIG['chat']['context_truncated_notice']
        if len(rendered) > remaining: break
        selected.append({'role': 'assistant' if event['speaker'] in {m['display_name'] for m in MEMBERS.values()} else 'user',
                         'content': rendered})
        remaining -= len(rendered)
    messages.extend(reversed(selected))
    if event_type == 'sa.result':
        messages.append({'role':'user','content':
                         'The final SA feed event above triggered this turn. Address that newest result first. '
                         'State what it newly establishes, changes, contradicts, or leaves unresolved before relying on older material.'})
    return messages


def structured_answer(member, raw):
    """Normalize a recoverable model envelope, then enforce the member and SA contracts."""
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError('empty response')
    text = raw.strip()
    if text.startswith('```') and text.endswith('```'):
        lines = text.splitlines()
        if len(lines) >= 3:
            text = '\n'.join(lines[1:-1]).strip()
    try:
        answer = json.loads(text)
    except ValueError as exc:
        raise ValueError('response is not one JSON object') from exc
    if (isinstance(answer, dict) and isinstance(answer.get('body'), dict) and
            ('speaker' in answer or 'turn_number' in answer)):
        answer = answer['body']
    if isinstance(answer, dict) and len(answer) == 1:
        wrapped = next(iter(answer.values()))
        if isinstance(wrapped, dict):
            answer = wrapped
    if not isinstance(answer, dict):
        raise ValueError('response is not an object')
    if isinstance(answer.get('request'), dict):
        request = answer['request']
        answer = {**answer, 'action': answer.get('action', request.get('action')),
                  'args': answer.get('args', request.get('args'))}
    schema = member['response_schema']
    required = set(schema.get('required', []))
    properties = set(schema.get('properties', {}))
    missing = required - set(answer)
    if missing:
        raise ValueError(f'missing field {sorted(missing)[0]}')
    normalized = {key: answer[key] for key in properties if key in answer}
    if not isinstance(normalized.get('text'), str):
        raise ValueError('text is not a string')
    if 'contains_claims' in normalized and type(normalized['contains_claims']) is not bool:
        raise ValueError('contains_claims is not a boolean')
    if any(token in normalized['text'] for token in ('<|start|>', '<|channel|>', '<|message|>', '<|end|>')):
        raise ValueError('text contains model-control markup')
    if member['can_request_actions']:
        action, args = normalized.get('action'), normalized.get('args')
        if not isinstance(action, str):
            raise ValueError('action is not a string')
        if not isinstance(args, dict):
            raise ValueError('args is not an object')
        if action:
            available = public_actions()
            if action not in member['permitted_requests'] or action not in available:
                raise ValueError('action is unavailable to this member')
            try:
                validate_action_args(available[action], args)
            except ValueError as exc:
                raise ValueError(f'invalid {action} request: {exc}') from exc
        elif args:
            raise ValueError('args must be empty when no action is requested')
    if member['can_submit_review_items']:
        if not isinstance(normalized.get('review_items'), list):
            raise ValueError('review_items is not an array')
        if not isinstance(normalized.get('review_updates'), list):
            raise ValueError('review_updates is not an array')
    return normalized


def record_failure(case, member, attempt, raw, reason):
    """Keep rejected model output in the case debug area, outside the shared feed."""
    debug = config_path('cases') / case / CONFIG['paths']['case_debug']
    debug.mkdir(parents=True, exist_ok=True)
    raw_text = raw if isinstance(raw, str) else repr(raw)
    entry = {'created': time.time(), 'member_id': member['id'], 'attempt': attempt,
             'reason': reason, 'raw_chars': len(raw_text),
             'raw_sha256': hashlib.sha256(raw_text.encode()).hexdigest(),
             'raw_response': raw_text}
    with (debug / CONFIG['models']['member_diagnostic_log_name']).open('a', encoding='utf-8') as stream:
        stream.write(json.dumps(entry, ensure_ascii=False) + '\n')


def invoke(case, member, messages, structured):
    payload = {'model': member['model'], 'messages': messages, 'stream': False,
               'options': dict(member['model_options'])}
    if structured: payload['format'] = member['response_schema']
    attempts = CONFIG['models']['format_retries']
    last_reason = 'unknown structured-response failure'
    for attempt in range(1, attempts + 1):
        started = time.time()
        debug_trace(case, 'model.invoke.started', member_id=member['id'], attempt=attempt,
                    structured=structured, model=member['model'], model_options=payload['options'],
                    messages=messages)
        request = Request(CONFIG['models']['ollama_url'], data=json.dumps(payload).encode(),
                          headers={'Content-Type': 'application/json'})
        with urlopen(request, timeout=CONFIG['models']['request_timeout_seconds']) as response:
            raw = json.load(response).get('message', {}).get('content', '')
        debug_trace(case, 'model.invoke.returned', member_id=member['id'], attempt=attempt,
                    elapsed_ms=round((time.time()-started)*1000, 3), raw_response=raw)
        if not structured:
            forbidden = ('<|start|>', '<|channel|>', '<|message|>', '<|end|>')
            # A model may echo a feed event. Only its text belongs in the feed.
            try:
                envelope = json.loads(raw)
            except (ValueError, TypeError):
                envelope = None
            if isinstance(envelope, dict) and isinstance(envelope.get('body'), dict) and isinstance(envelope['body'].get('text'), str):
                raw = envelope['body']['text']
            if isinstance(raw, str) and raw.strip() and not any(token in raw for token in forbidden):
                return {'text': raw, 'action': '', 'args': {}, 'review_items': [], 'review_updates': []}
            last_reason = (f'{member["display_name"]} exposed model-control markup.'
                           if isinstance(raw, str) and any(token in raw for token in forbidden)
                           else f'{member["display_name"]} returned an empty discussion.')
            record_failure(case, member, attempt, raw, last_reason)
            debug_trace(case, 'model.response.invalid', member_id=member['id'], attempt=attempt,
                        reason=last_reason, raw_response=raw)
            print(f'Member response rejected: member={member["id"]} attempt={attempt} reason={last_reason}',
                  file=sys.stderr, flush=True)
            messages.append({'role': 'user', 'content':
                             f'{member["format_repair_prompt"]} Previous response failed because: {last_reason}.'})
            continue
        try:
            return structured_answer(member, raw)
        except ValueError as exc:
            last_reason = str(exc)
            record_failure(case, member, attempt, raw, last_reason)
            debug_trace(case, 'model.response.invalid', member_id=member['id'], attempt=attempt,
                        reason=last_reason, raw_response=raw)
            print(f'Member response rejected: member={member["id"]} attempt={attempt} reason={last_reason}',
                  file=sys.stderr, flush=True)
            messages.append({'role': 'user', 'content':
                             f'{member["format_repair_prompt"]} Previous response failed because: {last_reason}.'})
    if structured:
        raise ValueError(f'{member["display_name"]} could not produce a valid structured response. '
                         f'Diagnostic: {last_reason}.')
    raise ValueError(last_reason)


def dispatch(case, event_type, history, append, sa_reply, causation_id=None, depth=0,
             source_member_id=None):
    if depth >= CONFIG['chat']['max_event_hops']: return
    causation_id = causation_id or __import__('uuid').uuid4().hex
    debug_trace(case, 'member.dispatch.started', event_type=event_type,
                causation_id=causation_id, depth=depth, source_member_id=source_member_id)
    events = history(case)
    latest_human = next((event for event in reversed(events)
                         if event['speaker'] == CONFIG['chat']['human_speaker']), None)
    trigger_text = latest_human['body'].get('text', '') if latest_human else ''
    handles = set(re.findall(r'(?<![\w@])@([\w-]+)\b', trigger_text.casefold())) if event_type == 'user.message' else set()
    aliases = {member['id']: {member['id'].casefold(), member['activation'].get('token', '').lstrip('@').casefold()} for member in MEMBERS.values()}
    unknown = handles - set().union(*aliases.values()) if aliases else handles
    if unknown:
        append(case, CONFIG['chat']['system_speaker'], {'text': 'Unknown or disabled member: ' + ', '.join('@' + name for name in sorted(unknown))})
        return
    mentioned = [member for member in MEMBERS.values() if handles & aliases[member['id']]]
    casebook_review = bool(event_type == 'user.message' and handles == {'casebook'} and
                           re.search(r'(?<!\w)@casebook\s+review\b', trigger_text, re.IGNORECASE))
    if casebook_review:
        mentioned = [MEMBERS['auditor']] if 'auditor' in MEMBERS else []
    for member in MEMBERS.values():
        if mentioned:
            if member not in mentioned: continue
        else:
            if event_type not in member['events']: continue
            accepted_sources = member['event_sources'].get(event_type, [])
            if accepted_sources and source_member_id not in accepted_sources: continue
            if member['activation']['mode'] != 'always': continue
        allow_action = event_type in member['request_events'] and member['can_request_actions'] and member['max_sa_actions_per_turn'] > 0
        messages = context(member, case, history, event_type)
        messages[0]['content'] += '\n' + (member['request_prompt'] if allow_action else member['discussion_prompt'])
        structured = allow_action or member['can_submit_review_items']
        try:
            answer = invoke(case, member, messages, structured)
        except Exception as exc:
            debug_trace(case, 'member.dispatch.failed', member_id=member['id'], event_type=event_type,
                        causation_id=causation_id, error=str(exc))
            append(case, CONFIG['chat']['system_speaker'], {'text': str(exc)})
            continue
        debug_trace(case, 'member.response.accepted', member_id=member['id'], event_type=event_type,
                    causation_id=causation_id, response=answer)
        action = answer['action'] if allow_action else ''
        request = {'action': action, 'args': answer['args']} if action else None
        body = {'text': answer['text'], 'member_id': member['id'], 'causation_id': causation_id}
        if member['can_submit_review_items']:
            body['review_items'] = answer['review_items']
            body['review_updates'] = answer['review_updates']
            if answer['review_items'] or answer['review_updates']:
                body['kind'] = 'review-queue-update'
                body['text'] = CONFIG['review_queue']['feed_notice']
        delivery = member['action_delivery'][event_type] if request else None
        if request:
            body['request'] = request
            body['request_delivery'] = delivery
            body['request_status'] = 'pending_user' if delivery == 'one_click' else 'dispatched'
        message_id = append(case, member['display_name'], body)
        downstream_event = ('member.claim' if answer.get('contains_claims', not bool(request))
                            else 'member.request' if request else 'member.notice')
        dispatch(case, downstream_event, history, append, sa_reply, causation_id,
                 depth+1, source_member_id=member['id'])
        if request:
            if action not in member['permitted_requests'] or action not in public_actions():
                append(case, CONFIG['chat']['system_speaker'], {'text': f'{member["display_name"]} requested an unavailable SA action.'})
                continue
            if delivery != 'automatic':
                continue
            result = sa_reply(case, request, causation_id, message_id)
            if contracts()[action].get('notify_members'):
                dispatch(case, 'sa.result', history, append, sa_reply, causation_id, depth+1)
