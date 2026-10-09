"""Deterministic, case-scoped SA actions. No model and no shell command input."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sqlite3
import tempfile
import shutil
import uuid

ROOT = Path(__file__).resolve().parents[1]
CASES = ROOT / 'workspace/cases'
EXISTING = Path(os.environ['TDW_EXISTING_CASE']).resolve() if os.environ.get('TDW_EXISTING_CASE') else None
ACTIONS = {
    'list-files': 'List processed files. Optional offset and limit (max 100).',
    'match-word-files': 'Original sample action. Required text: literal case-insensitive substring. Counts by file in corpus root; not recursive.',
    'find': 'Find literal occurrences recursively. Required text. Optional file (exact relative path), offset, limit (max 50). Returns true occurrence counts and line locations; case-insensitive.',
    'find-any': 'Find documents containing ANY supplied literal term (OR). Required terms: list of 1-20 strings. Returns per-term hits and document locations.',
    'find-sequence': 'Find documents containing at least min_terms supplied literal terms in the supplied order; terms need not be adjacent. Required terms list; optional min_terms (default 2). Example [Mario,Luis,Rodriguez,Cobos,Silo] matches Mario then Rodriguez or Mario then Silo.',
    'find-all': 'Find documents containing EVERY supplied literal term (AND), in any order. Required terms: list of 1-20 strings.',
    'word-context': 'Same literal search as find, with before and after lines (0–20; default 5).',
    'read-range': 'Read processed file. Required file, start (1-based), end (inclusive; max 200 lines).',
    'read-file': 'Read a complete processed file verbatim (max 1 MiB). Required file.',
}


def case_path(case):
    if not isinstance(case, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,100}', case):
        raise ValueError('Use a case name containing letters, numbers, underscores or hyphens.')
    path = EXISTING if EXISTING and case == EXISTING.name else CASES / case
    if path.is_symlink() or not path.is_dir():
        raise ValueError('Case does not exist.')
    return path


def corpus(case):
    return case_path(case) / '03_processing/034_text_concatenated'


def files(case):
    base = corpus(case)
    db = case_path(case)/'04_retrieval_index/case_search.sqlite'
    if db.exists():
        with sqlite3.connect(db.as_uri()+'?mode=ro',uri=True) as connection:
            candidates=[base/row[0] for row in connection.execute('SELECT source_path FROM documents')]
    else:
        candidates=list(base.rglob('*.txt'))
    return sorted(p for p in candidates if p.is_file() and p.name != 'README.txt'
                  and p.resolve().is_relative_to(base.resolve()) and not p.is_symlink())


def registry_path(case):
    return case_path(case) / '07_documents/permalinks.sqlite'


def sync_permalinks(case):
    """Persist one opaque URL per indexed document; processing rebuilds leave this registry alone."""
    path = registry_path(case)
    path.parent.mkdir(parents=True, exist_ok=True)
    available = files(case)
    with sqlite3.connect(path) as db:
        db.execute('''CREATE TABLE IF NOT EXISTS documents (
            document_id TEXT PRIMARY KEY,
            source_key TEXT NOT NULL UNIQUE,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )''')
        for source in available:
            key = source.relative_to(corpus(case)).as_posix()
            db.execute('INSERT OR IGNORE INTO documents(document_id,source_key) VALUES(?,?)',
                       (uuid.uuid4().hex, key))
        return {row[1]: row[0] for row in db.execute('SELECT document_id,source_key FROM documents')}


def document_ref(case, name, mapping=None):
    source(case, name)
    mapping = mapping if mapping is not None else sync_permalinks(case)
    key = Path(name).as_posix()
    doc_id = mapping.get(key)
    if not doc_id:
        raise ValueError('No permanent link is registered for this document.')
    return {'document_id': doc_id, 'permalink': f'/cases/{case}/documents/{doc_id}'}


def document_for_permalink(case, document_id):
    if not isinstance(document_id, str) or not re.fullmatch(r'[a-f0-9]{32}', document_id):
        raise ValueError('Invalid document link.')
    path = registry_path(case)
    if not path.exists():
        sync_permalinks(case)
    with sqlite3.connect(path) as db:
        row = db.execute('SELECT source_key FROM documents WHERE document_id=?', (document_id,)).fetchone()
    if not row:
        raise ValueError('Document link not found in this case.')
    name = row[0]
    try:
        return source(case, name)
    except ValueError:
        # During a rebuild (and if a document is later removed from the live
        # index), the last processed copy remains in the case's history.
        history = case_path(case) / '06_history'
        candidates = sorted(history.glob(f'*/03_processing/034_text_concatenated/{name}'))
        if candidates:
            return candidates[-1]
        raise ValueError('The processed document is not currently available.')


def source(case, name):
    base = corpus(case)
    if not isinstance(name, str) or Path(name).is_absolute():
        raise ValueError('Use a relative processed filename from SA.')
    path = base / name
    if path not in files(case):
        raise ValueError('Unknown processed file in this case.')
    return path


def bounded(args, key, default, low, high):
    value = args.get(key, default)
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f'{key} must be an integer from {low} to {high}.')
    return value


def snippet(case, path, lines, start, end, digest):
    name = path.relative_to(corpus(case)).as_posix()
    original = '\n'.join(lines[start-1:end])
    text = original[:16000]
    return {'file': name, **document_ref(case, name), 'start': start, 'end': end,
            'citation': f'[{name}:L{start}-L{end}]', 'sha256': digest,
            'text': text, 'text_truncated': text != original}


def execute(case, request):
    case_path(case)
    if not isinstance(request, dict):
        raise ValueError('SA request must be an object.')
    action = request.get('action')
    args = request.get('args', {})
    # Accept the UI/model envelope even when the caller accidentally places
    # another complete SA request inside `args`.
    for _ in range(3):
        if not (isinstance(args, dict) and isinstance(args.get('args'), dict)):
            break
        nested_action = args.get('action')
        if nested_action and nested_action != action:
            raise ValueError('Outer and nested SA action names must match.')
        if nested_action == action:
            args = args['args']
        else:
            break
    if action not in ACTIONS or not isinstance(args, dict):
        raise ValueError('Choose a listed SA action and object arguments.')
    result = {'status': 'ok', 'case': case, 'action': action, 'request': request}
    available = files(case)
    if not available:
        raise ValueError('No processed text. Upload and process documents first.')
    if action == 'match-word-files':
        text = args.get('text', '')
        if not isinstance(text, str) or not text.strip() or '\n' in text or len(text) > 500:
            raise ValueError('Provide one nonempty literal search string, max 500 characters.')
        # Preserve the sample executable, but provide only indexed source files:
        # the corpus directory may also contain aggregate/debug text.
        with tempfile.TemporaryDirectory(prefix='sa-sample-') as stage:
            for path in available:
                if path.parent==corpus(case):
                    shutil.copyfile(path,Path(stage)/path.name)
            proc = subprocess.run(['bash', str(ROOT/'sa/actions/match-word-files'), stage, text],
                                  capture_output=True, text=True, timeout=90)
        if proc.returncode:
            raise ValueError(proc.stderr or 'Sample action failed.')
        return {**result, 'scope': 'Indexed top-level .txt files only; original sample matching behavior.',
                'output': proc.stdout[:30000], 'complete': len(proc.stdout) <= 30000}
    offset = bounded(args, 'offset', 0, 0, 10000000)
    limit = bounded(args, 'limit', 20, 1, 100 if action == 'list-files' else 50)
    if action == 'list-files':
        records = [{'file': p.relative_to(corpus(case)).as_posix(),
                    **document_ref(case, p.relative_to(corpus(case)).as_posix()),
                    'bytes': p.stat().st_size} for p in available]
        return {**result, 'total': len(records), 'records': records[offset:offset+limit],
                'complete': offset+limit >= len(records), 'next_offset': offset+limit if offset+limit < len(records) else None}
    if action == 'read-range':
        path = source(case, args.get('file'))
        data = path.read_bytes()
        lines = data.decode('utf-8', errors='replace').splitlines()
        start = bounded(args, 'start', 1, 1, max(1, len(lines)))
        end = bounded(args, 'end', min(start+79, len(lines)), start, min(start+199, len(lines)))
        record = snippet(case, path, lines, start, end, hashlib.sha256(data).hexdigest())
        return {**result, 'record': record, 'total_lines': len(lines), 'next_line': end+1 if end < len(lines) else None}
    if action == 'read-file':
        path = source(case, args.get('file'))
        data = path.read_bytes()
        if len(data) > 1024 * 1024:
            raise ValueError('This file exceeds 1 MiB. Use read-range to inspect it in sections.')
        # Preserve the decoded file's exact line endings and whitespace.
        text = data.decode('utf-8')
        name = path.relative_to(corpus(case)).as_posix()
        return {**result, 'file': name, **document_ref(case, name),
                'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest(), 'text': text}
    if action in {'find-any','find-sequence','find-all'}:
        terms=args.get('terms')
        if (not isinstance(terms,list) or not 1<=len(terms)<=20 or
            any(not isinstance(t,str) or not t.strip() or len(t)>200 or '\n' in t for t in terms)):
            raise ValueError('Provide 1–20 nonempty literal terms, each at most 200 characters.')
        terms=[t.strip() for t in terms]
        offset=bounded(args,'offset',0,0,10000000)
        limit=bounded(args,'limit',20,1,50)
        min_terms=bounded(args,'min_terms',2,2,len(terms)) if action=='find-sequence' else None
        matched_docs=[]
        per_term={term:0 for term in terms}
        occurrences=[]
        for path in available:
            data=path.read_bytes(); lines=data.decode('utf-8',errors='replace').splitlines()
            digest=hashlib.sha256(data).hexdigest()
            content='\n'.join(lines)
            term_lines={term:[] for term in terms}
            term_offsets={term:[match.span() for match in re.finditer(re.escape(term),content,re.IGNORECASE)] for term in terms}
            for number,line in enumerate(lines,1):
                folded=line.casefold()
                for term in terms:
                    if term.casefold() in folded:
                        term_lines[term].append({'line':number,'text':line[:1500]})
            present=[term for term in terms if term_lines[term]]
            for term in present:per_term[term]+=1
            if action=='find-any':
                accepted=bool(present); matched=present
            elif action=='find-all':
                accepted=len(present)==len(terms); matched=terms if accepted else []
            else:
                # Find an ordered subsequence in the actual document text,
                # allowing arbitrary text between terms. Greedy earliest
                # positions maximize the remaining room for later terms.
                ordered=[]; cursor=0
                for term in terms:
                    span=next((match for match in term_offsets[term] if match[0]>=cursor),None)
                    if span is not None:
                        ordered.append(term);cursor=span[1]
                accepted=len(ordered)>=min_terms;matched=ordered if accepted else []
            if accepted:
                matched_docs.append({'file':path.relative_to(corpus(case)).as_posix(),
                    **document_ref(case, path.relative_to(corpus(case)).as_posix()),
                    'sha256':digest,'matched_terms':matched,
                    'term_locations':{term:term_lines[term][:5] for term in matched}})
        selected=matched_docs[offset:offset+limit]
        return {**result,'matching':{'find-any':'case-insensitive literal OR across terms',
                    'find-sequence':'case-insensitive literal terms present in supplied order; terms may be separated',
                    'find-all':'case-insensitive literal AND across terms'}[action],
                'terms':terms,'files_searched':len(available),'documents_found':len(matched_docs),
                'document_counts_by_term':per_term,'records':selected,
                'complete':offset+limit>=len(matched_docs),
                'next_offset':offset+limit if offset+limit<len(matched_docs) else None}
    text = args.get('text', '')
    if not isinstance(text, str) or not text.strip() or len(text) > 500 or '\n' in text:
        raise ValueError('Provide one nonempty literal search string, max 500 characters.')
    pattern = re.compile(re.escape(text), re.IGNORECASE)
    before = bounded(args, 'before', 5 if action == 'word-context' else 0, 0, 20)
    after = bounded(args, 'after', 5 if action == 'word-context' else 0, 0, 20)
    selected = [source(case, args['file'])] if args.get('file') else available
    total = 0
    records = []
    file_counts = []
    for path in selected:
        data = path.read_bytes()
        lines = data.decode('utf-8', errors='replace').splitlines()
        digest = hashlib.sha256(data).hexdigest()
        count = 0
        for number, line in enumerate(lines, 1):
            for match in pattern.finditer(line):
                if offset <= total < offset+limit:
                    item = snippet(case, path, lines, max(1, number-before), min(len(lines), number+after), digest)
                    item.update({'match_line': number, 'match_column': match.start()+1})
                    records.append(item)
                total += 1
                count += 1
        if count:
            name = path.relative_to(corpus(case)).as_posix()
            file_counts.append({'file': name, **document_ref(case, name), 'occurrences': count})
    return {**result, 'matching': 'case-insensitive literal substring; each occurrence counted once',
            'files_searched': len(selected), 'total_occurrences': total, 'file_counts': file_counts[:100],
            'file_counts_truncated': len(file_counts)>100, 'records': records,
            'complete': offset+limit >= total, 'next_offset': offset+limit if offset+limit < total else None}


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('case')
    parser.add_argument('request', help='JSON: {"action":"find","args":{"text":"CPR"}}')
    options = parser.parse_args()
    try:
        print(json.dumps(execute(options.case, json.loads(options.request)), ensure_ascii=False, indent=2))
    except Exception as exc:
        print(json.dumps({'status': 'error', 'error': str(exc)}))
        raise SystemExit(1)
