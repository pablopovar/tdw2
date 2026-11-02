"""Saved-search persistence shared by the search action programs."""
import json
import re
from sa.common import search_connection, source_for_unit, unit_source_ref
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
    source_key='document' if unit=='document' else 'page'
    skipped=[{source_key:item['file'], 'error':item['error']} for item in json.loads(row['files_skipped'])]
    return {'run_id': run_id, 'search_unit':unit,'terms': json.loads(row['terms']), 'whole_word': bool(row['whole_word']),
            f'{label}_searched': row['files_searched'], 'sources_not_searched': skipped,
            'total_matching_lines': row['total_hits'], f'{label}_with_matches': row['files_with_hits'],
            'created': row['created']}

def batch(case, run_id, offset, limit, requested_unit, *, include_summary=False, include_coverage=False):
    run = run_row(case, run_id)
    unit=run['search_unit']
    if requested_unit!=unit: raise ValueError('Requested search unit does not match the saved search.')
    with search_connection() as db:
        hits = db.execute('SELECT * FROM search_hits WHERE run_id=? ORDER BY seq LIMIT ? OFFSET ?',
                          (run_id, limit, offset)).fetchall()
        coverage = []
        if include_coverage:
            preview = CONFIG['sa']['coverage_preview']
            coverage = db.execute('SELECT file,status,error FROM search_files WHERE run_id=? ORDER BY file LIMIT ?',
                                  (run_id, preview+1)).fetchall()
    records, refs = [], {}
    for row in hits:
        name = row['file']
        if name not in refs:
            try: refs[name] = unit_source_ref(case,source_for_unit(case,unit,name),unit)
            except ValueError: refs[name] = {'document':name} if unit=='document' else {'page':name}
        citation=f"[{name}:L{row['start_line']}-L{row['end_line']}]"
        records.append({'hit_id': f'{run_id}:{row["seq"]}', 'seq': row['seq'],
                        **refs[name], 'match_line': row['match_line'], 'citation': citation,
                        'text': row['passage'], 'matched_terms': json.loads(row['matched_terms']),
                        'text_truncated': bool(row['text_truncated'])})
    total = run['total_hits']
    result = {'run_id': run_id, 'search_unit':unit, 'offset': offset, 'limit': limit,
              'records': records, 'complete': offset+limit >= total,
              'next_offset': offset+limit if offset+limit < total else None}
    if include_summary:
        label='documents' if unit=='document' else 'pages'
        result.update({'terms':json.loads(run['terms']),'whole_word':bool(run['whole_word']),
                       f'{label}_searched':run['files_searched'],'total_matching_lines':total,
                       f'{label}_with_matches':run['files_with_hits']})
    if include_coverage:
        result['source_coverage'] = [({('document' if unit=='document' else 'page'):row['file'],'status':row['status'],'error':row['error']} if row['status']!='searched' else {('document' if unit=='document' else 'page'):row['file'],'status':row['status']}) for row in coverage[:preview]]
        result['source_coverage_truncated'] = len(coverage)>preview
    return result
