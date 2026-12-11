"""Offline evaluation: does the context sent to Gemini contain the answer?

Compares the old Q&A context (first 3,000 words of the document) with the new
one (whole document, or BM25-selected chunks for long documents). No API key
or LLM calls are needed: for each question it checks whether a short answer
snippet you copied from the PDF appears in the context. If the answer is not
in the context, the model cannot answer correctly, so this is an upper bound
on Q&A accuracy and a direct measure of the truncation bug.

Usage:
    python eval/context_hit_rate.py --pdf docs/a.pdf docs/b.pdf --questions eval/questions.csv

questions.csv columns: question,answer_snippet
  answer_snippet = a few words copied exactly from the PDF that answer the question.
"""

from __future__ import annotations

import argparse
import csv
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.ingestion import extract_text_from_multiple, merge_texts  # noqa: E402
from src.preprocessing import clean_text, normalize_urdu  # noqa: E402
from src.qa_context import build_qa_context, normalize_for_search  # noqa: E402

LEGACY_QA_WORDS = 3000  # what the app sent before this fix


def load_document(pdfs: list[Path], text_files: list[Path]) -> str:
    texts: dict[str, str] = {}
    if pdfs:
        extracted, errors = extract_text_from_multiple([(p.name, str(p)) for p in pdfs])
        for name, err in errors.items():
            print(f"warning: {name}: {err}", file=sys.stderr)
        texts.update(extracted)
    for path in text_files:
        texts[path.name] = path.read_text(encoding="utf-8")
    cleaned = {name: normalize_urdu(clean_text(t)) for name, t in texts.items()}
    return merge_texts(cleaned)


def contains(context: str, snippet: str) -> bool:
    squash = lambda s: " ".join(normalize_for_search(s).split())  # noqa: E731
    return squash(snippet) in squash(context)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--pdf", nargs="*", type=Path, default=[])
    parser.add_argument("--text", nargs="*", type=Path, default=[], help="plain-text documents (for testing)")
    parser.add_argument("--questions", type=Path, required=True)
    args = parser.parse_args()

    document = load_document(args.pdf, args.text)
    words = document.split()
    legacy_context = " ".join(words[:LEGACY_QA_WORDS])
    with open(args.questions, encoding="utf-8") as f:
        rows = [r for r in csv.DictReader(f) if r.get("question", "").strip()]

    print(f"Document: {len(words):,} words | questions: {len(rows)}\n")
    old_hits = new_hits = in_doc = 0
    new_sizes = []
    for i, row in enumerate(rows, 1):
        q, snippet = row["question"].strip(), row["answer_snippet"].strip()
        found = contains(document, snippet)
        qa = build_qa_context(document, q)
        old_ok, new_ok = contains(legacy_context, snippet), contains(qa.text, snippet)
        in_doc += found
        old_hits += old_ok
        new_hits += new_ok
        new_sizes.append(qa.words)
        flag = "" if found else "  (snippet not found in document - check spelling)"
        print(f"Q{i:02d} old={'✓' if old_ok else '✗'} new={'✓' if new_ok else '✗'} [{qa.mode}]{flag}")

    n = len(rows) or 1
    print(
        f"\nAnswer present in context  old: {old_hits}/{len(rows)} ({old_hits / n:.0%})"
        f"  new: {new_hits}/{len(rows)} ({new_hits / n:.0%})"
        f"\nSnippets found in document: {in_doc}/{len(rows)}"
        f"\nWords sent per question     old: {min(len(words), LEGACY_QA_WORDS):,}"
        f"  new (median): {statistics.median(new_sizes) if new_sizes else 0:,.0f}"
    )


if __name__ == "__main__":
    main()
