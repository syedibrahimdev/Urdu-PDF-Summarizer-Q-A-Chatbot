import logging
import os
from dataclasses import dataclass
from functools import lru_cache

from dotenv import load_dotenv
from google import genai

from src.safe_text_utils import split_text_into_chunks

load_dotenv()

logger = logging.getLogger(__name__)

MODEL_NAME = os.getenv("GEMINI_MODEL", "gemini-2.5-flash-lite")
# Word-based chunks. The old 2,000-character chunks (~400 Urdu words) meant one
# API call per ~400 words, so long PDFs needed dozens of sequential calls.
SUMMARY_CHUNK_WORDS = int(os.getenv("SUMMARY_CHUNK_WORDS", "1500"))
MAX_ATTEMPTS = 2


class MissingAPIKeyError(RuntimeError):
    """Configuration error: retrying will not help."""


@lru_cache(maxsize=1)
def _get_client() -> genai.Client:
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        raise MissingAPIKeyError(
            "GEMINI_API_KEY not found. Please set it in your .env file or Streamlit secrets."
        )
    return genai.Client(api_key=api_key)


def _generate(prompt: str) -> str:
    """Call Gemini with one retry. Raises on failure or empty output."""
    last_error: Exception | None = None
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            response = _get_client().models.generate_content(model=MODEL_NAME, contents=prompt)
            text = (response.text or "").strip() if response else ""
            if text:
                return text
            last_error = RuntimeError("empty response")
        except MissingAPIKeyError:
            raise
        # Not EnvironmentError: that is OSError, which also covers
        # ConnectionError/TimeoutError -- exactly the errors worth retrying.
        except Exception as exc:  # network / quota / safety errors from the SDK
            last_error = exc
        logger.warning("Gemini call failed (attempt %d/%d): %s", attempt, MAX_ATTEMPTS, last_error)
    raise RuntimeError(f"Gemini request failed: {last_error}")


@dataclass(frozen=True)
class SummaryResult:
    summary: str
    total_chunks: int
    failed_chunks: int


def summarize_chunk(chunk: str) -> str:
    """Summarize a single chunk of text in Urdu. Raises on failure."""
    prompt = f"""
براہ کرم اس متن کو اردو میں مختصر اور بامعنی انداز میں خلاصہ کریں۔
اہم نکات کو نمایاں کریں اور اگر ممکن ہو تو thematically group کریں۔

متن:
{chunk}
"""
    return _generate(prompt)


def merge_summaries(summaries: list[str]) -> str:
    """Merge chunk summaries into one final structured Urdu summary."""
    if len(summaries) == 1:
        return summaries[0]
    joined = "\n\n".join(summaries)
    prompt = f"""
یہ مختلف حصوں کے خلاصے ہیں۔ براہ کرم ان سب کو ملا کر ایک مکمل، مربوط اور
سمجھنے میں آسان اردو خلاصہ بنا دیں۔
خلاصہ headings کے ساتھ topic-wise ہونا چاہیے (مثلاً فوائد، نقصانات، تعلیم، صحت وغیرہ)۔

خلاصے:
{joined}
"""
    return _generate(prompt)


def summarize_text_urdu(text: str) -> SummaryResult:
    """Full pipeline: chunk -> summarize each -> merge.

    Failed chunks are skipped and counted instead of being passed to the merge
    step as error strings (which previously ended up inside the summary).
    Raises RuntimeError if no chunk could be summarized.
    """
    chunks = split_text_into_chunks(text, max_words=SUMMARY_CHUNK_WORDS)
    if not chunks:
        raise ValueError("متن بہت مختصر ہے یا خالی ہے۔")

    summaries, failed = [], 0
    for i, chunk in enumerate(chunks, start=1):
        try:
            summaries.append(summarize_chunk(chunk))
        except MissingAPIKeyError:
            raise
        except RuntimeError as exc:
            failed += 1
            logger.error("Chunk %d/%d could not be summarized: %s", i, len(chunks), exc)

    if not summaries:
        raise RuntimeError("کسی بھی حصے کا خلاصہ نہیں بن سکا۔ براہ کرم دوبارہ کوشش کریں۔")

    return SummaryResult(merge_summaries(summaries), len(chunks), failed)


def answer_question(context: str, query: str, is_excerpt: bool = False) -> str:
    """Answer a question based strictly on the provided document text. Raises on failure."""
    if not query or not query.strip():
        return "براہ کرم ایک سوال درج کریں۔"
    scope = (
        "نیچے دستاویز کے وہ حصے دیے گئے ہیں جو سوال سے سب سے زیادہ متعلق ہیں۔"
        if is_excerpt
        else "نیچے مکمل دستاویز کا متن دیا گیا ہے۔"
    )
    prompt = f"""
آپ کو ایک دستاویز کا متن اور ایک سوال دیا گیا ہے۔ {scope}
براہ کرم سوال کا جواب اردو میں دیں اور صرف اسی متن کی بنیاد پر دیں۔
اگر جواب متن میں موجود نہیں تو صاف کہیں کہ "یہ معلومات دستاویز میں موجود نہیں۔"

سوال: {query}

متن:
{context}
"""
    return _generate(prompt)
