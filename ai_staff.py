"""Declarative AI chat-member registry; no member names or prompts in TDW code."""
import json
from pathlib import Path
from tdw_config import CONFIG, ROOT
from sa.dispatcher import public_actions

DIRECTORY = ROOT / 'ai-staff'


def embedded_prompt(name):
    location = CONFIG['prompts']['embeddable'].get(name)
    if location is None:
        raise RuntimeError(f'Unknown embeddable prompt: {name}')
    prompt_path = Path(location)
    prompt_path = prompt_path if prompt_path.is_absolute() else ROOT / prompt_path
    try:
        prompt_path.resolve().relative_to(ROOT.resolve())
    except ValueError as exc:
        raise RuntimeError(f'Embeddable prompt escapes TDW root: {name}') from exc
    if not prompt_path.is_file():
        raise RuntimeError(f'Missing embeddable prompt {name}: {prompt_path}')
    content = prompt_path.read_text(encoding='utf-8').strip()
    if not content:
        raise RuntimeError(f'Empty embeddable prompt: {name}')
    return content


def load_members():
    if not DIRECTORY.is_dir(): raise RuntimeError(f'Missing AI staff directory: {DIRECTORY}')
    members = {}
    for item in sorted(DIRECTORY.glob('*.json')):
        try: member = json.loads(item.read_text(encoding='utf-8'))
        except (OSError, ValueError) as exc: raise RuntimeError(f'Invalid chat member {item}: {exc}') from exc
        required = {'id', 'display_name', 'enabled', 'runtime', 'model', 'model_options',
                    'context_chars', 'events', 'max_sa_actions_per_turn', 'can_request_actions', 'prompt',
                    'request_prompt', 'discussion_prompt', 'format_repair_prompt',
                    'permitted_requests', 'context_policy', 'contracts_intro', 'request_events', 'action_delivery',
                    'activation', 'can_submit_review_items','response_schema', 'event_sources', 'prompt_refs'}
        if not isinstance(member, dict) or required - member.keys():
            raise RuntimeError(f'Incomplete chat member definition: {item}')
        member.setdefault('feed_turn_mode', 'append')
        member.setdefault('living_key', member.get('id'))
        if member['id'] != item.stem or not isinstance(member['display_name'], str) or not member['display_name']:
            raise RuntimeError(f'Chat member ID or display name is invalid: {item}')
        if member['id'] in members: raise RuntimeError(f'Duplicate chat member ID: {member["id"]}')
        if (not isinstance(member['prompt_refs'], list) or
            not all(isinstance(name, str) and name for name in member['prompt_refs']) or
            len(member['prompt_refs']) != len(set(member['prompt_refs']))):
            raise RuntimeError(f'Invalid chat member prompt references: {item}')
        if member['runtime'] != 'ollama': raise RuntimeError(f'Unsupported chat member runtime: {item}')
        if not isinstance(member['model'], str) or not member['model'] or not isinstance(member['prompt'], str) or not member['prompt']:
            raise RuntimeError(f'Chat member needs model and prompt: {item}')
        if (type(member['enabled']) is not bool or type(member['can_request_actions']) is not bool or
            type(member['can_submit_review_items']) is not bool or
            type(member['context_chars']) is not int or member['context_chars'] < 1 or
            type(member['max_sa_actions_per_turn']) is not int or member['max_sa_actions_per_turn'] < 0 or
            not isinstance(member['model_options'], dict) or not member['model_options'] or
            any(not isinstance(name, str) or not name or type(value) not in (str, int, float, bool)
                for name, value in member['model_options'].items()) or
            not isinstance(member['events'], list) or not all(isinstance(event, str) for event in member['events'])):
            raise RuntimeError(f'Invalid chat member settings: {item}')
        if (not isinstance(member['event_sources'], dict) or
            any(event not in member['events'] for event in member['event_sources']) or
            any(not isinstance(sources, list) or
                not all(isinstance(source, str) and source for source in sources)
                for sources in member['event_sources'].values())):
            raise RuntimeError(f'Invalid chat member event sources: {item}')
        if (not isinstance(member['request_events'], list) or
            any(event not in member['events'] for event in member['request_events']) or
            member['max_sa_actions_per_turn'] > 1 or
            not isinstance(member['action_delivery'], dict) or
            set(member['action_delivery']) != set(member['request_events']) or
            any(mode not in {'automatic', 'one_click'} for mode in member['action_delivery'].values())):
            raise RuntimeError(f'Invalid chat member request events or action limit: {item}')
        if ((member['can_request_actions'] or member['can_submit_review_items']) !=
            isinstance(member['response_schema'],dict)):
            raise RuntimeError(f'Chat member response schema must match its structured capabilities: {item}')
        if (not isinstance(member['permitted_requests'], list) or
            not all(isinstance(name, str) and name for name in member['permitted_requests']) or
            not isinstance(member['context_policy'], dict) or member['context_policy'].get('source') != 'thread' or
            type(member['context_policy'].get('include_sa_contracts')) is not bool or
            not isinstance(member['contracts_intro'], str) or
            not isinstance(member['context_policy'].get('include_speakers'), list) or
            not all(isinstance(name, str) and name for name in member['context_policy']['include_speakers']) or
            type(member['context_policy'].get('include_triggering_user')) is not bool or
            not isinstance(member['context_policy'].get('exclude_kinds'), list) or
            not all(isinstance(name, str) and name for name in member['context_policy']['exclude_kinds']) or
            not isinstance(member['activation'], dict) or
            member['activation'].get('mode') not in {'always', 'mention'} or
            (member['activation'].get('mode') == 'mention' and
             (not isinstance(member['activation'].get('token'), str) or not member['activation']['token'].startswith('@'))) or
            any(not isinstance(member[key], str) or not member[key] for key in
                ('request_prompt', 'discussion_prompt', 'format_repair_prompt'))):
            raise RuntimeError(f'Invalid chat member policy or prompts: {item}')
        if any(name not in public_actions() for name in member['permitted_requests']):
            raise RuntimeError(f'Chat member requests unavailable or private SA actions: {item}')
        if (member['feed_turn_mode'] not in {'append', 'living'} or
            not isinstance(member['living_key'], str) or not member['living_key'].strip() or
            (member['feed_turn_mode'] == 'living' and
             (member['can_request_actions'] or member['can_submit_review_items']))):
            raise RuntimeError(f'Invalid chat member feed-turn policy: {item}')
        member['prompt'] = '\n\n'.join([*(embedded_prompt(name) for name in member['prompt_refs']),
                                        member['prompt'].strip()])
        if member['enabled']: members[member['id']] = member
    return members


MEMBERS = load_members()
