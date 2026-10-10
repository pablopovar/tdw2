"""Use the checked-in global configuration with the container's case mount."""
import json
import os
from pathlib import Path


source = Path('/app/config/tdw.conf.json')
target = Path(os.environ['TDW_CONFIG'])
existing = Path(os.environ['TDW_EXISTING_CASE_PATH'])
if not source.is_file():
    raise SystemExit(f'Missing TDW configuration: {source}')
if not existing.is_dir():
    raise SystemExit(f'Existing case mount is unavailable: {existing}')

config = json.loads(source.read_text(encoding='utf-8'))
config['paths']['existing_case'] = str(existing)
target.write_text(json.dumps(config), encoding='utf-8')
os.execvp('python3', ['python3', '/app/server.py'])
