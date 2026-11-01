"""Generic SA action discovery and invocation; no action behavior lives here."""
import json
from pathlib import Path
import subprocess

from tdw_config import CONFIG, ROOT
from sa.common import validate_action_args

ACTIONS_DIR = ROOT / 'sa/actions'


def contracts():
    found = {}
    for path in sorted(ACTIONS_DIR.glob('*.json')):
        contract = json.loads(path.read_text(encoding='utf-8'))
        name = path.stem
        executable = ACTIONS_DIR / name
        if contract.get('version') != CONFIG['sa']['protocol_version'] or contract.get('name') != name:
            raise RuntimeError(f'Invalid SA action contract: {path}')
        if not executable.is_file() or not executable.stat().st_mode & 0o111:
            raise RuntimeError(f'SA action is not executable: {executable}')
        if not isinstance(contract.get('args'), dict) or not isinstance(contract.get('result'), dict):
            raise RuntimeError(f'Incomplete SA action contract: {path}')
        found[name] = contract
    if not found: raise RuntimeError('No SA action contracts found.')
    return found


def public_actions():
    return {name: contract for name, contract in contracts().items()
            if contract.get('visibility') == 'chat'}


def execute(case, request):
    if not isinstance(request, dict) or not isinstance(request.get('args', {}), dict):
        raise ValueError('SA request must contain an action and object arguments.')
    action = request.get('action')
    specs = contracts()
    if action not in specs: raise ValueError('Unknown SA action.')
    args = request.get('args', {})
    for _ in range(CONFIG['chat']['max_event_hops']):
        if not isinstance(args.get('args'), dict): break
        if args.get('action') != action: raise ValueError('Nested SA action does not match the outer action.')
        args = args['args']
    contract = specs[action]
    validate_action_args(contract, args)
    canonical = {'version': CONFIG['sa']['protocol_version'], 'case': case, 'args': args}
    timeout = CONFIG['sa']['action_timeout_seconds_by_action'].get(
        action, CONFIG['sa']['action_timeout_seconds'])
    try:
        proc = subprocess.run([str(ACTIONS_DIR/action)], input=json.dumps(canonical), text=True,
                              capture_output=True, timeout=timeout, cwd=ROOT)
    except subprocess.TimeoutExpired as exc:
        raise ValueError(f'SA action {action} timed out.') from exc
    if len(proc.stdout.encode()) > CONFIG['sa']['max_result_bytes']:
        raise ValueError(f'SA action {action} returned too much data; request a smaller batch.')
    try: result = json.loads(proc.stdout)
    except ValueError as exc: raise ValueError(f'SA action {action} did not return JSON.') from exc
    if not isinstance(result, dict) or result.get('version') != canonical['version'] or result.get('action') != action:
        raise ValueError(f'SA action {action} returned an invalid envelope.')
    if proc.returncode or result.get('status') != 'ok':
        raise ValueError(result.get('error') or f'SA action {action} failed.')
    return result
