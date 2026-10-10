"""Saved-search persistence shared by the search action programs."""
import json
import re
from sa.common import document_ref, search_connection
from tdw_config import CONFIG

def run_row(case, run_id):
    if not isinstance(run_id, str) or not re.fullmatch(r'[a-f0-9]{32}', run_id):
        raise ValueError('Choose a valid saved search run.')
    with search_connection() as db:
        row = db.execute('SELECT * FROM search_runs WHERE run_id=? AND case_name=?', (run_id, case)).fetchone()
    if not row: raise ValueError('Search run not found in this case.')
    return row

def summary(case, run_id):
    row = run_row(case, run_id)
    return {'run_id': run_id, 'terms': json.loads(row['terms']), 'whole_word': bool(row['whole_word']),
            'files_searched': row['files_searched'], 'files_skipped': json.loads(row['files_skipped']),
            'total_matching_lines': row['total_hits'], 'files_with_matches': row['files_with_hits'],
            'created': row['created']}

def batch(case, run_id, offset, limit):
    run = run_row(case, run_id)
    with search_connection() as db:
        hits = db.execute('SELECT * FROM search_hits WHERE run_id=? ORDER BY seq LIMIT ? OFFSET ?',
                          (run_id, limit, offset)).fetchall()
        preview = CONFIG['sa']['coverage_preview']
        coverage = db.execute('SELECT file,status,error FROM search_files WHERE run_id=? ORDER BY file LIMIT ?',
                              (run_id, preview+1)).fetchall()
    records, refs = [], {}
    for row in hits:
        name = row['file']
        if name not in refs:
            try: refs[name] = document_ref(case, name)
            except ValueError: refs[name] = {'document_id': None, 'permalink': None}
        records.append({'hit_id': f'{run_id}:{row["seq"]}', 'seq': row['seq'],
                        'file': name, **refs[name], 'match_line': row['match_line'],
                        'start': row['start_line'], 'end': row['end_line'],
                        'citation': f'[{name}:L{row["start_line"]}-L{row["end_line"]}]',
                        'matching_line': row['matching_line'], 'text': row['passage'],
                        'matched_terms': json.loads(row['matched_terms']), 'sha256': row['sha256'],
                        'text_truncated': bool(row['text_truncated'])})
    total = run['total_hits']
    return {'run_id': run_id, 'terms': json.loads(run['terms']), 'whole_word': bool(run['whole_word']),
            'files_searched': run['files_searched'], 'files_skipped': json.loads(run['files_skipped']),
            'total_matching_lines': total, 'files_with_matches': run['files_with_hits'],
            'offset': offset, 'limit': limit, 'records': records, 'complete': offset+limit >= total,
            'next_offset': offset+limit if offset+limit < total else None, 'created': run['created'],
            'document_coverage': [dict(row) for row in coverage[:preview]],
            'document_coverage_truncated': len(coverage)>preview,
            'coverage_note': 'Literal search over indexed processed text. Hits are not events; original page coverage is unverified.'}
