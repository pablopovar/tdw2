"""SA-owned case storage, source references, and protocol helpers shared by actions."""
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
import uuid

from tdw_config import CONFIG, ROOT, path as config_path

CASES = config_path('cases')
EXISTING = Path(CONFIG['paths']['existing_case']).resolve() if CONFIG['paths']['existing_case'] else None
SEARCH_DB = config_path('sa_search_db')


def processing_environment():
    mapping = {'case_uploads': 'TDW_CASE_UPLOADS', 'case_notes': 'TDW_CASE_NOTES',
               'case_processing': 'TDW_CASE_PROCESSING', 'case_incoming': 'TDW_CASE_INCOMING',
               'case_normalization': 'TDW_CASE_NORMALIZATION', 'case_extracted': 'TDW_CASE_EXTRACTED',
               'case_text': 'TDW_CASE_TEXT', 'case_index_dir': 'TDW_CASE_INDEX_DIR',
               'case_index': 'TDW_CASE_INDEX', 'case_debug': 'TDW_CASE_DEBUG'}
    return {**os.environ, 'TDW_CASES_DIR': str(CASES),
            **{env: CONFIG['paths'][key] for key, env in mapping.items()},
            'TDW_INDEX_CHUNK_LINES': str(CONFIG['sa']['index_chunk_lines']),
            'TDW_INDEX_OVERLAP_LINES': str(CONFIG['sa']['index_overlap_lines'])}


def case_path(case):
    if not isinstance(case, str) or not re.fullmatch(r'[A-Za-z0-9_-]+', case) or len(case) > CONFIG['chat']['case_name_max_chars']:
        raise ValueError('Invalid case name.')
    place = EXISTING if EXISTING and case == EXISTING.name else CASES / case
    if place.is_symlink() or not place.is_dir():
        raise ValueError('Case does not exist.')
    return place


def corpus(case):
    return case_path(case) / CONFIG['paths']['case_text']


def files(case):
    base = corpus(case)
    index = case_path(case) / CONFIG['paths']['case_index']
    if index.exists():
        with sqlite3.connect(index.as_uri() + '?mode=ro', uri=True) as db:
            candidates = [base / row[0] for row in db.execute('SELECT source_path FROM documents')]
    else:
        candidates = list(base.rglob(CONFIG['sa']['index_fallback_glob'])) if base.exists() else []
    return sorted(p for p in candidates if p.is_file() and p.name != CONFIG['sa']['excluded_filename']
                  and p.resolve().is_relative_to(base.resolve()) and not p.is_symlink())


def source(case, name):
    base = corpus(case)
    if not isinstance(name, str) or Path(name).is_absolute() or '..' in Path(name).parts:
        raise ValueError('Use an indexed relative processed filename.')
    candidate = base / name
    if candidate not in files(case):
        raise ValueError('Unknown processed file in this case.')
    return candidate


def registry_path(case):
    return case_path(case) / CONFIG['paths']['case_permalinks']


def sync_permalinks(case):
    location = registry_path(case)
    if EXISTING and case_path(case) == EXISTING:
        if not location.is_file():
            raise ValueError('The read-only existing case has no permalink registry.')
        with sqlite3.connect(location.as_uri() + '?mode=ro', uri=True) as db:
            return {row[1]: row[0] for row in db.execute('SELECT document_id,source_key FROM documents')}
    location.parent.mkdir(parents=True, exist_ok=True)
    available = files(case)
    with sqlite3.connect(location) as db:
        db.execute('CREATE TABLE IF NOT EXISTS documents (document_id TEXT PRIMARY KEY, source_key TEXT NOT NULL UNIQUE, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)')
        for item in available:
            key = item.relative_to(corpus(case)).as_posix()
            db.execute('INSERT OR IGNORE INTO documents(document_id,source_key) VALUES(?,?)', (uuid.uuid4().hex, key))
        return {row[1]: row[0] for row in db.execute('SELECT document_id,source_key FROM documents')}


def document_ref(case, name, mapping=None):
    source(case, name)
    ids = mapping if mapping is not None else sync_permalinks(case)
    document_id = ids.get(Path(name).as_posix())
    if not document_id:
        raise ValueError('No permanent link for this document.')
    prefix = CONFIG['sa']['document_url_prefix'].rstrip('/')
    return {'document_id': document_id, 'permalink': f'{prefix}/{case}/documents/{document_id}'}


def document_for_permalink(case, document_id):
    if not isinstance(document_id, str) or not re.fullmatch(r'[a-f0-9]{32}', document_id):
        raise ValueError('Invalid document link.')
    location = registry_path(case)
    if not location.exists(): sync_permalinks(case)
    with sqlite3.connect(location) as db:
        row = db.execute('SELECT source_key FROM documents WHERE document_id=?', (document_id,)).fetchone()
    if not row: raise ValueError('Document link not found in this case.')
    try: return source(case, row[0])
    except ValueError:
        history = case_path(case) / CONFIG['paths']['case_history']
        candidates = sorted(history.glob(f'*/{CONFIG["paths"]["case_text"]}/{row[0]}'))
        if candidates: return candidates[-1]
        raise ValueError('The processed document is not currently available.')


_MISSING = object()


def action_contract():
    manifest = Path(sys.argv[0] + '.json')
    if not manifest.is_file(): raise ValueError('This SA action has no JSON contract.')
    contract = json.loads(manifest.read_text(encoding='utf-8'))
    if contract.get('name') != Path(sys.argv[0]).name:
        raise ValueError('SA action contract does not match the program.')
    return contract


def validate_action_args(contract, args):
    if not isinstance(args, dict): raise ValueError('SA args must be an object.')
    fields = {**contract['args'].get('optional', {}), **contract['args'].get('fields', {})}
    for name, field in fields.items():
        declared = field if isinstance(field, str) else field.get('type')
        if isinstance(field, dict) and field.get('required') and name not in args:
            raise ValueError(f"SA action {contract['name']} needs {name}.")
        if name in args and not {'string': isinstance(args[name], str),
                                 'array': isinstance(args[name], list),
                                 'boolean': type(args[name]) is bool,
                                 'integer': type(args[name]) is int,
                                 'object': isinstance(args[name], dict)}.get(declared, False):
            raise ValueError(f"SA action {contract['name']}: invalid {name}.")
    unknown = set(args) - set(fields)
    if unknown:
        raise ValueError(f"SA action {contract['name']}: unknown argument {sorted(unknown)[0]}.")


def bounded(args, key, *, low=None, high=None, default=_MISSING):
    spec = action_contract()['args']
    bound = spec['bounds'][key]
    minimum = max(bound['min'], low) if low is not None else bound['min']
    maximum = min(bound['max'], high) if high is not None else bound['max']
    fallback = spec['defaults'].get(key, _MISSING) if default is _MISSING else default
    value = args.get(key, fallback)
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError(f'{key} must be an integer from {minimum} to {maximum}.')
    return value


def terms_arg(args):
    spec = action_contract()['args']['term_limits']
    minimum, maximum, max_chars = spec['min'], spec['max'], spec['max_chars']
    terms = args.get('terms')
    if not isinstance(terms, list) or not minimum <= len(terms) <= maximum or any(
        not isinstance(term, str) or not term.strip() or len(term) > max_chars or '\n' in term for term in terms
    ):
        raise ValueError(f'Provide {minimum}–{maximum} nonempty literal terms, each at most {max_chars} characters.')
    return [term.strip() for term in terms]


def literal_text_arg(args):
    maximum = action_contract()['args']['text_max_chars']
    text = args.get('text')
    if not isinstance(text, str) or not text.strip() or len(text) > maximum or '\n' in text:
        raise ValueError(f'Provide one nonempty literal search string, max {maximum} characters.')
    return text


def snippet(case, item, lines, start, end, digest):
    name = item.relative_to(corpus(case)).as_posix()
    original = '\n'.join(lines[start-1:end])
    text = original[:CONFIG['sa']['snippet_chars']]
    return {'file': name, **document_ref(case, name), 'start': start, 'end': end,
            'citation': f'[{name}:L{start}-L{end}]', 'sha256': digest,
            'text': text, 'text_truncated': text != original}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def search_connection():
    SEARCH_DB.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(SEARCH_DB, timeout=CONFIG['server']['sqlite_timeout_seconds'])
    db.row_factory = sqlite3.Row
    db.executescript('''CREATE TABLE IF NOT EXISTS search_runs (
        run_id TEXT PRIMARY KEY, case_name TEXT NOT NULL, terms TEXT NOT NULL,
        whole_word INTEGER NOT NULL, before_lines INTEGER NOT NULL, after_lines INTEGER NOT NULL,
        created REAL NOT NULL, files_searched INTEGER NOT NULL DEFAULT 0,
        files_skipped TEXT NOT NULL DEFAULT '[]', total_hits INTEGER NOT NULL DEFAULT 0,
        files_with_hits INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS search_hits (
        run_id TEXT NOT NULL, seq INTEGER NOT NULL, file TEXT NOT NULL,
        match_line INTEGER NOT NULL, start_line INTEGER NOT NULL, end_line INTEGER NOT NULL,
        matching_line TEXT NOT NULL, passage TEXT NOT NULL, matched_terms TEXT NOT NULL,
        sha256 TEXT NOT NULL, text_truncated INTEGER NOT NULL,
        PRIMARY KEY(run_id,seq));
        CREATE INDEX IF NOT EXISTS search_hits_file ON search_hits(run_id,file,match_line);
        CREATE TABLE IF NOT EXISTS search_files (
        run_id TEXT NOT NULL, file TEXT NOT NULL, status TEXT NOT NULL,
        bytes INTEGER, sha256 TEXT, error TEXT, PRIMARY KEY(run_id,file));''')
    return db


def read_request():
    request = json.load(sys.stdin)
    if not isinstance(request, dict) or request.get('version') != CONFIG['sa']['protocol_version']:
        raise ValueError('Invalid SA protocol version.')
    if not isinstance(request.get('args'), dict):
        raise ValueError('SA args must be an object.')
    case = request.get('case')
    if not isinstance(case, str) or not re.fullmatch(r'[A-Za-z0-9_-]+', case) or len(case) > CONFIG['chat']['case_name_max_chars']:
        raise ValueError('Invalid case name.')
    contract = action_contract()
    args = request['args']
    for _ in range(CONFIG['chat']['max_event_hops']):
        if not isinstance(args.get('args'), dict): break
        if args.get('action') != contract['name']:
            raise ValueError('Nested SA action does not match the outer action.')
        args = args['args']
    validate_action_args(contract, args)
    request['args'] = {**contract['args']['defaults'], **args}
    return request


def run_action(function):
    request = None
    try:
        request = read_request()
        payload = function(request['case'], request['args'])
        if not isinstance(payload, dict): raise ValueError('Action must return an object.')
        result = {'version': CONFIG['sa']['protocol_version'], 'status': 'ok',
                  'case': request['case'], 'action': Path(sys.argv[0]).name,
                  'request': {'action': Path(sys.argv[0]).name, 'args': request['args']}, **payload}
        print(json.dumps(result, ensure_ascii=False))
    except Exception as exc:
        result = {'version': CONFIG['sa']['protocol_version'], 'status': 'error',
                  'action': Path(sys.argv[0]).name, 'error': str(exc)}
        if isinstance(request, dict):
            result['case'] = request.get('case')
            result['request'] = {'action': Path(sys.argv[0]).name,
                                 'args': request.get('args')}
        print(json.dumps(result, ensure_ascii=False))
        raise SystemExit(1)
