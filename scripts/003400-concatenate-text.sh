#!/usr/bin/env bash
set -euo pipefail

if [ "$#" -ne 1 ]; then
  echo "Usage: $0 Case_Name"
  exit 1
fi

CASE_NAME="$1"

BASE_DIR="${TDW_CASES_DIR:?SA case root is required}/${CASE_NAME}"
SOURCE_DIR="${BASE_DIR}/${TDW_CASE_EXTRACTED:?SA path is required}"
TARGET_DIR="${BASE_DIR}/${TDW_CASE_TEXT:?SA path is required}"
DEBUG_DIR="${BASE_DIR}/${TDW_CASE_DEBUG:?SA path is required}"
LOG_PATH="${DEBUG_DIR}/003400-concatenate-text.log"

if [ ! -d "$BASE_DIR" ]; then
  echo "ERROR: case does not exist: ${BASE_DIR}"
  exit 1
fi

if [ ! -d "$SOURCE_DIR" ]; then
  echo "ERROR: extracted-text folder does not exist: ${SOURCE_DIR}"
  exit 1
fi

mkdir -p "$DEBUG_DIR"

{
  echo "-----"
  echo "003400-concatenate-text started: $(date -Is)"
  echo "Case: ${CASE_NAME}"
  echo "Source: ${SOURCE_DIR}"
  echo "Target: ${TARGET_DIR}"
  echo
} | tee -a "$LOG_PATH"

WORK_DIR="$(mktemp -d)"
BUILD_DIR="${TARGET_DIR}.tmp.$$"

cleanup() {
  rm -rf "$WORK_DIR" "$BUILD_DIR"
}
trap cleanup EXIT

mkdir -p "$BUILD_DIR"

PAGE_LIST="${WORK_DIR}/pages.tsv"
DOCUMENT_LIST="${WORK_DIR}/documents.txt"

: > "$PAGE_LIST"
: > "$DOCUMENT_LIST"

SOURCE_TEXT_COUNT=0
STANDALONE_COUNT=0
EMPTY_STANDALONE_COUNT=0

while IFS= read -r -d '' SOURCE_FILE; do
  SOURCE_TEXT_COUNT=$((SOURCE_TEXT_COUNT + 1))

  RELATIVE_PATH="${SOURCE_FILE#${SOURCE_DIR}/}"
  RELATIVE_DIR="$(dirname "$RELATIVE_PATH")"
  BASENAME="$(basename "$SOURCE_FILE")"

  if [[ "$BASENAME" =~ ^(.+)__page-([0-9]+)\.txt$ ]]; then
    DOCUMENT_NAME="${BASH_REMATCH[1]}"
    PAGE_NUMBER="${BASH_REMATCH[2]}"

    if [ "$RELATIVE_DIR" = "." ]; then
      DOCUMENT_KEY="$DOCUMENT_NAME"
    else
      DOCUMENT_KEY="${RELATIVE_DIR}/${DOCUMENT_NAME}"
    fi

    printf '%s\t%010d\t%s\n' \
      "$DOCUMENT_KEY" \
      "$((10#$PAGE_NUMBER))" \
      "$SOURCE_FILE" >> "$PAGE_LIST"

    printf '%s\n' "$DOCUMENT_KEY" >> "$DOCUMENT_LIST"
    continue
  fi

  TARGET_PATH="${BUILD_DIR}/${RELATIVE_PATH}"
  mkdir -p "$(dirname "$TARGET_PATH")"

  if [ -e "$TARGET_PATH" ]; then
    echo "ERROR: duplicate standalone output path: ${RELATIVE_PATH}" | tee -a "$LOG_PATH"
    exit 1
  fi

  cp -p "$SOURCE_FILE" "$TARGET_PATH"
  STANDALONE_COUNT=$((STANDALONE_COUNT + 1))

  if [ ! -s "$SOURCE_FILE" ]; then
    EMPTY_STANDALONE_COUNT=$((EMPTY_STANDALONE_COUNT + 1))
    echo "WARNING: passed through empty standalone text: ${SOURCE_FILE}" | tee -a "$LOG_PATH"
  else
    echo "PASSED THROUGH: ${SOURCE_FILE} -> ${TARGET_DIR}/${RELATIVE_PATH}" | tee -a "$LOG_PATH"
  fi

done < <(
  find "$SOURCE_DIR" -type f -iname '*.txt' \
    ! -name 'README.txt' \
    -print0
)

sort -u "$DOCUMENT_LIST" -o "$DOCUMENT_LIST"

DOCUMENT_COUNT=0
PAGE_COUNT=0

while IFS= read -r DOCUMENT_KEY; do
  [ -n "$DOCUMENT_KEY" ] || continue

  TARGET_PATH="${BUILD_DIR}/${DOCUMENT_KEY}.txt"
  mkdir -p "$(dirname "$TARGET_PATH")"

  if [ -e "$TARGET_PATH" ]; then
    echo "ERROR: page-concatenation output collides with standalone text:" | tee -a "$LOG_PATH"
    echo "Output: ${DOCUMENT_KEY}.txt" | tee -a "$LOG_PATH"
    exit 1
  fi

  : > "$TARGET_PATH"

  while IFS=$'\t' read -r _ PAGE_NUMBER SOURCE_FILE; do
    cat "$SOURCE_FILE" >> "$TARGET_PATH"
    printf '\n' >> "$TARGET_PATH"
    PAGE_COUNT=$((PAGE_COUNT + 1))
  done < <(
    awk -F '\t' -v key="$DOCUMENT_KEY" '$1 == key' "$PAGE_LIST" \
      | sort -t $'\t' -k2,2n
  )

  DOCUMENT_COUNT=$((DOCUMENT_COUNT + 1))
  echo "CONCATENATED: ${DOCUMENT_KEY} -> ${TARGET_DIR}/${DOCUMENT_KEY}.txt" \
    | tee -a "$LOG_PATH"
done < "$DOCUMENT_LIST"

OUTPUT_COUNT="$(
  find "$BUILD_DIR" -type f -iname '*.txt' | wc -l
)"
EXPECTED_OUTPUT_COUNT=$((DOCUMENT_COUNT + STANDALONE_COUNT))

if [ "$OUTPUT_COUNT" -ne "$EXPECTED_OUTPUT_COUNT" ]; then
  echo "ERROR: output count does not match expected count." | tee -a "$LOG_PATH"
  echo "Concatenated documents: ${DOCUMENT_COUNT}" | tee -a "$LOG_PATH"
  echo "Standalone documents: ${STANDALONE_COUNT}" | tee -a "$LOG_PATH"
  echo "Expected outputs: ${EXPECTED_OUTPUT_COUNT}" | tee -a "$LOG_PATH"
  echo "Actual outputs: ${OUTPUT_COUNT}" | tee -a "$LOG_PATH"
  exit 1
fi

if [ "$SOURCE_TEXT_COUNT" -gt 0 ] && [ "$OUTPUT_COUNT" -eq 0 ]; then
  echo "ERROR: source text exists but no output documents were produced." | tee -a "$LOG_PATH"
  exit 1
fi

rm -rf "$TARGET_DIR"
mv "$BUILD_DIR" "$TARGET_DIR"
trap - EXIT
rm -rf "$WORK_DIR"

{
  echo
  echo "Source text files found: ${SOURCE_TEXT_COUNT}"
  echo "Standalone text files passed through: ${STANDALONE_COUNT}"
  echo "Empty standalone text files: ${EMPTY_STANDALONE_COUNT}"
  echo "Documents concatenated from pages: ${DOCUMENT_COUNT}"
  echo "Page text files concatenated: ${PAGE_COUNT}"
  echo "Text files in target: ${OUTPUT_COUNT}"
  echo "003400-concatenate-text finished: $(date -Is)"
  echo "-----"
} | tee -a "$LOG_PATH"
