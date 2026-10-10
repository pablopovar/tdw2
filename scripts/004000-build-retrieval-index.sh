#!/usr/bin/env bash
set -euo pipefail

if [ "$#" -lt 1 ] || [ "$#" -gt 2 ]; then
  echo "Usage: $0 Case_Name [Text_Stage]"
  exit 1
fi

CASE_NAME="$1"
TEXT_STAGE="${2:-${TDW_CASE_TEXT:?SA text path is required}}"

BASE_DIR="${TDW_CASES_DIR:?SA case root is required}/${CASE_NAME}"
TEXT_DIR="${BASE_DIR}/${TEXT_STAGE}"
INDEX_DIR="${BASE_DIR}/${TDW_CASE_INDEX_DIR:?SA path is required}"
DEBUG_DIR="${BASE_DIR}/${TDW_CASE_DEBUG:?SA path is required}"
DB_PATH="${BASE_DIR}/${TDW_CASE_INDEX:?SA index path is required}"
DB_TMP_PATH="${DB_PATH}.tmp.$$"
LOG_PATH="${DEBUG_DIR}/004000-build-retrieval-index.log"

if [ ! -d "$BASE_DIR" ]; then
  echo "ERROR: case does not exist: ${BASE_DIR}"
  exit 1
fi

if [ ! -d "$TEXT_DIR" ]; then
  echo "ERROR: text corpus folder does not exist: ${TEXT_DIR}"
  exit 1
fi

mkdir -p "$INDEX_DIR" "$DEBUG_DIR"

TEXT_FILE_COUNT="$(
  find "$TEXT_DIR" -type f -name '*.txt' \
    ! -name 'README.txt' \
    ! -name 'manifest.tsv' \
    | wc -l
)"

if [ "$TEXT_FILE_COUNT" -eq 0 ]; then
  echo "ERROR: no indexable text files found in ${TEXT_DIR}" | tee -a "$LOG_PATH"
  echo "Existing database, if any, was left unchanged." | tee -a "$LOG_PATH"
  exit 1
fi

cleanup() {
  rm -f "$DB_TMP_PATH" "${DB_TMP_PATH}-wal" "${DB_TMP_PATH}-shm"
}
trap cleanup EXIT

{
  echo "-----"
  echo "004000-build-retrieval-index started: $(date -Is)"
  echo "Case: ${CASE_NAME}"
  echo "Text corpus: ${TEXT_DIR}"
  echo "Indexable text files: ${TEXT_FILE_COUNT}"
  echo "Database: ${DB_PATH}"
  echo
} | tee -a "$LOG_PATH"

python3 - "$CASE_NAME" "$TEXT_DIR" "$DB_TMP_PATH" <<'PY'
import os
import re
import sqlite3
import sys
from pathlib import Path
from datetime import datetime

CASE_NAME = sys.argv[1]
TEXT_DIR = Path(sys.argv[2])
DB_PATH = Path(sys.argv[3])

CHUNK_LINES = int(os.environ['TDW_INDEX_CHUNK_LINES'])
OVERLAP_LINES = int(os.environ['TDW_INDEX_OVERLAP_LINES'])


def infer_page_number(path: Path):
    m = re.search(r"__page-([0-9]+)\.txt$", path.name)
    if not m:
        return None
    return int(m.group(1))


def chunk_lines(lines):
    chunks = []
    start = 0

    while start < len(lines):
        end = min(start + CHUNK_LINES, len(lines))
        text = "".join(lines[start:end]).strip()

        if text:
            chunks.append((start + 1, end, text))

        if end >= len(lines):
            break

        start = max(0, end - OVERLAP_LINES)

    return chunks


text_files = sorted(
    p for p in TEXT_DIR.rglob("*.txt")
    if p.name not in {"README.txt", "manifest.tsv"}
)

if not text_files:
    raise SystemExit(f"ERROR: no indexable text files found in {TEXT_DIR}")

DB_PATH.parent.mkdir(parents=True, exist_ok=True)

if DB_PATH.exists():
    DB_PATH.unlink()

conn = sqlite3.connect(DB_PATH)
cur = conn.cursor()

cur.executescript("""
PRAGMA journal_mode = DELETE;

CREATE TABLE cases (
    case_id INTEGER PRIMARY KEY,
    case_name TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL
);

CREATE TABLE documents (
    document_id INTEGER PRIMARY KEY,
    case_id INTEGER NOT NULL,
    source_file TEXT NOT NULL,
    source_path TEXT NOT NULL,
    text_path TEXT NOT NULL,
    page_number INTEGER,
    created_at TEXT NOT NULL,
    FOREIGN KEY(case_id) REFERENCES cases(case_id)
);

CREATE TABLE chunks (
    chunk_id INTEGER PRIMARY KEY,
    case_id INTEGER NOT NULL,
    document_id INTEGER NOT NULL,
    chunk_index INTEGER NOT NULL,
    line_start INTEGER NOT NULL,
    line_end INTEGER NOT NULL,
    text TEXT NOT NULL,
    FOREIGN KEY(case_id) REFERENCES cases(case_id),
    FOREIGN KEY(document_id) REFERENCES documents(document_id)
);

CREATE VIRTUAL TABLE chunks_fts USING fts5(
    text,
    content='chunks',
    content_rowid='chunk_id'
);
""")

created_at = datetime.now().isoformat()

cur.execute(
    "INSERT INTO cases (case_name, created_at) VALUES (?, ?)",
    (CASE_NAME, created_at),
)
case_id = cur.lastrowid

document_count = 0
chunk_count = 0
empty_file_count = 0

for text_path in text_files:
    relative_text_path = text_path.as_posix()
    rel_to_text_dir = text_path.relative_to(TEXT_DIR).as_posix()
    page_number = infer_page_number(text_path)

    source_file = text_path.name
    source_path = rel_to_text_dir

    text = text_path.read_text(encoding="utf-8", errors="replace")
    lines = text.splitlines(keepends=True)
    chunks = chunk_lines(lines)

    if not chunks:
        empty_file_count += 1
        continue

    cur.execute(
        """
        INSERT INTO documents
        (case_id, source_file, source_path, text_path, page_number, created_at)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (
            case_id,
            source_file,
            source_path,
            relative_text_path,
            page_number,
            created_at,
        ),
    )
    document_id = cur.lastrowid
    document_count += 1

    for idx, (line_start, line_end, chunk_text) in enumerate(chunks, start=1):
        cur.execute(
            """
            INSERT INTO chunks
            (case_id, document_id, chunk_index, line_start, line_end, text)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                case_id,
                document_id,
                idx,
                line_start,
                line_end,
                chunk_text,
            ),
        )
        chunk_id = cur.lastrowid

        cur.execute(
            "INSERT INTO chunks_fts(rowid, text) VALUES (?, ?)",
            (chunk_id, chunk_text),
        )

        chunk_count += 1

if document_count == 0 or chunk_count == 0:
    conn.close()
    DB_PATH.unlink(missing_ok=True)
    raise SystemExit(
        "ERROR: index build produced zero documents or zero chunks; "
        "database was not published"
    )

conn.commit()
conn.close()

print(f"Text files found: {len(text_files)}")
print(f"Empty text files skipped: {empty_file_count}")
print(f"Documents indexed: {document_count}")
print(f"Chunks indexed: {chunk_count}")
print(f"Database written: {DB_PATH}")
PY

rm -f "${DB_PATH}-wal" "${DB_PATH}-shm"
mv -f "$DB_TMP_PATH" "$DB_PATH"
trap - EXIT

{
  echo
  echo "Database size:"
  ls -lh "$DB_PATH"
  echo
  echo "004000-build-retrieval-index finished: $(date -Is)"
  echo "-----"
} | tee -a "$LOG_PATH"
