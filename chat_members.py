"""TDW event dispatch for configurable AI chat members."""
import json
from urllib.request import Request, urlopen

from ai_staff import MEMBERS
from sa.dispatcher import public_actions, contracts
from tdw_config import CONFIG

RESPONSE_SCHEMA = {'type': 'object', 'properties': {'text': {'type': 'string'},
                   'action': {'type': 'string'}, 'args': {'type': 'object'}},
                   'required': ['text', 'action', 'args']}


def context(member, case, history):
    instructions = member['prompt']
    allowed = set(member['permitted_requests'])
    available = {name: {'description': spec['description'], 'args': spec['args']}
                 for name, spec in public_actions().items() if name in allowed}
    messages = [{'role': 'system', 'content': instructions +
                 (member['contracts_intro'] + json.dumps(available) if member['context_policy']['include_sa_contracts'] else '')}]
    remaining = member['context_chars']
    selected = []
    events = [event for event in history(case)
              if event['speaker'] not in CONFIG['chat']['excluded_legacy_speakers']]
    for event in reversed(events):
        body = event['body']
        if event['speaker'] == CONFIG['chat']['sa_speaker'] and body.get('action') in CONFIG['chat']['hidden_legacy_actions']:
            body = {'notice': CONFIG['chat']['hidden_legacy_notice']}
        content = {'speaker': event['speaker'], 'message_id': event['id'], 'body': body}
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
    return messages


def invoke(member, messages, structured):
    payload = {'model': member['model'], 'messages': messages, 'stream': False,
               'options': {'temperature': member['temperature']}}
    if structured: payload['format'] = RESPONSE_SCHEMA
    attempts = CONFIG['models']['format_retries'] if structured else 1
    for _ in range(attempts):
        request = Request(CONFIG['models']['ollama_url'], data=json.dumps(payload).encode(),
                          headers={'Content-Type': 'application/json'})
        with urlopen(request, timeout=CONFIG['models']['request_timeout_seconds']) as response:
            raw = json.load(response).get('message', {}).get('content', '')
        if not structured:
            if isinstance(raw, str) and raw.strip(): return {'text': raw, 'action': '', 'args': {}}
            raise ValueError(f'{member["display_name"]} returned an empty discussion.')
        try: answer = json.loads(raw)
        except (ValueError, TypeError): answer = None
        if (isinstance(answer, dict) and isinstance(answer.get('text'), str) and
            isinstance(answer.get('action'), str) and isinstance(answer.get('args'), dict)):
            return answer
        messages.append({'role': 'user', 'content': member['format_repair_prompt']})
    raise ValueError(f'{member["display_name"]} returned an invalid response.')


def dispatch(case, event_type, history, append, sa_reply, causation_id=None, depth=0):
    if depth >= CONFIG['chat']['max_event_hops']: return
    causation_id = causation_id or __import__('uuid').uuid4().hex
    for member in MEMBERS.values():
        if event_type not in member['events']: continue
        allow_action = event_type in member['request_events'] and member['can_request_actions'] and member['max_sa_actions_per_turn'] > 0
        messages = context(member, case, history)
        messages[0]['content'] += '\n' + (member['request_prompt'] if allow_action else member['discussion_prompt'])
        answer = invoke(member, messages, allow_action)
        action = answer['action'] if allow_action else ''
        request = {'action': action, 'args': answer['args']} if action else None
        body = {'text': answer['text'], 'member_id': member['id'], 'causation_id': causation_id}
        delivery = member['action_delivery'][event_type] if request else None
        if request:
            body['request'] = request
            body['request_delivery'] = delivery
            body['request_status'] = 'pending_user' if delivery == 'one_click' else 'dispatched'
        message_id = append(case, member['display_name'], body)
        if request:
            if action not in member['permitted_requests'] or action not in public_actions():
                append(case, CONFIG['chat']['system_speaker'], {'text': f'{member["display_name"]} requested an unavailable SA action.'})
                continue
            if delivery != 'automatic':
                continue
            result = sa_reply(case, request, causation_id, message_id)
            if result.get('status') == 'ok' and contracts()[action].get('notify_members'):
                dispatch(case, 'sa.result', history, append, sa_reply, causation_id, depth+1)
