#!/usr/bin/env bash
set -euo pipefail

if [ "$#" -ne 1 ]; then
  echo "Usage: $0 Case_Name"
  exit 1
fi

CASE_NAME="$1"

if [[ ! "$CASE_NAME" =~ ^[A-Za-z0-9_-]+$ ]]; then
  echo "ERROR: Case_Name may only contain letters, numbers, underscores, and hyphens."
  exit 1
fi

BASE_DIR="${TDW_CASES_DIR:?SA case root is required}/${CASE_NAME}"

if [ -e "$BASE_DIR" ]; then
  echo "ERROR: case already exists: ${BASE_DIR}"
  exit 1
fi

mkdir -p \
  "${BASE_DIR}/${TDW_CASE_UPLOADS:?SA path is required}" \
  "${BASE_DIR}/${TDW_CASE_NOTES:?SA path is required}" \
  "${BASE_DIR}/${TDW_CASE_INCOMING:?SA path is required}" \
  "${BASE_DIR}/${TDW_CASE_NORMALIZATION:?SA path is required}" \
  "${BASE_DIR}/${TDW_CASE_EXTRACTED:?SA path is required}" \
  "${BASE_DIR}/${TDW_CASE_INDEX_DIR:?SA path is required}" \
  "${BASE_DIR}/${TDW_CASE_DEBUG:?SA path is required}"

cat > "${BASE_DIR}/README.txt" <<'EOF'
Case workspace root.

This case structure separates original uploaded records, user-uploaded notes, machine processing stages, retrieval indexes, and debug artifacts.

Normal workflow:
01_uploaded_records
→ 03_processing/031_incoming
→ 03_processing/032_normalization
→ 03_processing/033_text_extracted
→ 04_retrieval_index
→ Search Authority
EOF

cat > "${BASE_DIR}/${TDW_CASE_UPLOADS:?SA path is required}/README.txt" <<'EOF'
Original uploaded records.

This folder contains original records uploaded by the user.

Do not rename, OCR, normalize, overwrite, modify, or auto-process files in this folder.

Processing must operate on copied working files in 03_processing, not directly on these originals.
EOF

cat > "${BASE_DIR}/${TDW_CASE_NOTES:?SA path is required}/README.txt" <<'EOF'
User-uploaded notes and work product.

This folder is for notes, comments, drafts, observations, questions, or other human-authored material uploaded by the user.

These files are kept separate from original uploaded records.
EOF

cat > "${BASE_DIR}/03_processing/README.txt" <<'EOF'
Machine processing area.

This folder contains working copies, normalization outputs, page-split artifacts, and extracted text.

Nothing here is the original source of record. This folder can be regenerated from 01_uploaded_records.
EOF

cat > "${BASE_DIR}/${TDW_CASE_INCOMING:?SA path is required}/README.txt" <<'EOF'
Incoming working copies.

This folder contains non-altered copies made from 01_uploaded_records.

It is the first machine-working layer. Files here should preserve the uploaded records before normalization or splitting.
EOF

cat > "${BASE_DIR}/${TDW_CASE_NORMALIZATION:?SA path is required}/README.txt" <<'EOF'
Normalization layer.

This folder contains normalized working files.

During normalization:
- filenames and extensions may be normalized
- image-based or page-based files are split into one working document per original page
- files that do not need splitting are carried forward as-is/intact

This is the layer that creates human-locatable page-level artifacts before OCR.
EOF

cat > "${BASE_DIR}/${TDW_CASE_EXTRACTED:?SA path is required}/README.txt" <<'EOF'
Text extraction output.

This folder contains text extracted from normalized working artifacts.

For image-based or page-split records, OCR/text extraction should correspond to the page-level files created in 03_processing/032_normalization.

For non-image/non-page files such as TXT, DOCX, or similar formats, extraction may produce one text file per document unless a later workflow requires finer splitting.
EOF

cat > "${BASE_DIR}/${TDW_CASE_INDEX_DIR:?SA path is required}/README.txt" <<'EOF'
Retrieval index.

This folder contains SQLite databases, full-text search indexes, retrieval metadata, and Search Authority index artifacts.

This is not the pre-index staging layer. It is the built retrieval/search layer created from 03_processing/033_text_extracted.
EOF

cat > "${BASE_DIR}/${TDW_CASE_DEBUG:?SA path is required}/README.txt" <<'EOF'
Debug and diagnostic artifacts.

This folder contains logs, processing traces, audit outputs, missing-file reports, smoke-test results, error captures, and diagnostic snapshots.

This folder is not source material and is not evidence. It records what the system did, failed to do, or needs attention on.
EOF

echo "Created case workspace: ${BASE_DIR}"
