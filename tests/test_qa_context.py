import random

import pytest

from src.ingestion import merge_texts
from src.qa_context import build_qa_context, chunk_document, normalize_for_search, tokenize

FILLER = (
    "موسم بازار سڑک گاڑی درخت پانی کھانا شہر لوگ کام دن رات سفر کتاب قلم کاغذ "
    "دروازہ کھڑکی میز کرسی آسمان زمین دریا پہاڑ"
).split()

FACT = "زعفرانی کتب خانہ انیس سو ستاسی میں قائم ہوا"
QUESTION = "زعفرانی کتب خانہ کب قائم ہوا؟"


def filler(n_words: int, seed: int) -> list[str]:
    rng = random.Random(seed)
    return [rng.choice(FILLER) for _ in range(n_words)]


def doc_with_fact_at(position: int, total: int, seed: int = 0) -> str:
    words = filler(total, seed)
    words[position:position] = FACT.split()
    return " ".join(words)


def old_context(text: str) -> str:
    """The previous behaviour: only the first 3,000 words were ever sent."""
    return " ".join(text.split()[:3000])


def test_short_document_is_sent_in_full():
    text = doc_with_fact_at(2500, 5000)
    qa = build_qa_context(text, QUESTION, full_context_max_words=15000)
    assert qa.mode == "full"
    assert qa.text == text


def test_fact_beyond_3000_words_is_now_reachable():
    text = doc_with_fact_at(9000, 20000)
    assert FACT not in old_context(text)  # reproduces the original bug

    qa = build_qa_context(text, QUESTION, full_context_max_words=15000)
    assert qa.mode == "retrieval"
    assert FACT in qa.text
    assert qa.words <= 4000


def test_fact_in_second_pdf_is_reachable_and_labelled():
    merged = merge_texts(
        {
            "first.pdf": " ".join(filler(16000, 1)),
            "second.pdf": doc_with_fact_at(300, 2000, seed=2),
        }
    )
    assert FACT not in old_context(merged)

    qa = build_qa_context(merged, QUESTION, full_context_max_words=15000)
    assert FACT in qa.text
    assert "[second.pdf — حصہ" in qa.text


def test_arabic_and_urdu_letter_forms_match():
    # PDFs often contain Arabic yeh/kaf (ي ك); users type Urdu forms (ی ک).
    assert normalize_for_search("كتاب علي") == normalize_for_search("کتاب علی")
    assert tokenize("کیا زعفرانی کتب خانہ ہے؟") == ["زعفرانی", "کتب", "خانہ"]


def test_chunks_cover_every_word_with_overlap():
    words = [f"w{i}" for i in range(1234)]
    chunks = chunk_document(" ".join(words), chunk_words=100, overlap=20)
    covered = {w for c in chunks for w in c.text.split()}
    assert covered == set(words)
    assert all(len(c.text.split()) <= 100 for c in chunks)


def test_invalid_overlap_rejected():
    with pytest.raises(ValueError):
        chunk_document("a b c", chunk_words=10, overlap=10)
