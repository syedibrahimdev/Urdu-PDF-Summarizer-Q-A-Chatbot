import pytest

import src.summarizer as summarizer
from src.preprocessing import normalize_urdu


def test_normalize_urdu_keeps_paragraph_breaks():
    text = "پہلا پیراگراف   یہاں ہے۔\n\nدوسرا پیراگراف یہاں ہے۔"
    out = normalize_urdu(text)
    assert "\n\n" in out
    assert "   " not in out


def test_failed_chunks_are_skipped_not_merged(monkeypatch):
    monkeypatch.setattr(summarizer, "SUMMARY_CHUNK_WORDS", 3)
    merged_inputs = []

    def fake_chunk(chunk):
        if chunk.startswith("خراب"):
            raise RuntimeError("quota exceeded")
        return f"خلاصہ: {chunk}"

    def fake_merge(summaries):
        merged_inputs.extend(summaries)
        return " | ".join(summaries)

    monkeypatch.setattr(summarizer, "summarize_chunk", fake_chunk)
    monkeypatch.setattr(summarizer, "merge_summaries", fake_merge)

    result = summarizer.summarize_text_urdu("اچھا حصہ ایک خراب حصہ دو اچھا حصہ تین")
    assert result.total_chunks == 3
    assert result.failed_chunks == 1
    assert all("quota" not in s and "خرابی" not in s for s in merged_inputs)


def test_all_chunks_failing_raises(monkeypatch):
    def always_fail(chunk):
        raise RuntimeError("down")

    monkeypatch.setattr(summarizer, "summarize_chunk", always_fail)
    with pytest.raises(RuntimeError):
        summarizer.summarize_text_urdu("کچھ متن یہاں")


def test_generate_retries_then_raises(monkeypatch):
    calls = {"n": 0}

    class FakeModels:
        def generate_content(self, model, contents):
            calls["n"] += 1
            raise ConnectionError("network")

    class FakeClient:
        models = FakeModels()

    monkeypatch.setattr(summarizer, "_get_client", lambda: FakeClient())
    with pytest.raises(RuntimeError):
        summarizer._generate("prompt")
    assert calls["n"] == summarizer.MAX_ATTEMPTS
