"""Developer-only trace storage. Nothing here is published to the case feed."""
import json
from datetime import datetime, timezone
from pathlib import Path
import re
import threading
import time

from tdw_config import CONFIG, ROOT

_LOCK = threading.Lock()
_TRACE_STARTED = datetime.now(timezone.utc).strftime(CONFIG['debug']['trace_timestamp_format'])
_TRACE_FILES = {}


def enabled():
    return CONFIG['debug']['enabled'] is True


def trace(case, event, **details):
    """Append an event to this case's valid JSON trace for the current server session."""
    if not enabled():
        return
    if not isinstance(case, str) or not re.fullmatch(r'[A-Za-z0-9_-]+', case):
        raise ValueError('Invalid case name for debug trace.')
    directory = Path(CONFIG['debug']['trace_directory'])
    directory = directory if directory.is_absolute() else ROOT / directory
    if not directory.is_dir():
        raise RuntimeError('The configured debug trace directory does not exist.')
    destination = _TRACE_FILES.setdefault(case, directory / CONFIG['debug']['trace_filename_template'].format(
        case=case, started=_TRACE_STARTED))
    if not destination.resolve().is_relative_to(directory.resolve()):
        raise RuntimeError('The configured debug trace filename escapes its directory.')
    entry = {'timestamp': time.time(), 'event': event, 'case': case, **details}
    encoded = json.dumps(entry, ensure_ascii=False, default=str).encode('utf-8')
    with _LOCK:
        if not destination.exists():
            destination.write_bytes(b'[]')
        with destination.open('r+b') as stream:
            stream.seek(0, 2)
            size = stream.tell()
            if size < 2:
                raise RuntimeError('The debug trace file is invalid.')
            stream.seek(-1, 2)
            stream.write((b',' if size > 2 else b'') + b'\n' + encoded + b']')
