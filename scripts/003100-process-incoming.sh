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

if [ ! -d "$BASE_DIR" ]; then
  echo "ERROR: case does not exist: ${BASE_DIR}"
  exit 1
fi

if [ ! -d "$UPLOADED_DIR" ]; then
  echo "ERROR: uploaded records folder does not exist: ${UPLOADED_DIR}"
  exit 1
fi

mkdir -p "$INCOMING_DIR" "$DEBUG_DIR"

{
  echo "-----"
  echo "003100-process-incoming started: $(date -Is)"
  echo "Case: ${CASE_NAME}"
  echo "Uploaded records: ${UPLOADED_DIR}"
  echo "Incoming working copies: ${INCOMING_DIR}"
  echo
} | tee -a "$LOG_PATH"

FOUND_COUNT=0
COPIED_COUNT=0
SKIPPED_COUNT=0

while IFS= read -r -d '' SOURCE_FILE; do
  FOUND_COUNT=$((FOUND_COUNT + 1))

  RELATIVE_PATH="${SOURCE_FILE#${UPLOADED_DIR}/}"
  TARGET_PATH="${INCOMING_DIR}/${RELATIVE_PATH}"
  TARGET_DIR="$(dirname "$TARGET_PATH")"

  mkdir -p "$TARGET_DIR"

  if [ -e "$TARGET_PATH" ]; then
    if cmp -s "$SOURCE_FILE" "$TARGET_PATH"; then
      echo "SKIP existing identical copy: ${TARGET_PATH}" | tee -a "$LOG_PATH"
      SKIPPED_COUNT=$((SKIPPED_COUNT + 1))
      continue
    fi

    echo "ERROR: incoming target already exists but differs from uploaded record:" | tee -a "$LOG_PATH"
    echo "Uploaded: ${SOURCE_FILE}" | tee -a "$LOG_PATH"
    echo "Incoming: ${TARGET_PATH}" | tee -a "$LOG_PATH"
    exit 1
  fi

  cp -p "$SOURCE_FILE" "$TARGET_PATH"

  echo "COPIED: ${SOURCE_FILE} -> ${TARGET_PATH}" | tee -a "$LOG_PATH"
  COPIED_COUNT=$((COPIED_COUNT + 1))

done < <(
  find "$UPLOADED_DIR" -type f \
    ! -name "README.txt" \
    ! -name ".DS_Store" \
    ! -name "Thumbs.db" \
    ! -name "~$*" \
    ! -name "*.tmp" \
    ! -name "*.bak" \
    -print0
)

{
  echo
  echo "Uploaded records found: ${FOUND_COUNT}"
  echo "Copied to incoming: ${COPIED_COUNT}"
  echo "Skipped existing identical: ${SKIPPED_COUNT}"
  echo "Incoming files total: $(find "$INCOMING_DIR" -type f ! -name "README.txt" | wc -l)"
  echo "003100-process-incoming finished: $(date -Is)"
  echo "-----"
} | tee -a "$LOG_PATH"
