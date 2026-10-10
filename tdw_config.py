"""The one global configuration document. Component manifests are contracts, not settings files."""
import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CONFIG_PATH = Path(os.environ.get('TDW_CONFIG', ROOT / 'config/tdw.conf.json')).resolve()


def load():
    if not CONFIG_PATH.is_file():
        raise RuntimeError(f'Missing TDW configuration: {CONFIG_PATH}')
    try:
        data = json.loads(CONFIG_PATH.read_text(encoding='utf-8'))
    except (OSError, ValueError) as exc:
        raise RuntimeError(f'Invalid TDW configuration {CONFIG_PATH}: {exc}') from exc
    required = {
        'server': ('host', 'port', 'poll_interval_ms', 'request_limit_bytes', 'upload_limit_bytes', 'upload_chunk_bytes', 'document_stream_chunk_bytes', 'sqlite_timeout_seconds'),
        'paths': ('workspace', 'cases', 'chat_db', 'sa_search_db', 'existing_case', 'case_uploads', 'case_notes', 'case_processing', 'case_incoming', 'case_normalization', 'case_extracted', 'case_text', 'case_index_dir', 'case_index', 'case_debug', 'case_history', 'case_permalinks'),
        'sa': ('protocol_version', 'action_timeout_seconds', 'max_result_bytes', 'document_url_prefix', 'document_chunk_bytes', 'transfer_dir', 'index_fallback_glob', 'excluded_filename', 'snippet_chars', 'file_count_preview', 'term_location_chars', 'term_locations_per_term', 'match_line_chars', 'saved_search_hit_limit', 'saved_search_passage_chars', 'error_preview_chars', 'processing_warning_limit', 'processing_warning_log_names', 'processing_warning_markers', 'processing_log_chars', 'processing_log_name', 'coverage_preview', 'index_chunk_lines', 'index_overlap_lines', 'processing_stages'),
        'models': ('ollama_url', 'request_timeout_seconds', 'format_retries'),
        'chat': ('human_speaker', 'sa_speaker', 'system_speaker', 'max_event_hops', 'prompt_history_limit', 'prompt_content_limit_chars', 'saved_prompt_name_limit_chars', 'message_limit_chars', 'member_event_limit_chars', 'case_name_max_chars', 'excluded_legacy_speakers', 'hidden_legacy_actions', 'hidden_legacy_notice', 'context_truncated_notice'),
        'onboarding': ('case_question', 'document_question', 'document_description_limit_chars'),
        'uploads': ('extensions',), 'reviews': ('labels', 'legacy_labels'), 'dashboard': ('action_prompt_preview_chars', 'message_prompt_preview_chars'),
        'theme': ('cherry', 'iron', 'gold', 'black', 'eggshell')
    }
    if data.get('version') != 1:
        raise RuntimeError('TDW configuration version must be 1.')
    for section, keys in required.items():
        if not isinstance(data.get(section), dict):
            raise RuntimeError(f'TDW configuration needs object {section}.')
        missing = [key for key in keys if key not in data[section]]
        if missing:
            raise RuntimeError(f'TDW configuration {section} is missing: {", ".join(missing)}')
    for name in ('host',):
        if not isinstance(data['server'][name], str) or not data['server'][name]:
            raise RuntimeError(f'TDW configuration server.{name} must be a nonempty string.')
    for section, names in {'server': ('port', 'poll_interval_ms', 'request_limit_bytes', 'upload_limit_bytes', 'upload_chunk_bytes', 'document_stream_chunk_bytes', 'sqlite_timeout_seconds'),
                           'sa': ('protocol_version', 'action_timeout_seconds', 'max_result_bytes', 'document_chunk_bytes', 'snippet_chars', 'file_count_preview', 'term_location_chars', 'term_locations_per_term', 'match_line_chars', 'saved_search_hit_limit', 'saved_search_passage_chars', 'error_preview_chars', 'processing_warning_limit', 'processing_log_chars', 'coverage_preview', 'index_chunk_lines'),
                           'models': ('request_timeout_seconds', 'format_retries'),
                           'chat': ('max_event_hops', 'prompt_history_limit', 'prompt_content_limit_chars', 'saved_prompt_name_limit_chars', 'message_limit_chars', 'member_event_limit_chars', 'case_name_max_chars'),
                           'onboarding': ('document_description_limit_chars',)}.items():
        for name in names:
            if type(data[section][name]) is not int or data[section][name] < 1:
                raise RuntimeError(f'TDW configuration {section}.{name} must be a positive integer.')
    for name, value in data['theme'].items():
        if not isinstance(value, str) or len(value) != 7 or value[0] != '#':
            raise RuntimeError(f'TDW theme {name} must be a hex color.')
        try: int(value[1:], 16)
        except ValueError as exc: raise RuntimeError(f'TDW theme {name} must be a hex color.') from exc
    for section, names in {'models': ('ollama_url',), 'sa': ('document_url_prefix', 'transfer_dir', 'index_fallback_glob', 'excluded_filename', 'processing_log_name'),
                           'onboarding': ('case_question', 'document_question'),
                           'chat': ('human_speaker', 'sa_speaker', 'system_speaker', 'hidden_legacy_notice', 'context_truncated_notice')}.items():
        for name in names:
            if not isinstance(data[section][name], str) or not data[section][name]:
                raise RuntimeError(f'TDW configuration {section}.{name} must be a nonempty string.')
    for name in required['paths']:
        if not isinstance(data['paths'][name], str) or (not data['paths'][name] and name != 'existing_case'):
            raise RuntimeError(f'TDW configuration paths.{name} must be a path string.')
    for section, name in (('sa','processing_stages'),('uploads','extensions'),
                          ('sa','processing_warning_log_names'),('sa','processing_warning_markers'),
                          ('chat','excluded_legacy_speakers'),('chat','hidden_legacy_actions')):
        value = data[section][name]
        if not isinstance(value, list) or not all(isinstance(item, str) and item for item in value):
            raise RuntimeError(f'TDW configuration {section}.{name} must be a string list.')
    if not data['sa']['processing_stages'] or not data['uploads']['extensions']:
        raise RuntimeError('TDW needs processing stages and upload extensions.')
    for name in required['dashboard']:
        if type(data['dashboard'][name]) is not int or data['dashboard'][name] < 1:
            raise RuntimeError(f'TDW configuration dashboard.{name} must be a positive integer.')
    for name in ('labels', 'legacy_labels'):
        labels = data['reviews'][name]
        if not isinstance(labels, dict) or not all(isinstance(key,str) and key and isinstance(value,str) and value for key,value in labels.items()):
            raise RuntimeError(f'TDW configuration reviews.{name} must map labels to display text.')
    if data['server']['port'] > 65535:
        raise RuntimeError('TDW configuration server.port is outside the TCP port range.')
    if data['server']['document_stream_chunk_bytes'] > data['sa']['document_chunk_bytes']:
        raise RuntimeError('TDW document stream chunks cannot exceed SA document chunks.')
    if type(data['sa']['index_overlap_lines']) is not int or not 0 <= data['sa']['index_overlap_lines'] < data['sa']['index_chunk_lines']:
        raise RuntimeError('TDW index overlap must be nonnegative and smaller than its chunk.')
    return data


CONFIG = load()


def path(key):
    value = Path(CONFIG['paths'][key])
    return value if value.is_absolute() else ROOT / value
