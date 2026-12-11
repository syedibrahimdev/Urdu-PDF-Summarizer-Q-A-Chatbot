"""Build the document context sent to the LLM for a Q&A question.

The previous version sent only the first 3,000 words of the (merged) document,
so any question about later pages, or about every PDF after the first, was
answered "not in the document". This module makes the whole document
reachable while keeping each request bounded:

- Short documents (<= QA_FULL_CONTEXT_MAX_WORDS) are sent in full.
- Longer documents are split into overlapping chunks per source file, ranked
  with BM25 against the question, and the best chunks (up to
  QA_RETRIEVAL_MAX_WORDS) are sent in their original document order.

Sending a 100-page PDF with every question would cost hundreds of thousands
of tokens per question and quickly hit free-tier rate limits, which is why
long documents use retrieval instead of the full text.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass

from rank_bm25 import BM25Okapi

FULL_CONTEXT_MAX_WORDS = int(os.getenv("QA_FULL_CONTEXT_MAX_WORDS", "15000"))
RETRIEVAL_MAX_WORDS = int(os.getenv("QA_RETRIEVAL_MAX_WORDS", "4000"))
CHUNK_WORDS = int(os.getenv("QA_CHUNK_WORDS", "400"))
CHUNK_OVERLAP_WORDS = int(os.getenv("QA_CHUNK_OVERLAP_WORDS", "50"))

# Matches the per-file headers written by src.ingestion.merge_texts.
_FILE_HEADER_RE = re.compile(r"^=== (.+?) ===$", re.MULTILINE)

# Unify common Arabic/Urdu code-point variants so a typed question matches
# text extracted from PDFs (which often use Arabic yeh/kaf/heh forms).
_CHAR_MAP = str.maketrans(
    {
        "ي": "ی",
        "ى": "ی",
        "ك": "ک",
        "ه": "ہ",
        "ة": "ہ",
        "ۀ": "ہ",
        "أ": "ا",
        "إ": "ا",
        "آ": "ا",
    }
)
# Harakat (zabar/zer/pesh...), superscript alef and Quranic marks.
_DIACRITICS_RE = re.compile(r"[\u064B-\u065F\u0670\u06D6-\u06ED]")
# \w already covers Urdu letters. The whole Arabic-script block (U+0600-U+06FF)
# also contains punctuation (؟ ۔ ،), so it must not be treated as letters.
_TOKEN_RE = re.compile(r"\w+", re.UNICODE)

# High-frequency Urdu function and question words. BM25's IDF already
# down-weights them; dropping them keeps short questions focused on content.
_STOPWORDS = {
    "کا", "کی", "کے", "کو", "نے", "سے", "میں", "پر", "تک", "اور", "یا", "بھی",
    "ہے", "ہیں", "تھا", "تھی", "تھے", "ہو", "ہوا", "ہوئی", "ہوئے", "گا", "گی", "گے",
    "یہ", "وہ", "اس", "ان", "جو", "کہ", "ایک", "کر", "کیا", "کیسے", "کون", "کونسا",
    "کب", "کہاں", "کتنا", "کتنی", "کتنے", "کیوں", "نہیں", "جی", "بتائیں", "the", "a",
    "an", "of", "is", "are", "what", "who", "when", "where", "how", "which", "and",
}


def normalize_for_search(text: str) -> str:
    text = _DIACRITICS_RE.sub("", text.translate(_CHAR_MAP))
    return text.lower()


def tokenize(text: str) -> list[str]:
    return [t for t in _TOKEN_RE.findall(normalize_for_search(text)) if t not in _STOPWORDS]


@dataclass(frozen=True)
class Chunk:
    source: str
    index: int
    text: str


@dataclass(frozen=True)
class QAContext:
    text: str
    mode: str  # "full" or "retrieval"
    chunks_used: int
    total_chunks: int
    words: int


def split_by_source(merged_text: str) -> list[tuple[str, str]]:
    """Split merged multi-PDF text back into (filename, text) parts."""
    headers = list(_FILE_HEADER_RE.finditer(merged_text))
    if not headers:
        return [("document", merged_text)]
    parts = []
    for i, match in enumerate(headers):
        end = headers[i + 1].start() if i + 1 < len(headers) else len(merged_text)
        parts.append((match.group(1), merged_text[match.end():end].strip()))
    return parts


def chunk_document(
    merged_text: str, chunk_words: int = CHUNK_WORDS, overlap: int = CHUNK_OVERLAP_WORDS
) -> list[Chunk]:
    if overlap >= chunk_words:
        raise ValueError("overlap must be smaller than chunk_words")
    chunks: list[Chunk] = []
    step = chunk_words - overlap
    for source, text in split_by_source(merged_text):
        words = text.split()
        for n, start in enumerate(range(0, max(len(words), 1), step)):
            piece = words[start:start + chunk_words]
            if piece:
                chunks.append(Chunk(source=source, index=n + 1, text=" ".join(piece)))
            if start + chunk_words >= len(words):
                break
    return chunks


def build_qa_context(
    merged_text: str,
    question: str,
    full_context_max_words: int = FULL_CONTEXT_MAX_WORDS,
    retrieval_max_words: int = RETRIEVAL_MAX_WORDS,
) -> QAContext:
    """Return the context for one question (whole document or top chunks)."""
    total_words = len(merged_text.split())
    if total_words <= full_context_max_words:
        return QAContext(merged_text, "full", 0, 0, total_words)

    chunks = chunk_document(merged_text)
    query_tokens = tokenize(question)
    if not query_tokens:
        query_tokens = _TOKEN_RE.findall(normalize_for_search(question))

    bm25 = BM25Okapi([tokenize(c.text) or ["_"] for c in chunks])
    scores = bm25.get_scores(query_tokens)
    ranked = sorted(range(len(chunks)), key=lambda i: scores[i], reverse=True)

    selected: list[int] = []
    budget = 0
    for i in ranked:
        size = len(chunks[i].text.split())
        if selected and budget + size > retrieval_max_words:
            break
        selected.append(i)
        budget += size

    # Original order reads more coherently than score order.
    selected.sort()
    blocks = [
        f"[{chunks[i].source} — حصہ {chunks[i].index}]\n{chunks[i].text}" for i in selected
    ]
    return QAContext("\n\n".join(blocks), "retrieval", len(selected), len(chunks), budget)
