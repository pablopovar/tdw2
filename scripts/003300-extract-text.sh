#!/usr/bin/env bash
set -euo pipefail

if [ "$#" -ne 1 ]; then
  echo "Usage: $0 Case_Name"
  exit 1
fi

CASE_NAME="$1"

BASE_DIR="${TDW_CASES_DIR:?SA case root is required}/${CASE_NAME}"
NORMALIZATION_DIR="${BASE_DIR}/${TDW_CASE_NORMALIZATION:?SA path is required}"
TEXT_DIR="${BASE_DIR}/${TDW_CASE_EXTRACTED:?SA path is required}"
DEBUG_DIR="${BASE_DIR}/${TDW_CASE_DEBUG:?SA path is required}"
LOG_PATH="${DEBUG_DIR}/003300-extract-text.log"
BATCH_SIZE="${TDW_PROCESSING_BATCH_SIZE:-10}"
DOCUMENT_TIMEOUT="${TDW_PROCESSING_DOCUMENT_TIMEOUT_SECONDS:-600}"
MANIFEST_PATH="${TEXT_DIR}/manifest.tsv"
DOCUMENT_TIMING_LOG="${DEBUG_DIR}/processing-documents.tsv"

if [ ! -d "$BASE_DIR" ]; then
  echo "ERROR: case does not exist: ${BASE_DIR}"
  exit 1
fi

if [ ! -d "$NORMALIZATION_DIR" ]; then
  echo "ERROR: normalization folder does not exist: ${NORMALIZATION_DIR}"
  exit 1
fi

if ! command -v timeout >/dev/null 2>&1; then
  echo "ERROR: timeout is required but was not found."
  exit 1
fi

if ! command -v pdftotext >/dev/null 2>&1; then
  echo "ERROR: pdftotext is required but was not found."
  exit 1
fi

mkdir -p "$TEXT_DIR" "$DEBUG_DIR"

MANIFEST_TMP="$(mktemp "${DEBUG_DIR}/003300-manifest.XXXXXX")"
cleanup() {
  rm -f "$MANIFEST_TMP"
}
trap cleanup EXIT

printf 'normalized_relative_path\tnormalized_file\tartifact_type\ttext_relative_path\ttext_file\ttext_bytes\tline_count\n' > "$MANIFEST_TMP"

{
  echo "-----"
  echo "003300-extract-text started: $(date -Is)"
  echo "Case: ${CASE_NAME}"
  echo "Normalization: ${NORMALIZATION_DIR}"
  echo "Text extracted: ${TEXT_DIR}"
  echo "Manifest: ${MANIFEST_PATH}"
  echo
} | tee -a "$LOG_PATH"

FOUND_COUNT=0
PDF_COUNT=0
TEXT_COUNT=0
COPIED_COUNT=0
EMPTY_COUNT=0
SKIPPED_COUNT=0
UNSUPPORTED_COUNT=0
DOCUMENT_FAILURE_COUNT=0

mapfile -d '' -t NORMALIZED_FILES < <(find "$NORMALIZATION_DIR" -type f ! -name "README.txt" ! -name "manifest.tsv" ! -name ".DS_Store" ! -name "Thumbs.db" ! -name "~$*" ! -name "*.tmp" ! -name "*.bak" -print0 | sort -z)
TOTAL_NORMALIZED_FILES="${#NORMALIZED_FILES[@]}"
TOTAL_DOCUMENTS=0
if [ "$TOTAL_NORMALIZED_FILES" -gt 0 ]; then
  TOTAL_DOCUMENTS="$({
    for ITEM in "${NORMALIZED_FILES[@]}"; do
      REL="${ITEM#${NORMALIZATION_DIR}/}"
      BASE="$(basename "$REL")"
      DIR="$(dirname "$REL")"
      STEM="${BASE%.*}"
      if [[ "$BASE" =~ ^(.+)__page-[0-9]+\.[^.]+$ ]]; then STEM="${BASH_REMATCH[1]}"; fi
      if [ "$DIR" = "." ]; then echo "$STEM"; else echo "${DIR}/${STEM}"; fi
    done
  } | sort -u | wc -l | tr -d ' ')"
fi
CURRENT_DOCUMENT_KEY=''
CURRENT_DOCUMENT_BASE=''
CURRENT_DOCUMENT_DIR=''
DOCUMENT_STAGE_STARTED=0
DOCUMENT_UPSTREAM_SECONDS=0
DOCUMENT_FAILED=0
DOCUMENT_COUNT=0
BATCH_NUMBER=0

finish_document() {
  [ -n "$CURRENT_DOCUMENT_KEY" ] || return 0
  elapsed=$((DOCUMENT_UPSTREAM_SECONDS + $(date +%s) - DOCUMENT_STAGE_STARTED))
  if [ "$DOCUMENT_FAILED" -eq 0 ]; then
    echo "DOCUMENT FINISHED: $(date -Is) | elapsed=${elapsed}s | ${CURRENT_DOCUMENT_KEY}" | tee -a "$LOG_PATH"
  else
    find "$CURRENT_DOCUMENT_DIR" -maxdepth 1 -type f -name "${CURRENT_DOCUMENT_BASE}__page-*.txt" -delete
    echo "DOCUMENT INCOMPLETE: $(date -Is) | elapsed=${elapsed}s | excluded from extracted text | ${CURRENT_DOCUMENT_KEY}" | tee -a "$LOG_PATH"
  fi
  if [ $((DOCUMENT_COUNT % BATCH_SIZE)) -eq 0 ] || [ "$FOUND_COUNT" -eq "$TOTAL_NORMALIZED_FILES" ]; then
    echo "BATCH ${BATCH_NUMBER} finished: $(date -Is) | documents=${DOCUMENT_COUNT}" | tee -a "$LOG_PATH"
  fi
  return 0
}

for SOURCE_FILE in "${NORMALIZED_FILES[@]}"; do
  FOUND_COUNT=$((FOUND_COUNT + 1))
  RELATIVE_PATH="${SOURCE_FILE#${NORMALIZATION_DIR}/}"
  RELATIVE_DIR="$(dirname "$RELATIVE_PATH")"
  BASENAME="$(basename "$SOURCE_FILE")"
  NAME="${BASENAME%.*}"
  EXTENSION="${BASENAME##*.}"
  EXTENSION_LOWER="$(printf '%s' "$EXTENSION" | tr '[:upper:]' '[:lower:]')"
  if [[ "$BASENAME" =~ ^(.+)__page-[0-9]+\.[^.]+$ ]]; then
    DOCUMENT_BASE="${BASH_REMATCH[1]}"
  else
    DOCUMENT_BASE="$NAME"
  fi
  if [ "$RELATIVE_DIR" = "." ]; then DOCUMENT_KEY="$DOCUMENT_BASE"; else DOCUMENT_KEY="${RELATIVE_DIR}/${DOCUMENT_BASE}"; fi

  if [ "$DOCUMENT_KEY" != "$CURRENT_DOCUMENT_KEY" ]; then
    finish_document
    CURRENT_DOCUMENT_KEY="$DOCUMENT_KEY"
    CURRENT_DOCUMENT_BASE="$DOCUMENT_BASE"
    DOCUMENT_STAGE_STARTED=$(date +%s)
    DOCUMENT_UPSTREAM_SECONDS=0
    if [ -f "$DOCUMENT_TIMING_LOG" ]; then
      TIMING_SPENT=$(awk -F '\t' -v key="$DOCUMENT_KEY" '$1 == key {value=$2} END {print value}' "$DOCUMENT_TIMING_LOG")
      if [[ "$TIMING_SPENT" =~ ^[0-9]+$ ]]; then DOCUMENT_UPSTREAM_SECONDS="$TIMING_SPENT"; fi
    fi
    DOCUMENT_FAILED=0
    if [ "$RELATIVE_DIR" = "." ]; then CURRENT_DOCUMENT_DIR="$TEXT_DIR"; else CURRENT_DOCUMENT_DIR="${TEXT_DIR}/${RELATIVE_DIR}"; fi
    DOCUMENT_COUNT=$((DOCUMENT_COUNT + 1))
    BATCH_NUMBER=$(((DOCUMENT_COUNT - 1) / BATCH_SIZE + 1))
    if [ $(((DOCUMENT_COUNT - 1) % BATCH_SIZE)) -eq 0 ]; then
      BATCH_END=$((DOCUMENT_COUNT + BATCH_SIZE - 1))
      [ "$BATCH_END" -le "$TOTAL_DOCUMENTS" ] || BATCH_END="$TOTAL_DOCUMENTS"
      echo "BATCH ${BATCH_NUMBER} started: $(date -Is) | documents ${DOCUMENT_COUNT}-${BATCH_END} of ${TOTAL_DOCUMENTS}" | tee -a "$LOG_PATH"
    fi
    echo "DOCUMENT STARTED: $(date -Is) | ${DOCUMENT_KEY}" | tee -a "$LOG_PATH"
  fi
  [ "$DOCUMENT_FAILED" -eq 0 ] || continue

  if [ "$RELATIVE_DIR" = "." ]; then TARGET_SUBDIR="$TEXT_DIR"; else TARGET_SUBDIR="${TEXT_DIR}/${RELATIVE_DIR}"; fi
  mkdir -p "$TARGET_SUBDIR"
  TXT_PATH="${TARGET_SUBDIR}/${NAME}.txt"

  {
    echo "Normalized file: ${SOURCE_FILE}"
    echo "Relative path: ${RELATIVE_PATH}"
    echo "Detected extension: ${EXTENSION_LOWER}"
  } | tee -a "$LOG_PATH"

  case "$EXTENSION_LOWER" in
    pdf)
      PDF_COUNT=$((PDF_COUNT + 1))
      if [ -e "$TXT_PATH" ]; then
        echo "SKIP existing text: ${TXT_PATH}" | tee -a "$LOG_PATH"
        SKIPPED_COUNT=$((SKIPPED_COUNT + 1))
      else
        REMAINING=$((DOCUMENT_TIMEOUT - DOCUMENT_UPSTREAM_SECONDS - ($(date +%s) - DOCUMENT_STAGE_STARTED)))
        if [ "$REMAINING" -le 0 ]; then
          DOCUMENT_FAILED=1
          DOCUMENT_FAILURE_COUNT=$((DOCUMENT_FAILURE_COUNT + 1))
          echo "DOCUMENT TIMED OUT: $(date -Is) | stage=text-extraction | limit=${DOCUMENT_TIMEOUT}s | ${DOCUMENT_KEY}" | tee -a "$LOG_PATH"
          continue
        fi
        if timeout --signal=TERM --kill-after=10 "${REMAINING}s" pdftotext -layout "$SOURCE_FILE" "$TXT_PATH"; then
          echo "TEXT DONE: ${TXT_PATH}" | tee -a "$LOG_PATH"
        else
          EXTRACT_RC=$?
          DOCUMENT_FAILED=1
          DOCUMENT_FAILURE_COUNT=$((DOCUMENT_FAILURE_COUNT + 1))
          if [ "$EXTRACT_RC" -eq 124 ] || [ "$EXTRACT_RC" -eq 137 ]; then
            echo "DOCUMENT TIMED OUT: $(date -Is) | stage=text-extraction | limit=${DOCUMENT_TIMEOUT}s | ${DOCUMENT_KEY}" | tee -a "$LOG_PATH"
          else
            echo "DOCUMENT FAILED: $(date -Is) | stage=text-extraction | exit=${EXTRACT_RC} | ${DOCUMENT_KEY}" | tee -a "$LOG_PATH"
          fi
          rm -f "$TXT_PATH"
          continue
        fi
      fi
      ;;
    txt|md)
      TEXT_COUNT=$((TEXT_COUNT + 1))
      if [ -e "$TXT_PATH" ]; then
        if cmp -s "$SOURCE_FILE" "$TXT_PATH"; then
          echo "SKIP existing identical text: ${TXT_PATH}" | tee -a "$LOG_PATH"
          SKIPPED_COUNT=$((SKIPPED_COUNT + 1))
        else
          echo "ERROR: text target already exists but differs: ${TXT_PATH}" | tee -a "$LOG_PATH"
          exit 1
        fi
      else
        cp -p "$SOURCE_FILE" "$TXT_PATH"
        COPIED_COUNT=$((COPIED_COUNT + 1))
        echo "COPIED TEXT: ${SOURCE_FILE} -> ${TXT_PATH}" | tee -a "$LOG_PATH"
      fi
      ;;
    *)
      UNSUPPORTED_COUNT=$((UNSUPPORTED_COUNT + 1))
      echo "UNSUPPORTED, skipping text extraction: ${SOURCE_FILE}" | tee -a "$LOG_PATH"
      continue
      ;;
  esac

  TEXT_BYTES="$(wc -c < "$TXT_PATH" | tr -d ' ')"
  LINE_COUNT="$(wc -l < "$TXT_PATH" | tr -d ' ')"
  if [ "$TEXT_BYTES" -eq 0 ]; then
    EMPTY_COUNT=$((EMPTY_COUNT + 1))
    echo "WARNING: empty extracted text: ${TXT_PATH}" | tee -a "$LOG_PATH"
  fi
  printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\n' \
    "$RELATIVE_PATH" "$BASENAME" "$EXTENSION_LOWER" "${TXT_PATH#${BASE_DIR}/}" \
    "$(basename "$TXT_PATH")" "$TEXT_BYTES" "$LINE_COUNT" >> "$MANIFEST_TMP"
done
finish_document

mv "$MANIFEST_TMP" "$MANIFEST_PATH"
trap - EXIT

{
  echo
  echo "Normalized files found: ${FOUND_COUNT}"
  echo "PDF files processed: ${PDF_COUNT}"
  echo "Text/Markdown files copied: ${TEXT_COUNT}"
  echo "Text copies created: ${COPIED_COUNT}"
  echo "Skipped existing: ${SKIPPED_COUNT}"
  echo "Empty text outputs: ${EMPTY_COUNT}"
  echo "Unsupported skipped: ${UNSUPPORTED_COUNT}"
  echo "Documents failed or timed out: ${DOCUMENT_FAILURE_COUNT}"
  echo "Extracted text files total: $(find "$TEXT_DIR" -type f -name "*.txt" ! -name "README.txt" | wc -l)"
  echo "003300-extract-text finished: $(date -Is)"
  echo "-----"
} | tee -a "$LOG_PATH"
