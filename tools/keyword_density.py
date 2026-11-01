#!/usr/bin/env python3
"""Read-only keyword and phrase density report for a TDW case.

Produces CSV tables for the full case, each processed document, and each
extracted page. Results are exploratory search signals, not case evidence.
"""
from __future__ import annotations

import argparse
import csv
from collections import Counter, defaultdict
from dataclasses import dataclass
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sa.common import case_path, files, pages, corpus  # noqa: E402

TOKEN_RE = re.compile(r"[A-Za-z][A-Za-z'’-]*")
PAGE_RE = re.compile(r"(.+)__page-(\d+)\.txt$")
DEFAULT_STOPWORDS = {
    'a','about','after','again','against','all','also','am','an','and','any','are','as','at','be','because',
    'been','before','being','between','both','but','by','can','could','did','do','does','doing','down','during',
    'each','few','for','from','further','had','has','have','having','he','her','here','hers','herself','him',
    'himself','his','how','i','if','in','into','is','it','its','itself','may','me','more','most','my','myself',
    'no','nor','not','of','off','on','once','only','or','other','our','ours','ourselves','out','over','own',
    'same','shall','she','should','so','some','such','than','that','the','their','theirs','them','themselves',
    'then','there','these','they','this','those','through','to','too','under','until','up','very','was','we',
    'were','what','when','where','which','while','who','whom','why','will','with','would','you','your','yours',
    'yourself','yourselves'
}


@dataclass
class Unit:
    scope: str
    name: str
    text: str
    document: str = ''
    page_number: int | None = None


def tokens(text: str, stopwords: set[str]) -> list[str]:
    return [token.lower().replace('’', "'") for token in TOKEN_RE.findall(text)
            if token.lower().replace('’', "'") not in stopwords]


def count_ngrams(items: list[str], sizes: tuple[int, ...]) -> Counter[tuple[str, ...]]:
    counts: Counter[tuple[str, ...]] = Counter()
    for size in sizes:
        counts.update(tuple(items[index:index + size]) for index in range(len(items) - size + 1))
    return counts


def rows_for(units: list[Unit], sizes: tuple[int, ...], stopwords: set[str], top: int,
             minimum: int) -> list[dict[str, object]]:
    output: list[dict[str, object]] = []
    for unit in units:
        raw_words = TOKEN_RE.findall(unit.text)
        usable = tokens(unit.text, stopwords)
        counts = count_ngrams(usable, sizes)
        ranked = [(gram, count) for gram, count in counts.most_common() if count >= minimum][:top]
        for rank, (gram, count) in enumerate(ranked, 1):
            output.append({
                'scope': unit.scope,
                'name': unit.name,
                'document': unit.document,
                'page_number': unit.page_number if unit.page_number is not None else '',
                'rank': rank,
                'ngram_size': len(gram),
                'term': ' '.join(gram),
                'count': count,
                'total_words': len(raw_words),
                'density_per_1000_words': round((count / len(raw_words) * 1000), 4) if raw_words else 0,
            })
    return output


def write_csv(path: Path, rows: list[dict[str, object]]) -> None:
    fields = ['scope','name','document','page_number','rank','ngram_size','term','count',
              'total_words','density_per_1000_words']
    with path.open('w', encoding='utf-8', newline='') as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def parse_sizes(value: str) -> tuple[int, ...]:
    try:
        sizes = tuple(sorted({int(item.strip()) for item in value.split(',') if item.strip()}))
    except ValueError as exc:
        raise argparse.ArgumentTypeError('ngram sizes must be comma-separated integers') from exc
    if not sizes or any(size < 1 or size > 4 for size in sizes):
        raise argparse.ArgumentTypeError('ngram sizes must be between 1 and 4')
    return sizes


def main() -> int:
    parser = argparse.ArgumentParser(description='Analyze keyword density in one TDW case.')
    parser.add_argument('case', help='TDW case name, exactly as shown in the workbench')
    parser.add_argument('--output', type=Path, help='Output directory (default: ./analysis/<case>-keyword-density)')
    parser.add_argument('--top', type=int, default=100, help='Maximum ranked terms per unit (default: 100)')
    parser.add_argument('--min-count', type=int, default=2, help='Minimum occurrences in a unit (default: 2)')
    parser.add_argument('--ngrams', type=parse_sizes, default=(1, 2, 3), help='Comma-separated sizes, 1-4 (default: 1,2,3)')
    parser.add_argument('--stopwords', type=Path, help='Optional newline-delimited extra stopwords')
    args = parser.parse_args()
    if args.top < 1 or args.min_count < 1:
        parser.error('--top and --min-count must be positive integers')

    case_root = case_path(args.case)
    document_paths = files(args.case)
    page_paths = pages(args.case)
    if not document_paths:
        parser.error(f'case {args.case!r} has no searchable documents')

    stopwords = set(DEFAULT_STOPWORDS)
    if args.stopwords:
        stopwords.update(line.strip().lower() for line in args.stopwords.read_text(encoding='utf-8').splitlines()
                         if line.strip() and not line.lstrip().startswith('#'))

    document_units: list[Unit] = []
    all_text: list[str] = []
    document_base = corpus(args.case)
    for path in document_paths:
        text = path.read_text(encoding='utf-8', errors='replace')
        name = path.relative_to(document_base).as_posix()
        document_units.append(Unit('document', name, text, document=name))
        all_text.append(text)

    page_units: list[Unit] = []
    for path in page_paths:
        match = PAGE_RE.fullmatch(path.name)
        document = match.group(1) if match else path.stem
        page_number = int(match.group(2)) if match else None
        page_units.append(Unit('page', path.name, path.read_text(encoding='utf-8', errors='replace'),
                               document=document, page_number=page_number))

    case_units = [Unit('case', args.case, '\n'.join(all_text))]
    destination = (args.output or (ROOT / 'analysis' / f'{args.case}-keyword-density')).resolve()
    destination.mkdir(parents=True, exist_ok=True)

    case_rows = rows_for(case_units, args.ngrams, stopwords, args.top, args.min_count)
    document_rows = rows_for(document_units, args.ngrams, stopwords, args.top, args.min_count)
    page_rows = rows_for(page_units, args.ngrams, stopwords, args.top, args.min_count)
    write_csv(destination / 'case.csv', case_rows)
    write_csv(destination / 'documents.csv', document_rows)
    write_csv(destination / 'pages.csv', page_rows)

    document_frequency: defaultdict[str, int] = defaultdict(int)
    for unit in document_units:
        for gram in count_ngrams(tokens(unit.text, stopwords), args.ngrams):
            document_frequency[' '.join(gram)] += 1
    frequency_rows = [{'term': term, 'documents': count} for term, count in
                      sorted(document_frequency.items(), key=lambda item: (-item[1], item[0]))
                      if count >= args.min_count]
    with (destination / 'document-frequency.csv').open('w', encoding='utf-8', newline='') as handle:
        writer = csv.DictWriter(handle, fieldnames=['term','documents'])
        writer.writeheader()
        writer.writerows(frequency_rows)

    summary = {
        'case': args.case,
        'case_path': str(case_root),
        'documents_analyzed': len(document_units),
        'pages_analyzed': len(page_units),
        'ngram_sizes': list(args.ngrams),
        'top_per_unit': args.top,
        'minimum_count': args.min_count,
        'output_directory': str(destination),
        'files': ['case.csv','documents.csv','pages.csv','document-frequency.csv'],
        'interpretation': 'Exploratory search signals only; open and read source passages before making case claims.'
    }
    (destination / 'summary.json').write_text(json.dumps(summary, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
