"""Declarative AI chat-member registry; no member names or prompts in TDW code."""
import json
from pathlib import Path
from tdw_config import ROOT
from sa.dispatcher import public_actions

DIRECTORY = ROOT / 'ai-staff'


def load_members():
    if not DIRECTORY.is_dir(): raise RuntimeError(f'Missing AI staff directory: {DIRECTORY}')
    members = {}
    for item in sorted(DIRECTORY.glob('*.json')):
        try: member = json.loads(item.read_text(encoding='utf-8'))
        except (OSError, ValueError) as exc: raise RuntimeError(f'Invalid chat member {item}: {exc}') from exc
        required = {'id', 'display_name', 'enabled', 'runtime', 'model', 'temperature',
                    'context_chars', 'events', 'max_sa_actions_per_turn', 'can_request_actions', 'prompt',
                    'request_prompt', 'discussion_prompt', 'format_repair_prompt',
                    'permitted_requests', 'context_policy', 'contracts_intro', 'request_events', 'action_delivery'}
        if not isinstance(member, dict) or required - member.keys():
            raise RuntimeError(f'Incomplete chat member definition: {item}')
        if member['id'] != item.stem or not isinstance(member['display_name'], str) or not member['display_name']:
            raise RuntimeError(f'Chat member ID or display name is invalid: {item}')
        if member['id'] in members: raise RuntimeError(f'Duplicate chat member ID: {member["id"]}')
        if member['runtime'] != 'ollama': raise RuntimeError(f'Unsupported chat member runtime: {item}')
        if not isinstance(member['model'], str) or not member['model'] or not isinstance(member['prompt'], str) or not member['prompt']:
            raise RuntimeError(f'Chat member needs model and prompt: {item}')
        if (type(member['enabled']) is not bool or type(member['can_request_actions']) is not bool or
            type(member['context_chars']) is not int or member['context_chars'] < 1 or
            type(member['max_sa_actions_per_turn']) is not int or member['max_sa_actions_per_turn'] < 0 or
            type(member['temperature']) not in (int, float) or not 0 <= member['temperature'] <= 2 or
            not isinstance(member['events'], list) or not all(isinstance(event, str) for event in member['events'])):
            raise RuntimeError(f'Invalid chat member settings: {item}')
        if (not isinstance(member['request_events'], list) or
            any(event not in member['events'] for event in member['request_events']) or
            member['max_sa_actions_per_turn'] > 1 or
            not isinstance(member['action_delivery'], dict) or
            set(member['action_delivery']) != set(member['request_events']) or
            any(mode not in {'automatic', 'one_click'} for mode in member['action_delivery'].values())):
            raise RuntimeError(f'Invalid chat member request events or action limit: {item}')
        if (not isinstance(member['permitted_requests'], list) or
            not all(isinstance(name, str) and name for name in member['permitted_requests']) or
            not isinstance(member['context_policy'], dict) or member['context_policy'].get('source') != 'thread' or
            type(member['context_policy'].get('include_sa_contracts')) is not bool or
            not isinstance(member['contracts_intro'], str) or
            any(not isinstance(member[key], str) or not member[key] for key in
                ('request_prompt', 'discussion_prompt', 'format_repair_prompt'))):
            raise RuntimeError(f'Invalid chat member policy or prompts: {item}')
        if any(name not in public_actions() for name in member['permitted_requests']):
            raise RuntimeError(f'Chat member requests unavailable or private SA actions: {item}')
        if member['enabled']: members[member['id']] = member
    return members


MEMBERS = load_members()
