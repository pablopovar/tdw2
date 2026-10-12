"""Saved-search persistence shared by the search action programs."""
import json
import re
from sa.common import search_connection, source_for_unit, unit_ref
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
    unit=row['search_unit'];label='documents' if unit=='document' else 'pages'
    source_key='document' if unit=='document' else 'page_id'
    skipped=[{source_key:item['file'], 'error':item['error']} for item in json.loads(row['files_skipped'])]
    return {'run_id': run_id, 'search_unit':unit,'terms': json.loads(row['terms']), 'whole_word': bool(row['whole_word']),
            f'{label}_searched': row['files_searched'], 'sources_not_searched': skipped,
            'total_matching_lines': row['total_hits'], f'{label}_with_matches': row['files_with_hits'],
            'created': row['created']}

def batch(case, run_id, offset, limit, requested_unit):
    run = run_row(case, run_id)
    unit=run['search_unit']
    if requested_unit!=unit: raise ValueError('Requested search unit does not match the saved search.')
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
            try: refs[name] = unit_ref(case,source_for_unit(case,unit,name),unit)
            except ValueError: refs[name] = ({'document':name,'document_id':None,'permalink':None} if unit=='document' else {'page_id':name,'permalink':None,'page_number':None})
        citation=(f"[{name}:L{row['start_line']}-L{row['end_line']}]" if unit=='document' else
                  f"[Page {refs[name]['page_number']} (link {refs[name]['page_id']}):L{row['start_line']}-L{row['end_line']}]" )
        records.append({'hit_id': f'{run_id}:{row["seq"]}', 'seq': row['seq'],
                        **refs[name], 'match_line': row['match_line'],
                        'start': row['start_line'], 'end': row['end_line'],
                        'citation': citation,
                        'matching_line': row['matching_line'], 'text': row['passage'],
                        'matched_terms': json.loads(row['matched_terms']), 'sha256': row['sha256'],
                        'text_truncated': bool(row['text_truncated'])})
    total = run['total_hits']
    return {'run_id': run_id, 'terms': json.loads(run['terms']), 'whole_word': bool(run['whole_word']),
            'search_unit':unit,'documents_searched' if unit=='document' else 'pages_searched':run['files_searched'],
            'sources_not_searched': [{'document' if unit=='document' else 'page_id':item['file'], 'error':item['error']}
                                     for item in json.loads(run['files_skipped'])],
            'total_matching_lines': total, 'documents_with_matches' if unit=='document' else 'pages_with_matches': run['files_with_hits'],
            'offset': offset, 'limit': limit, 'records': records, 'complete': offset+limit >= total,
            'next_offset': offset+limit if offset+limit < total else None, 'created': run['created'],
            'source_coverage': [({('document' if unit=='document' else 'page_id'):row['file'],'status':row['status'],'error':row['error']} if row['status']!='searched' else {('document' if unit=='document' else 'page_id'):row['file'],'status':row['status']}) for row in coverage[:preview]],
            'source_coverage_truncated': len(coverage)>preview,
            'coverage_note': 'Literal search over indexed processed text. Hits are not events; original page coverage is unverified.'}
