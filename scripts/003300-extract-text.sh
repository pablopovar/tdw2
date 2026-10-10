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
MANIFEST_PATH="${TEXT_DIR}/manifest.tsv"

if [ ! -d "$BASE_DIR" ]; then
  echo "ERROR: case does not exist: ${BASE_DIR}"
  exit 1
fi

if [ ! -d "$NORMALIZATION_DIR" ]; then
  echo "ERROR: normalization folder does not exist: ${NORMALIZATION_DIR}"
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

while IFS= read -r -d '' SOURCE_FILE; do
  FOUND_COUNT=$((FOUND_COUNT + 1))

  RELATIVE_PATH="${SOURCE_FILE#${NORMALIZATION_DIR}/}"
  RELATIVE_DIR="$(dirname "$RELATIVE_PATH")"
  BASENAME="$(basename "$SOURCE_FILE")"
  NAME="${BASENAME%.*}"
  EXTENSION="${BASENAME##*.}"
  EXTENSION_LOWER="$(printf '%s' "$EXTENSION" | tr '[:upper:]' '[:lower:]')"

  if [ "$RELATIVE_DIR" = "." ]; then
    TARGET_SUBDIR="$TEXT_DIR"
  else
    TARGET_SUBDIR="${TEXT_DIR}/${RELATIVE_DIR}"
  fi

  mkdir -p "$TARGET_SUBDIR"

  {
    echo "-----"
    echo "Normalized file: ${SOURCE_FILE}"
    echo "Relative path: ${RELATIVE_PATH}"
    echo "Detected extension: ${EXTENSION_LOWER}"
  } | tee -a "$LOG_PATH"

  case "$EXTENSION_LOWER" in
    pdf)
      PDF_COUNT=$((PDF_COUNT + 1))
      TXT_PATH="${TARGET_SUBDIR}/${NAME}.txt"

      if [ -e "$TXT_PATH" ]; then
        echo "SKIP existing text: ${TXT_PATH}" | tee -a "$LOG_PATH"
        SKIPPED_COUNT=$((SKIPPED_COUNT + 1))
      else
        pdftotext -layout "$SOURCE_FILE" "$TXT_PATH"
        echo "TEXT DONE: ${TXT_PATH}" | tee -a "$LOG_PATH"
      fi
      ;;

    txt|md)
      TEXT_COUNT=$((TEXT_COUNT + 1))
      TXT_PATH="${TARGET_SUBDIR}/${NAME}.txt"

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
    "$RELATIVE_PATH" \
    "$BASENAME" \
    "$EXTENSION_LOWER" \
    "${TXT_PATH#${BASE_DIR}/}" \
    "$(basename "$TXT_PATH")" \
    "$TEXT_BYTES" \
    "$LINE_COUNT" \
    >> "$MANIFEST_TMP"

done < <(
  find "$NORMALIZATION_DIR" -type f \
    ! -name "README.txt" \
    ! -name "manifest.tsv" \
    ! -name ".DS_Store" \
    ! -name "Thumbs.db" \
    ! -name "~$*" \
    ! -name "*.tmp" \
    ! -name "*.bak" \
    -print0
)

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
  echo "Extracted text files total: $(find "$TEXT_DIR" -type f -name "*.txt" ! -name "README.txt" | wc -l)"
  echo "003300-extract-text finished: $(date -Is)"
  echo "-----"
} | tee -a "$LOG_PATH"
