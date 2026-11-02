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
SEARCH_DB = config_path('sa_search_db')


def is_case_workspace(place):
    """Return true only for a case created through SA's canonical intake scaffold."""
    return (place.is_dir() and not place.is_symlink() and
            (place / 'README.txt').is_file() and
            (place / CONFIG['paths']['case_uploads']).is_dir() and
            (place / CONFIG['paths']['case_processing']).is_dir())


def processing_environment():
    mapping = {'case_uploads': 'TDW_CASE_UPLOADS', 'case_notes': 'TDW_CASE_NOTES',
               'case_processing': 'TDW_CASE_PROCESSING', 'case_incoming': 'TDW_CASE_INCOMING',
               'case_normalization': 'TDW_CASE_NORMALIZATION', 'case_extracted': 'TDW_CASE_EXTRACTED',
               'case_text': 'TDW_CASE_TEXT', 'case_index_dir': 'TDW_CASE_INDEX_DIR',
               'case_index': 'TDW_CASE_INDEX', 'case_debug': 'TDW_CASE_DEBUG'}
    return {**os.environ, 'TDW_CASES_DIR': str(CASES),
            **{env: CONFIG['paths'][key] for key, env in mapping.items()},
            'TDW_INDEX_CHUNK_LINES': str(CONFIG['sa']['index_chunk_lines']),
            'TDW_INDEX_OVERLAP_LINES': str(CONFIG['sa']['index_overlap_lines']),
            'TDW_PROCESSING_BATCH_SIZE': str(CONFIG['sa']['processing_batch_size']),
            'TDW_PROCESSING_DOCUMENT_TIMEOUT_SECONDS': str(CONFIG['sa']['processing_document_timeout_seconds'])}


def case_path(case):
    if not isinstance(case, str) or not re.fullmatch(r'[A-Za-z0-9_-]+', case) or len(case) > CONFIG['chat']['case_name_max_chars']:
        raise ValueError('Invalid case name.')
    place = CASES / case
    if not is_case_workspace(place):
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


def pages(case):
    base = case_path(case) / CONFIG['paths']['case_extracted']
    return sorted(p for p in base.glob('*.txt') if p.is_file() and p.name != CONFIG['sa']['excluded_filename']
                  and not p.is_symlink()) if base.exists() else []


def search_unit(args):
    unit = args.get('search_unit')
    if unit not in {'document','page'}:
        raise ValueError("Set search_unit to 'document' or 'page'.")
    return unit


def unit_items(case, unit):
    if unit == 'document': return files(case)
    if unit == 'page': return pages(case)
    raise ValueError("Set search_unit to 'document' or 'page'.")


def unit_target(args, unit):
    return args.get('document') if unit == 'document' else args.get('page_id')


def source_for_unit(case, unit, name):
    if unit == 'document': return source(case, name)
    if unit != 'page': raise ValueError("Set search_unit to 'document' or 'page'.")
    if isinstance(name, str) and not re.fullmatch(r'[a-f0-9]{32}', name):
        for item in pages(case):
            if item.name == name:
                return item
    return page_for_permalink(case, name)


def unit_ref(case, item, unit, mapping=None):
    if unit == 'document':
        name = item.relative_to(corpus(case)).as_posix()
        ids = mapping if mapping is not None else sync_permalinks(case)
        document_id = ids.get(Path(name).as_posix())
        if not document_id: raise ValueError('No permanent link for this document.')
        prefix = CONFIG['sa']['document_url_prefix'].rstrip('/')
        return {'document':name,'document_id':document_id,
                'permalink':f'{prefix}/{case}/documents/{document_id}'}
    if unit != 'page': raise ValueError("Set search_unit to 'document' or 'page'.")
    match = re.fullmatch(r'(.+)__page-(\d+)\.txt',item.name)
    if not match: raise ValueError('Indexed page filename does not identify its source document and page number.')
    ids = mapping if mapping is not None else sync_page_permalinks(case)
    page_id = ids.get(item.name)
    if not page_id: raise ValueError('No permanent link for this page.')
    prefix = CONFIG['sa']['document_url_prefix'].rstrip('/')
    return {'page_id':page_id,'permalink':f'{prefix}/{case}/pages/{page_id}',
            'page_number':int(match.group(2))}


def unit_source_ref(case, item, unit):
    """Return a stable source name without creating or synchronizing link state."""
    if unit == 'document':
        return {'document': item.relative_to(corpus(case)).as_posix()}
    if unit != 'page':
        raise ValueError("Set search_unit to 'document' or 'page'.")
    match = re.fullmatch(r'(.+)__page-(\d+)\.txt', item.name)
    if not match:
        raise ValueError('Page filename does not identify its source document and page number.')
    return {'page': item.name, 'page_number': int(match.group(2))}


def sync_page_permalinks(case, available=None):
    location = registry_path(case)
    location.parent.mkdir(parents=True,exist_ok=True)
    available = pages(case) if available is None else available
    with sqlite3.connect(location) as db:
        db.execute('CREATE TABLE IF NOT EXISTS pages (page_id TEXT PRIMARY KEY, source_key TEXT NOT NULL UNIQUE, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)')
        for item in available:
            db.execute('INSERT OR IGNORE INTO pages(page_id,source_key) VALUES(?,?)',(uuid.uuid4().hex,item.name))
        return {row[1]:row[0] for row in db.execute('SELECT page_id,source_key FROM pages')}


def page_for_permalink(case, page_id):
    if not isinstance(page_id,str) or not re.fullmatch(r'[a-f0-9]{32}',page_id): raise ValueError('Invalid page link.')
    location=registry_path(case)
    if not location.exists(): raise ValueError('Page link not found in this case.')
    with sqlite3.connect(location) as db:
        row=db.execute('SELECT source_key FROM pages WHERE page_id=?',(page_id,)).fetchone()
    if not row: raise ValueError('Page link not found in this case.')
    candidate=case_path(case)/CONFIG['paths']['case_extracted']/row[0]
    if candidate in pages(case): return candidate
    history=case_path(case)/CONFIG['paths']['case_history']
    pattern=f"*/{CONFIG['paths']['case_processing']}/{CONFIG['paths']['case_extracted']}/{row[0]}"
    candidates=sorted(history.glob(pattern))
    if candidates:return candidates[-1]
    raise ValueError('The processed page is not currently available.')


def unit_source_key(case,item,unit):
    if unit=='document': return item.relative_to(corpus(case)).as_posix()
    return item.name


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


def sync_permalinks(case, available=None):
    location = registry_path(case)
    location.parent.mkdir(parents=True, exist_ok=True)
    available = files(case) if available is None else available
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
    if not location.exists(): raise ValueError('Document link not found in this case.')
    with sqlite3.connect(location) as db:
        row = db.execute('SELECT source_key FROM documents WHERE document_id=?', (document_id,)).fetchone()
    if not row: raise ValueError('Document link not found in this case.')
    try: return source(case, row[0])
    except ValueError:
        history = case_path(case) / CONFIG['paths']['case_history']
        candidates = sorted(history.glob(f'*/{CONFIG["paths"]["case_text"]}/{row[0]}'))
        if candidates: return candidates[-1]
        raise ValueError('The processed document is not currently available.')


def action_contract():
    manifest = Path(sys.argv[0] + '.json')
    if not manifest.is_file(): raise ValueError('This SA action has no JSON contract.')
    contract = json.loads(manifest.read_text(encoding='utf-8'))
    if contract.get('name') != Path(sys.argv[0]).name:
        raise ValueError('SA action contract does not match the program.')
    return contract


def validate_action_args(contract, args):
    if not isinstance(args, dict): raise ValueError('SA args must be an object.')
    for name, value in contract['args'].get('defaults', {}).items():
        args.setdefault(name, value)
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
        if name in args and isinstance(field,dict) and 'enum' in field and args[name] not in field['enum']:
            raise ValueError(f"SA action {contract['name']}: {name} must be one of {', '.join(field['enum'])}.")
    for name, bound in contract['args'].get('bounds', {}).items():
        if name not in args:
            continue
        value = args[name]
        minimum, maximum = bound.get('min'), bound.get('max')
        if type(value) is not int or type(minimum) is not int or type(maximum) is not int or not minimum <= value <= maximum:
            raise ValueError(f"SA action {contract['name']}: {name} must be an integer from {minimum} to {maximum}.")
    unit_name=contract['args'].get('unit_field')
    unit_targets=contract['args'].get('unit_target_fields')
    if unit_name:
        unit=args.get(unit_name)
        if unit not in unit_targets:
            raise ValueError(f"SA action {contract['name']} must explicitly select a supported search unit.")
        selected=[key for key in unit_targets.values() if key in args]
        if len(selected)>1 or (selected and selected[0]!=unit_targets[unit]):
            raise ValueError(f"SA action {contract['name']} source selector does not match {unit_name}.")
        if contract['args'].get('unit_target_required') and not selected:
            raise ValueError(f"SA action {contract['name']} requires a source selector for {unit}.")
    maximum_span = contract['args'].get('max_span_lines')
    if maximum_span is not None and 'start' in args and 'end' in args:
        if args['end'] < args['start']:
            raise ValueError(f"SA action {contract['name']}: end must be at least start.")
        if args['end'] - args['start'] + 1 > maximum_span:
            raise ValueError(f"SA action {contract['name']}: read at most {maximum_span} lines per range.")
    if maximum_span is not None and isinstance(args.get('ranges'), list):
        for index, item in enumerate(args['ranges'], 1):
            if (not isinstance(item, dict) or type(item.get('start')) is not int or
                type(item.get('end')) is not int or item['end'] < item['start']):
                raise ValueError(f"SA action {contract['name']}: range {index} needs valid start and end lines.")
            if item['end'] - item['start'] + 1 > maximum_span:
                raise ValueError(f"SA action {contract['name']}: range {index} exceeds {maximum_span} lines.")
    unknown = set(args) - set(fields)
    if unknown:
        raise ValueError(f"SA action {contract['name']}: unknown argument {sorted(unknown)[0]}.")


def bounded(args, key, *, low=None, high=None):
    spec = action_contract()['args']
    bound = spec['bounds'][key]
    minimum = max(bound['min'], low) if low is not None else bound['min']
    maximum = min(bound['max'], high) if high is not None else bound['max']
    value = args.get(key)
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


def unit_snippet(case,item,lines,start,end,unit):
    ref=unit_source_ref(case,item,unit)
    name=ref.get('document') or ref['page']
    original='\n'.join(lines[start-1:end]);text=original[:CONFIG['sa']['snippet_chars']]
    return {**ref,'start':start,'end':end,'citation':f'[{name}:L{start}-L{end}]',
            'text':text,'text_truncated':text!=original}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def search_connection():
    SEARCH_DB.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(SEARCH_DB, timeout=CONFIG['server']['sqlite_timeout_seconds'])
    db.row_factory = sqlite3.Row
    db.executescript('''CREATE TABLE IF NOT EXISTS search_runs (
        run_id TEXT PRIMARY KEY, case_name TEXT NOT NULL, terms TEXT NOT NULL,
        whole_word INTEGER NOT NULL, before_lines INTEGER NOT NULL, after_lines INTEGER NOT NULL,
        search_unit TEXT NOT NULL DEFAULT 'document',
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
    columns={row[1] for row in db.execute('PRAGMA table_info(search_runs)')}
    if 'search_unit' not in columns:
        db.execute("ALTER TABLE search_runs ADD COLUMN search_unit TEXT NOT NULL DEFAULT 'document'")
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
    request['args'] = args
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
