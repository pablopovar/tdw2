"""The one global configuration document. Component manifests are contracts, not settings files."""
import json
import os
from pathlib import Path
import re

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
        'server': ('host', 'port', 'request_limit_bytes', 'upload_limit_bytes', 'upload_chunk_bytes', 'document_stream_chunk_bytes', 'sqlite_timeout_seconds'),
        'paths': ('workspace', 'cases', 'chat_db', 'sa_search_db', 'case_uploads', 'case_notes', 'case_processing', 'case_incoming', 'case_normalization', 'case_extracted', 'case_text', 'case_index_dir', 'case_index', 'case_debug', 'case_history', 'case_permalinks'),
        'sa': ('protocol_version', 'action_timeout_seconds', 'action_timeout_seconds_by_action', 'processing_batch_size', 'processing_document_timeout_seconds', 'max_result_bytes', 'document_url_prefix', 'document_chunk_bytes', 'transfer_dir', 'index_fallback_glob', 'excluded_filename', 'snippet_chars', 'file_count_preview', 'term_location_chars', 'term_locations_per_term', 'match_line_chars', 'saved_search_hit_limit', 'saved_search_passage_chars', 'error_preview_chars', 'processing_warning_limit', 'processing_warning_log_names', 'processing_warning_markers', 'processing_log_chars', 'processing_log_name', 'coverage_preview', 'index_chunk_lines', 'index_overlap_lines', 'processing_stages'),
        'models': ('ollama_url', 'request_timeout_seconds', 'format_retries', 'member_diagnostic_log_name'),
        'prompts': ('embeddable',),
        'debug': ('enabled', 'delete_confirmation', 'remove_turn_confirmation', 'remove_turn_final_question', 'trace_directory', 'trace_filename_template', 'trace_timestamp_format', 'container_log_directory', 'container_log_filename_template', 'container_log_timestamp_format'),
        'chat': ('human_speaker', 'sa_speaker', 'system_speaker', 'workbench_speaker', 'max_event_hops', 'prompt_history_limit', 'prompt_content_limit_chars', 'saved_prompt_name_limit_chars', 'message_limit_chars', 'member_event_limit_chars', 'case_name_max_chars', 'excluded_legacy_speakers', 'excluded_context_kinds', 'hidden_legacy_actions', 'hidden_legacy_notice', 'context_truncated_notice'),
        'onboarding': ('case_question', 'document_question', 'document_description_limit_chars'),
        'uploads': ('extensions', 'batch_limit'), 'reviews': ('labels', 'legacy_labels'),
        'review_queue': ('max_items_per_turn','item_text_limit_chars','feed_notice'), 'challenges': ('first',),
        'dashboard': ('action_prompt_preview_chars', 'message_prompt_preview_chars','sa_presentation_icon','sa_presentation_label'),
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
    for section, names in {'server': ('port', 'request_limit_bytes', 'upload_limit_bytes', 'upload_chunk_bytes', 'document_stream_chunk_bytes', 'sqlite_timeout_seconds'),
                           'sa': ('protocol_version', 'action_timeout_seconds', 'processing_batch_size', 'processing_document_timeout_seconds', 'max_result_bytes', 'document_chunk_bytes', 'snippet_chars', 'file_count_preview', 'term_location_chars', 'term_locations_per_term', 'match_line_chars', 'saved_search_hit_limit', 'saved_search_passage_chars', 'error_preview_chars', 'processing_warning_limit', 'processing_log_chars', 'coverage_preview', 'index_chunk_lines'),
                           'models': ('request_timeout_seconds', 'format_retries'),
                           'chat': ('max_event_hops', 'prompt_history_limit', 'prompt_content_limit_chars', 'saved_prompt_name_limit_chars', 'message_limit_chars', 'member_event_limit_chars', 'case_name_max_chars'),
                           'onboarding': ('document_description_limit_chars',)}.items():
        for name in names:
            if type(data[section][name]) is not int or data[section][name] < 1:
                raise RuntimeError(f'TDW configuration {section}.{name} must be a positive integer.')
    overrides = data['sa']['action_timeout_seconds_by_action']
    if not isinstance(overrides, dict) or any(not isinstance(name, str) or not name or
            (value is not None and (type(value) is not int or value < 1)) for name, value in overrides.items()):
        raise RuntimeError('TDW configuration sa.action_timeout_seconds_by_action must map action names to positive seconds or null.')
    for name, value in data['theme'].items():
        if not isinstance(value, str) or len(value) != 7 or value[0] != '#':
            raise RuntimeError(f'TDW theme {name} must be a hex color.')
        try: int(value[1:], 16)
        except ValueError as exc: raise RuntimeError(f'TDW theme {name} must be a hex color.') from exc
    for section, names in {'models': ('ollama_url', 'member_diagnostic_log_name'), 'sa': ('document_url_prefix', 'transfer_dir', 'index_fallback_glob', 'excluded_filename', 'processing_log_name'),
                           'onboarding': ('case_question', 'document_question'),
                           'chat': ('human_speaker', 'sa_speaker', 'system_speaker', 'workbench_speaker', 'hidden_legacy_notice', 'context_truncated_notice')}.items():
        for name in names:
            if not isinstance(data[section][name], str) or not data[section][name]:
                raise RuntimeError(f'TDW configuration {section}.{name} must be a nonempty string.')
    for name in required['paths']:
        if not isinstance(data['paths'][name], str) or not data['paths'][name]:
            raise RuntimeError(f'TDW configuration paths.{name} must be a path string.')
    for section, name in (('sa','processing_stages'),('uploads','extensions'),
                          ('sa','processing_warning_log_names'),('sa','processing_warning_markers'),
                          ('chat','excluded_legacy_speakers'),('chat','excluded_context_kinds'),('chat','hidden_legacy_actions')):
        value = data[section][name]
        if not isinstance(value, list) or not all(isinstance(item, str) and item for item in value):
            raise RuntimeError(f'TDW configuration {section}.{name} must be a string list.')
    if not data['sa']['processing_stages'] or not data['uploads']['extensions']:
        raise RuntimeError('TDW needs processing stages and upload extensions.')
    if type(data['uploads']['batch_limit']) is not int or data['uploads']['batch_limit'] < 1:
        raise RuntimeError('TDW configuration uploads.batch_limit must be a positive integer.')
    for name in required['dashboard']:
        if name in {'action_prompt_preview_chars','message_prompt_preview_chars'}:
            if type(data['dashboard'][name]) is not int or data['dashboard'][name] < 1:
                raise RuntimeError(f'TDW configuration dashboard.{name} must be a positive integer.')
        elif not isinstance(data['dashboard'][name],str) or not data['dashboard'][name]:
            raise RuntimeError(f'TDW configuration dashboard.{name} must be a nonempty string.')
    for name in required['review_queue'][:2]:
        if type(data['review_queue'][name]) is not int or data['review_queue'][name] < 1:
            raise RuntimeError(f'TDW configuration review_queue.{name} must be a positive integer.')
    if not isinstance(data['review_queue']['feed_notice'],str) or not data['review_queue']['feed_notice']:
        raise RuntimeError('TDW configuration review_queue.feed_notice must be a nonempty string.')
    challenge=data['challenges']['first']
    if not isinstance(challenge,dict) or any(not isinstance(challenge.get(key),str) or not challenge[key] for key in ('title','text')):
        raise RuntimeError('TDW configuration challenges.first needs title and text.')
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
    if type(data['debug']['enabled']) is not bool:
        raise RuntimeError('TDW configuration debug.enabled must be a boolean.')
    for name in ('delete_confirmation', 'remove_turn_confirmation', 'remove_turn_final_question', 'trace_directory', 'trace_filename_template', 'trace_timestamp_format', 'container_log_directory', 'container_log_filename_template', 'container_log_timestamp_format'):
        if not isinstance(data['debug'][name], str) or not data['debug'][name]:
            raise RuntimeError(f'TDW configuration debug.{name} must be a nonempty string.')
    if set(re.findall(r'{([^{}]+)}', data['debug']['trace_filename_template'])) != {'case', 'started'}:
        raise RuntimeError('TDW debug.trace_filename_template must contain {case} and {started}.')
    if set(re.findall(r'{([^{}]+)}', data['debug']['container_log_filename_template'])) != {'started'}:
        raise RuntimeError('TDW debug.container_log_filename_template must contain {started}.')
    embeddable = data['prompts']['embeddable']
    if (not isinstance(embeddable, dict) or not embeddable or
        any(not isinstance(name, str) or not name or
            not isinstance(location, str) or not location
            for name, location in embeddable.items())):
        raise RuntimeError('TDW configuration prompts.embeddable must map prompt names to paths.')
    return data


CONFIG = load()


def path(key):
    value = Path(CONFIG['paths'][key])
    return value if value.is_absolute() else ROOT / value
