#!/usr/bin/env bash
set -euo pipefail

if [ "$#" -ne 1 ]; then
  echo "Usage: $0 Case_Name"
  exit 1
fi

CASE_NAME="$1"

BASE_DIR="${TDW_CASES_DIR:?SA case root is required}/${CASE_NAME}"
INCOMING_DIR="${BASE_DIR}/${TDW_CASE_INCOMING:?SA path is required}"
NORMALIZATION_DIR="${BASE_DIR}/${TDW_CASE_NORMALIZATION:?SA path is required}"
DEBUG_DIR="${BASE_DIR}/${TDW_CASE_DEBUG:?SA path is required}"
QUARANTINE_DIR="${DEBUG_DIR}/quarantine/broken-pdf"
LOG_PATH="${DEBUG_DIR}/003200-normalize-records.log"
BATCH_SIZE="${TDW_PROCESSING_BATCH_SIZE:-10}"
DOCUMENT_TIMEOUT="${TDW_PROCESSING_DOCUMENT_TIMEOUT_SECONDS:-600}"
PDF_INTEGRITY_LOG="${DEBUG_DIR}/003200-pdf-integrity.log"
DOCUMENT_TIMING_LOG="${DEBUG_DIR}/processing-documents.tsv"

if [ ! -d "$BASE_DIR" ]; then
  echo "ERROR: case does not exist: ${BASE_DIR}"
  exit 1
fi

if [ ! -d "$INCOMING_DIR" ]; then
  echo "ERROR: incoming folder does not exist: ${INCOMING_DIR}"
  exit 1
fi

if ! command -v timeout >/dev/null 2>&1; then
  echo "ERROR: timeout is required but was not found."
  exit 1
fi

if ! command -v qpdf >/dev/null 2>&1; then
  echo "ERROR: qpdf is required but was not found."
  exit 1
fi

mkdir -p "$NORMALIZATION_DIR" "$DEBUG_DIR" "$QUARANTINE_DIR"

normalize_name() {
  local input="$1"
  local output

  output="$(printf '%s' "$input" \
    | tr '[:upper:]' '[:lower:]' \
    | sed -E 's/[^a-z0-9]+/_/g' \
    | sed -E 's/_+/_/g' \
    | sed -E 's/^_//; s/_$//')"

  if [ -z "$output" ]; then
    output="document"
  fi

  printf '%s' "$output"
}

short_hash() {
  local file="$1"

  if command -v sha1sum >/dev/null 2>&1; then
    sha1sum "$file" | awk '{print substr($1,1,8)}'
  else
    shasum -a 1 "$file" | awk '{print substr($1,1,8)}'
  fi
}

unique_base_name() {
  local target_dir="$1"
  local base_name="$2"
  local ext="$3"
  local source_file="$4"
  local candidate="${base_name}"

  if compgen -G "${target_dir}/${candidate}__p*.pdf" >/dev/null 2>&1; then
    local hash
    hash="$(short_hash "$source_file")"
    candidate="${base_name}_${hash}"
  fi

  if [ -e "${target_dir}/${candidate}.${ext}" ]; then
    if cmp -s "$source_file" "${target_dir}/${candidate}.${ext}"; then
      printf '%s' "$candidate"
      return
    fi

    local hash
    hash="$(short_hash "$source_file")"
    candidate="${base_name}_${hash}"
  fi

  printf '%s' "$candidate"
}

{
  echo "-----"
  echo "003200-normalize-records started: $(date -Is)"
  echo "Case: ${CASE_NAME}"
  echo "Incoming: ${INCOMING_DIR}"
  echo "Normalization: ${NORMALIZATION_DIR}"
  echo
} | tee -a "$LOG_PATH"

touch "$DOCUMENT_TIMING_LOG"
mapfile -d '' -t SOURCE_FILES < <(find "$INCOMING_DIR" -type f ! -name "README.txt" ! -name ".DS_Store" ! -name "Thumbs.db" ! -name "~$*" ! -name "*.tmp" ! -name "*.bak" -print0 | sort -z)
TOTAL_DOCUMENTS="${#SOURCE_FILES[@]}"
FOUND_COUNT=0
DOCUMENT_FAILURE_COUNT=0
PDF_SPLIT_COUNT=0
COPIED_COUNT=0
UNSUPPORTED_COUNT=0
PDF_OK_COUNT=0
PDF_WARNING_COUNT=0
PDF_QUARANTINED_COUNT=0

for SOURCE_FILE in "${SOURCE_FILES[@]}"; do
  FOUND_COUNT=$((FOUND_COUNT + 1))
  BATCH_NUMBER=$(((FOUND_COUNT - 1) / BATCH_SIZE + 1))
  if [ $(((FOUND_COUNT - 1) % BATCH_SIZE)) -eq 0 ]; then
    BATCH_END=$((FOUND_COUNT + BATCH_SIZE - 1))
    [ "$BATCH_END" -le "$TOTAL_DOCUMENTS" ] || BATCH_END="$TOTAL_DOCUMENTS"
    echo "BATCH ${BATCH_NUMBER} started: $(date -Is) (${FOUND_COUNT}-${BATCH_END} of ${TOTAL_DOCUMENTS})" | tee -a "$LOG_PATH"
  fi
  DOCUMENT_STAGE_STARTED=$(date +%s)
  RELATIVE_PATH="${SOURCE_FILE#${INCOMING_DIR}/}"
  DOCUMENT_UPSTREAM_SECONDS=$(awk -F '\t' -v key="$RELATIVE_PATH" '$1 == key {value=$2} END {print value}' "$DOCUMENT_TIMING_LOG")
  [[ "$DOCUMENT_UPSTREAM_SECONDS" =~ ^[0-9]+$ ]] || DOCUMENT_UPSTREAM_SECONDS=0
  echo "DOCUMENT NORMALIZATION STARTED: $(date -Is) | ${RELATIVE_PATH}" | tee -a "$LOG_PATH"

  RELATIVE_DIR="$(dirname "$RELATIVE_PATH")"
  ORIGINAL_BASENAME="$(basename "$SOURCE_FILE")"
  ORIGINAL_NAME="${ORIGINAL_BASENAME%.*}"
  EXTENSION="${ORIGINAL_BASENAME##*.}"
  EXTENSION_LOWER="$(printf '%s' "$EXTENSION" | tr '[:upper:]' '[:lower:]')"

  SAFE_NAME="$(normalize_name "$ORIGINAL_NAME")"

  if [ "$RELATIVE_DIR" = "." ]; then
    TARGET_SUBDIR="$NORMALIZATION_DIR"
  else
    TARGET_SUBDIR="${NORMALIZATION_DIR}/$(normalize_name "$RELATIVE_DIR")"
  fi

  mkdir -p "$TARGET_SUBDIR"

  SAFE_NAME="$(unique_base_name "$TARGET_SUBDIR" "$SAFE_NAME" "$EXTENSION_LOWER" "$SOURCE_FILE")"
  DOCUMENT_KEY="${TARGET_SUBDIR#${NORMALIZATION_DIR}/}/${SAFE_NAME}"
  [ "$TARGET_SUBDIR" != "$NORMALIZATION_DIR" ] || DOCUMENT_KEY="$SAFE_NAME"
  {
    echo "-----"
    echo "Incoming file: ${SOURCE_FILE}"
    echo "Relative path: ${RELATIVE_PATH}"
    echo "Detected extension: ${EXTENSION_LOWER}"
    echo "Normalized base name: ${SAFE_NAME}"
  } | tee -a "$LOG_PATH"

  case "$EXTENSION_LOWER" in
    pdf)
      CHECK_OUTPUT="$(mktemp)"
      CHECK_REMAINING=$((DOCUMENT_TIMEOUT - DOCUMENT_UPSTREAM_SECONDS - ($(date +%s) - DOCUMENT_STAGE_STARTED)))
      if [ "$CHECK_REMAINING" -le 0 ]; then
        DOCUMENT_FAILURE_COUNT=$((DOCUMENT_FAILURE_COUNT + 1))
        echo "DOCUMENT TIMED OUT: $(date -Is) | stage=integrity-check | limit=${DOCUMENT_TIMEOUT}s | file=${SOURCE_FILE}" | tee -a "$LOG_PATH"
        rm -f "$CHECK_OUTPUT"
        DOCUMENT_FINISHED=$(date +%s)
        echo "DOCUMENT FINISHED: $(date -Is) | outcome=timed-out | elapsed=$((DOCUMENT_UPSTREAM_SECONDS + DOCUMENT_FINISHED - DOCUMENT_STAGE_STARTED))s | ${SOURCE_FILE#${INCOMING_DIR}/}" | tee -a "$LOG_PATH"
        if [ $((FOUND_COUNT % BATCH_SIZE)) -eq 0 ] || [ "$FOUND_COUNT" -eq "$TOTAL_DOCUMENTS" ]; then echo "BATCH ${BATCH_NUMBER} finished: $(date -Is) | documents=${FOUND_COUNT}" | tee -a "$LOG_PATH"; fi
        continue
      fi
      if timeout --signal=TERM --kill-after=10 "${CHECK_REMAINING}s" qpdf --check "$SOURCE_FILE" >"$CHECK_OUTPUT" 2>&1; then
        QPDF_CHECK_RC=0
      else
        QPDF_CHECK_RC=$?
      fi

      if [ "$QPDF_CHECK_RC" -eq 124 ] || [ "$QPDF_CHECK_RC" -eq 137 ]; then
        DOCUMENT_FAILURE_COUNT=$((DOCUMENT_FAILURE_COUNT + 1))
        echo "DOCUMENT TIMED OUT: $(date -Is) | stage=integrity-check | limit=${DOCUMENT_TIMEOUT}s | file=${SOURCE_FILE}" | tee -a "$LOG_PATH"
        rm -f "$CHECK_OUTPUT"
        DOCUMENT_FINISHED=$(date +%s)
        echo "DOCUMENT FINISHED: $(date -Is) | outcome=timed-out | elapsed=$((DOCUMENT_UPSTREAM_SECONDS + DOCUMENT_FINISHED - DOCUMENT_STAGE_STARTED))s | ${SOURCE_FILE#${INCOMING_DIR}/}" | tee -a "$LOG_PATH"
        if [ $((FOUND_COUNT % BATCH_SIZE)) -eq 0 ] || [ "$FOUND_COUNT" -eq "$TOTAL_DOCUMENTS" ]; then echo "BATCH ${BATCH_NUMBER} finished: $(date -Is) | documents=${FOUND_COUNT}" | tee -a "$LOG_PATH"; fi
        continue
      fi

      case "$QPDF_CHECK_RC" in
        0)
          PDF_OK_COUNT=$((PDF_OK_COUNT + 1))
          {
            echo "PDF INTEGRITY: OK"
            echo "File: ${SOURCE_FILE}"
            cat "$CHECK_OUTPUT"
            echo
          } | tee -a "$LOG_PATH" "$PDF_INTEGRITY_LOG"
          ;;

        3)
          PDF_WARNING_COUNT=$((PDF_WARNING_COUNT + 1))
          {
            echo "PDF INTEGRITY: WARNING — processing will continue"
            echo "File: ${SOURCE_FILE}"
            cat "$CHECK_OUTPUT"
            echo
          } | tee -a "$LOG_PATH" "$PDF_INTEGRITY_LOG"
          ;;

        *)
          PDF_QUARANTINED_COUNT=$((PDF_QUARANTINED_COUNT + 1))
          QUARANTINE_PATH="${QUARANTINE_DIR}/${RELATIVE_PATH}"
          QUARANTINE_PARENT="$(dirname "$QUARANTINE_PATH")"
          mkdir -p "$QUARANTINE_PARENT"

          if [ -e "$QUARANTINE_PATH" ]; then
            if cmp -s "$SOURCE_FILE" "$QUARANTINE_PATH"; then
              rm -f "$SOURCE_FILE"
              QUARANTINE_ACTION="existing identical quarantine retained"
            else
              QUARANTINE_BASENAME="$(basename "$QUARANTINE_PATH")"
              QUARANTINE_NAME="${QUARANTINE_BASENAME%.*}"
              QUARANTINE_EXT="${QUARANTINE_BASENAME##*.}"
              QUARANTINE_HASH="$(short_hash "$SOURCE_FILE")"
              QUARANTINE_PATH="${QUARANTINE_PARENT}/${QUARANTINE_NAME}_${QUARANTINE_HASH}.${QUARANTINE_EXT}"
              mv "$SOURCE_FILE" "$QUARANTINE_PATH"
              QUARANTINE_ACTION="moved with hash suffix"
            fi
          else
            mv "$SOURCE_FILE" "$QUARANTINE_PATH"
            QUARANTINE_ACTION="moved"
          fi

          {
            echo "PDF INTEGRITY: BROKEN — quarantined and skipped"
            echo "File: ${SOURCE_FILE}"
            echo "qpdf exit code: ${QPDF_CHECK_RC}"
            echo "Quarantine: ${QUARANTINE_PATH}"
            echo "Action: ${QUARANTINE_ACTION}"
            cat "$CHECK_OUTPUT"
            echo
          } | tee -a "$LOG_PATH" "$PDF_INTEGRITY_LOG"

          rm -f "$CHECK_OUTPUT"
          DOCUMENT_FINISHED=$(date +%s)
          echo "DOCUMENT FINISHED: $(date -Is) | outcome=quarantined | elapsed=$((DOCUMENT_UPSTREAM_SECONDS + DOCUMENT_FINISHED - DOCUMENT_STAGE_STARTED))s | ${SOURCE_FILE#${INCOMING_DIR}/}" | tee -a "$LOG_PATH"
          if [ $((FOUND_COUNT % BATCH_SIZE)) -eq 0 ] || [ "$FOUND_COUNT" -eq "$TOTAL_DOCUMENTS" ]; then echo "BATCH ${BATCH_NUMBER} finished: $(date -Is) | documents=${FOUND_COUNT}" | tee -a "$LOG_PATH"; fi
          continue
          ;;
      esac

      rm -f "$CHECK_OUTPUT"

      OUTPUT_PATTERN="${TARGET_SUBDIR}/${SAFE_NAME}__page.pdf"

      if compgen -G "${TARGET_SUBDIR}/${SAFE_NAME}__p*.pdf" >/dev/null 2>&1; then
        echo "SKIP existing split pages: ${TARGET_SUBDIR}/${SAFE_NAME}__p*.pdf" | tee -a "$LOG_PATH"
      else
        DOCUMENT_REMAINING=$((DOCUMENT_TIMEOUT - DOCUMENT_UPSTREAM_SECONDS - ($(date +%s) - DOCUMENT_STAGE_STARTED)))
        if [ "$DOCUMENT_REMAINING" -le 0 ]; then
          DOCUMENT_FAILURE_COUNT=$((DOCUMENT_FAILURE_COUNT + 1))
          echo "DOCUMENT TIMED OUT: $(date -Is) | stage=split-pages | limit=${DOCUMENT_TIMEOUT}s | file=${SOURCE_FILE}" | tee -a "$LOG_PATH"
          rm -f "${TARGET_SUBDIR}/${SAFE_NAME}"__page-*.pdf "${TARGET_SUBDIR}/${SAFE_NAME}"__p*.pdf
          DOCUMENT_FINISHED=$(date +%s)
          echo "DOCUMENT FINISHED: $(date -Is) | outcome=timed-out | elapsed=$((DOCUMENT_UPSTREAM_SECONDS + DOCUMENT_FINISHED - DOCUMENT_STAGE_STARTED))s | ${SOURCE_FILE#${INCOMING_DIR}/}" | tee -a "$LOG_PATH"
          if [ $((FOUND_COUNT % BATCH_SIZE)) -eq 0 ] || [ "$FOUND_COUNT" -eq "$TOTAL_DOCUMENTS" ]; then echo "BATCH ${BATCH_NUMBER} finished: $(date -Is) | documents=${FOUND_COUNT}" | tee -a "$LOG_PATH"; fi
          continue
        fi
        if timeout --signal=TERM --kill-after=10 "${DOCUMENT_REMAINING}s" qpdf "$SOURCE_FILE" --warning-exit-0 --split-pages "$OUTPUT_PATTERN"; then
          echo "SPLIT PDF TO PAGES: ${OUTPUT_PATTERN}" | tee -a "$LOG_PATH"
        else
          SPLIT_RC=$?
          rm -f "${TARGET_SUBDIR}/${SAFE_NAME}"__page-*.pdf "${TARGET_SUBDIR}/${SAFE_NAME}"__p*.pdf
          DOCUMENT_FAILURE_COUNT=$((DOCUMENT_FAILURE_COUNT + 1))
          if [ "$SPLIT_RC" -eq 124 ] || [ "$SPLIT_RC" -eq 137 ]; then
            echo "DOCUMENT TIMED OUT: $(date -Is) | stage=split-pages | limit=${DOCUMENT_TIMEOUT}s | file=${SOURCE_FILE}" | tee -a "$LOG_PATH"
          else
            echo "DOCUMENT FAILED: $(date -Is) | stage=split-pages | exit=${SPLIT_RC} | file=${SOURCE_FILE}" | tee -a "$LOG_PATH"
          fi
          DOCUMENT_FINISHED=$(date +%s)
          echo "DOCUMENT FINISHED: $(date -Is) | outcome=failed | elapsed=$((DOCUMENT_UPSTREAM_SECONDS + DOCUMENT_FINISHED - DOCUMENT_STAGE_STARTED))s | ${SOURCE_FILE#${INCOMING_DIR}/}" | tee -a "$LOG_PATH"
          if [ $((FOUND_COUNT % BATCH_SIZE)) -eq 0 ] || [ "$FOUND_COUNT" -eq "$TOTAL_DOCUMENTS" ]; then echo "BATCH ${BATCH_NUMBER} finished: $(date -Is) | documents=${FOUND_COUNT}" | tee -a "$LOG_PATH"; fi
          continue
        fi
      fi

      PDF_SPLIT_COUNT=$((PDF_SPLIT_COUNT + 1))
      ;;

    txt|md|doc|docx)
      TARGET_PATH="${TARGET_SUBDIR}/${SAFE_NAME}.${EXTENSION_LOWER}"

      if [ -e "$TARGET_PATH" ]; then
        if cmp -s "$SOURCE_FILE" "$TARGET_PATH"; then
          echo "SKIP existing identical normalized copy: ${TARGET_PATH}" | tee -a "$LOG_PATH"
        else
          echo "ERROR: normalized target already exists but differs: ${TARGET_PATH}" | tee -a "$LOG_PATH"
          exit 1
        fi
      else
        COPY_REMAINING=$((DOCUMENT_TIMEOUT - DOCUMENT_UPSTREAM_SECONDS - ($(date +%s) - DOCUMENT_STAGE_STARTED)))
        if [ "$COPY_REMAINING" -le 0 ]; then
          DOCUMENT_FAILURE_COUNT=$((DOCUMENT_FAILURE_COUNT + 1))
          echo "DOCUMENT TIMED OUT: $(date -Is) | stage=normalize-copy | limit=${DOCUMENT_TIMEOUT}s | file=${SOURCE_FILE}" | tee -a "$LOG_PATH"
          if [ $((FOUND_COUNT % BATCH_SIZE)) -eq 0 ] || [ "$FOUND_COUNT" -eq "$TOTAL_DOCUMENTS" ]; then echo "BATCH ${BATCH_NUMBER} finished: $(date -Is) | documents=${FOUND_COUNT}" | tee -a "$LOG_PATH"; fi
          continue
        fi
        if timeout --signal=TERM --kill-after=10 "${COPY_REMAINING}s" cp -p "$SOURCE_FILE" "$TARGET_PATH"; then
          echo "COPIED THROUGH: ${SOURCE_FILE} -> ${TARGET_PATH}" | tee -a "$LOG_PATH"
        else
          COPY_RC=$?
          rm -f "$TARGET_PATH"
          DOCUMENT_FAILURE_COUNT=$((DOCUMENT_FAILURE_COUNT + 1))
          if [ "$COPY_RC" -eq 124 ] || [ "$COPY_RC" -eq 137 ]; then
            echo "DOCUMENT TIMED OUT: $(date -Is) | stage=normalize-copy | limit=${DOCUMENT_TIMEOUT}s | file=${SOURCE_FILE}" | tee -a "$LOG_PATH"
          else
            echo "DOCUMENT FAILED: $(date -Is) | stage=normalize-copy | exit=${COPY_RC} | file=${SOURCE_FILE}" | tee -a "$LOG_PATH"
          fi
          if [ $((FOUND_COUNT % BATCH_SIZE)) -eq 0 ] || [ "$FOUND_COUNT" -eq "$TOTAL_DOCUMENTS" ]; then echo "BATCH ${BATCH_NUMBER} finished: $(date -Is) | documents=${FOUND_COUNT}" | tee -a "$LOG_PATH"; fi
          continue
        fi
      fi

      COPIED_COUNT=$((COPIED_COUNT + 1))
      ;;

    *)
      echo "UNSUPPORTED, skipping: ${SOURCE_FILE}" | tee -a "$LOG_PATH"
      UNSUPPORTED_COUNT=$((UNSUPPORTED_COUNT + 1))
      ;;
  esac

  DOCUMENT_FINISHED=$(date +%s)
  DOCUMENT_TOTAL_SECONDS=$((DOCUMENT_UPSTREAM_SECONDS + DOCUMENT_FINISHED - DOCUMENT_STAGE_STARTED))
  printf '%s\t%s\n' "$DOCUMENT_KEY" "$DOCUMENT_TOTAL_SECONDS" >> "$DOCUMENT_TIMING_LOG"
  DOCUMENT_FINISHED=$(date +%s)
  echo "DOCUMENT FINISHED: $(date -Is) | elapsed=${DOCUMENT_TOTAL_SECONDS}s | ${SOURCE_FILE#${INCOMING_DIR}/}" | tee -a "$LOG_PATH"
  if [ $((FOUND_COUNT % BATCH_SIZE)) -eq 0 ] || [ "$FOUND_COUNT" -eq "$TOTAL_DOCUMENTS" ]; then
    echo "BATCH ${BATCH_NUMBER} finished: $(date -Is) | documents=${FOUND_COUNT}" | tee -a "$LOG_PATH"
  fi
done

{
  echo
  echo "Incoming files found: ${FOUND_COUNT}"
  echo "PDF integrity clean: ${PDF_OK_COUNT}"
  echo "PDF integrity warnings: ${PDF_WARNING_COUNT}"
  echo "PDF files quarantined: ${PDF_QUARANTINED_COUNT}"
  echo "Documents failed or timed out: ${DOCUMENT_FAILURE_COUNT}"
  echo "Document timing map: ${DOCUMENT_TIMING_LOG}"
  echo "PDF files split: ${PDF_SPLIT_COUNT}"
  echo "Files copied through: ${COPIED_COUNT}"
  echo "Unsupported files skipped: ${UNSUPPORTED_COUNT}"
  echo "PDF integrity log: ${PDF_INTEGRITY_LOG}"
  echo "Normalized files total: $(find "$NORMALIZATION_DIR" -type f ! -name "README.txt" | wc -l)"
  echo "003200-normalize-records finished: $(date -Is)"
  echo "-----"
} | tee -a "$LOG_PATH"
