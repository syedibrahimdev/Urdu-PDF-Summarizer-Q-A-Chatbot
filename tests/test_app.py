"""End-to-end checks of the Streamlit app with the Gemini calls stubbed out."""

from streamlit.testing.v1 import AppTest

import src.summarizer as summarizer

APP = "../app.py"  # resolved relative to this test file
MALICIOUS = '<img src=x onerror="alert(1)"> جواب'


def _app_with_document(text: str) -> AppTest:
    at = AppTest.from_file(APP, default_timeout=30)
    at.session_state["document_text"] = text
    at.session_state["processed_files"] = ["doc.pdf"]
    return at


def test_app_loads_without_documents():
    at = AppTest.from_file(APP, default_timeout=30).run()
    assert not at.exception
    assert at.info  # upload prompt is shown


def test_model_output_is_not_rendered_as_raw_html(monkeypatch):
    monkeypatch.setattr(summarizer, "answer_question", lambda context, query, is_excerpt=False: MALICIOUS)
    at = _app_with_document("مختصر دستاویز").run()
    at.chat_input[0].set_value("سوال؟").run()
    assert not at.exception

    rendered = [m for m in at.markdown if MALICIOUS in m.value]
    assert rendered, "answer was not displayed"
    assert all(not m.proto.allow_html for m in rendered)
    # The only HTML-enabled element is the static CSS block.
    assert all("<style>" in m.value for m in at.markdown if m.proto.allow_html)


def test_question_reaches_text_beyond_first_3000_words(monkeypatch):
    seen = {}

    def fake_answer(context, query, is_excerpt=False):
        seen["context"], seen["is_excerpt"] = context, is_excerpt
        return "ٹھیک ہے"

    monkeypatch.setattr(summarizer, "answer_question", fake_answer)
    words = ["لفظ"] * 20000
    words[12000:12000] = "زعفرانی کتب خانہ انیس سو ستاسی".split()
    at = _app_with_document(" ".join(words)).run()
    at.chat_input[0].set_value("زعفرانی کتب خانہ کب بنا؟").run()

    assert not at.exception
    assert "زعفرانی کتب خانہ انیس سو ستاسی" in seen["context"]
    assert seen["is_excerpt"] is True
