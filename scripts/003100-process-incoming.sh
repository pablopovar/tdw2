#!/usr/bin/env bash
set -euo pipefail

if [ "$#" -ne 1 ]; then
  echo "Usage: $0 Case_Name"
  exit 1
fi

CASE_NAME="$1"

BASE_DIR="${TDW_CASES_DIR:?SA case root is required}/${CASE_NAME}"
UPLOADED_DIR="${BASE_DIR}/${TDW_CASE_UPLOADS:?SA path is required}"
INCOMING_DIR="${BASE_DIR}/${TDW_CASE_INCOMING:?SA path is required}"
DEBUG_DIR="${BASE_DIR}/${TDW_CASE_DEBUG:?SA path is required}"
LOG_PATH="${DEBUG_DIR}/003100-process-incoming.log"
DOCUMENT_TIMEOUT="${TDW_PROCESSING_DOCUMENT_TIMEOUT_SECONDS:-600}"
BATCH_SIZE="${TDW_PROCESSING_BATCH_SIZE:-10}"
DOCUMENT_TIMING_LOG="${DEBUG_DIR}/processing-documents.tsv"

if [ ! -d "$BASE_DIR" ]; then
  echo "ERROR: case does not exist: ${BASE_DIR}"
  exit 1
fi

if [ ! -d "$UPLOADED_DIR" ]; then
  echo "ERROR: uploaded records folder does not exist: ${UPLOADED_DIR}"
  exit 1
fi

mkdir -p "$INCOMING_DIR" "$DEBUG_DIR"
if ! command -v timeout >/dev/null 2>&1; then echo "ERROR: timeout is required but was not found."; exit 1; fi

{
  echo "-----"
  echo "003100-process-incoming started: $(date -Is)"
  echo "Case: ${CASE_NAME}"
  echo "Uploaded records: ${UPLOADED_DIR}"
  echo "Incoming working copies: ${INCOMING_DIR}"
  echo
} | tee -a "$LOG_PATH"

mapfile -d '' -t SOURCE_FILES < <(find "$UPLOADED_DIR" -type f ! -name "README.txt" ! -name ".DS_Store" ! -name "Thumbs.db" ! -name "~$*" ! -name "*.tmp" ! -name "*.bak" -print0 | sort -z)
TOTAL_DOCUMENTS="${#SOURCE_FILES[@]}"
: > "$DOCUMENT_TIMING_LOG"
FOUND_COUNT=0
COPIED_COUNT=0
SKIPPED_COUNT=0
DOCUMENT_FAILURE_COUNT=0

for SOURCE_FILE in "${SOURCE_FILES[@]}"; do
  FOUND_COUNT=$((FOUND_COUNT + 1))
  BATCH_NUMBER=$(((FOUND_COUNT - 1) / BATCH_SIZE + 1))
  if [ $(((FOUND_COUNT - 1) % BATCH_SIZE)) -eq 0 ]; then
    BATCH_END=$((FOUND_COUNT + BATCH_SIZE - 1))
    [ "$BATCH_END" -le "$TOTAL_DOCUMENTS" ] || BATCH_END="$TOTAL_DOCUMENTS"
    echo "BATCH ${BATCH_NUMBER} started: $(date -Is) (${FOUND_COUNT}-${BATCH_END} of ${TOTAL_DOCUMENTS})" | tee -a "$LOG_PATH"
  fi
  DOCUMENT_STARTED=$(date +%s)
  RELATIVE_PATH="${SOURCE_FILE#${UPLOADED_DIR}/}"
  printf '%s\t%s\n' "$RELATIVE_PATH" "$DOCUMENT_STARTED" >> "$DOCUMENT_TIMING_LOG"
  echo "DOCUMENT STARTED: $(date -Is) | ${RELATIVE_PATH}" | tee -a "$LOG_PATH"

  TARGET_PATH="${INCOMING_DIR}/${RELATIVE_PATH}"
  mkdir -p "$(dirname "$TARGET_PATH")"
  if [ -e "$TARGET_PATH" ]; then
    if cmp -s "$SOURCE_FILE" "$TARGET_PATH"; then
      echo "SKIP existing identical copy: ${TARGET_PATH}" | tee -a "$LOG_PATH"
      SKIPPED_COUNT=$((SKIPPED_COUNT + 1))
    else
      echo "ERROR: incoming target already exists but differs from uploaded record:" | tee -a "$LOG_PATH"
      echo "Uploaded: ${SOURCE_FILE}" | tee -a "$LOG_PATH"
      echo "Incoming: ${TARGET_PATH}" | tee -a "$LOG_PATH"
      exit 1
    fi
  elif timeout --signal=TERM --kill-after=10 "${DOCUMENT_TIMEOUT}s" cp -p "$SOURCE_FILE" "$TARGET_PATH"; then
    echo "COPIED: ${SOURCE_FILE} -> ${TARGET_PATH}" | tee -a "$LOG_PATH"
    COPIED_COUNT=$((COPIED_COUNT + 1))
  else
    COPY_RC=$?
    rm -f "$TARGET_PATH"
    DOCUMENT_FAILURE_COUNT=$((DOCUMENT_FAILURE_COUNT + 1))
    if [ "$COPY_RC" -eq 124 ] || [ "$COPY_RC" -eq 137 ]; then
      echo "DOCUMENT TIMED OUT: $(date -Is) | stage=copy-incoming | limit=${DOCUMENT_TIMEOUT}s | file=${RELATIVE_PATH}" | tee -a "$LOG_PATH"
    else
      echo "DOCUMENT FAILED: $(date -Is) | stage=copy-incoming | exit=${COPY_RC} | file=${RELATIVE_PATH}" | tee -a "$LOG_PATH"
    fi
  fi
  DOCUMENT_FINISHED=$(date +%s)
  DOCUMENT_ELAPSED=$((DOCUMENT_FINISHED - DOCUMENT_STARTED))
  printf '%s\t%s\n' "$RELATIVE_PATH" "$DOCUMENT_ELAPSED" >> "$DOCUMENT_TIMING_LOG"
  echo "DOCUMENT FINISHED: $(date -Is) | elapsed=${DOCUMENT_ELAPSED}s | ${RELATIVE_PATH}" | tee -a "$LOG_PATH"
  if [ $((FOUND_COUNT % BATCH_SIZE)) -eq 0 ] || [ "$FOUND_COUNT" -eq "$TOTAL_DOCUMENTS" ]; then
    echo "BATCH ${BATCH_NUMBER} finished: $(date -Is) | documents=${FOUND_COUNT}" | tee -a "$LOG_PATH"
  fi
done

{
  echo
  echo "Uploaded records found: ${FOUND_COUNT}"
  echo "Copied to incoming: ${COPIED_COUNT}"
  echo "Skipped existing identical: ${SKIPPED_COUNT}"
  echo "Documents failed or timed out: ${DOCUMENT_FAILURE_COUNT}"
  echo "Document timing map: ${DOCUMENT_TIMING_LOG}"
  echo "Incoming files total: $(find "$INCOMING_DIR" -type f ! -name "README.txt" | wc -l)"
  echo "003100-process-incoming finished: $(date -Is)"
  echo "-----"
} | tee -a "$LOG_PATH"
