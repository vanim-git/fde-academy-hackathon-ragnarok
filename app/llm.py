"""LLM, vision and speech calls through a fallback chain of free models, with a disk cache.

Every call is cached by the hash of its request, so a repeat question or a re-ingestion of an unchanged
file costs no quota. Models that return 429 are rested until their reset time before being tried again.
"""
import base64
import hashlib
import json
import os
import re
import sys
import threading
import time

from openai import OpenAI

from config import CACHE_DIR, LLM_MOCK

LLM_CACHE = CACHE_DIR / "llm"
LLM_CACHE.mkdir(parents=True, exist_ok=True)

DEFAULT_CHAIN = (
    "https://api.groq.com/openai/v1|openai/gpt-oss-120b|GROQ_API_KEY,"
    "https://api.groq.com/openai/v1|qwen/qwen3.8-27b|GROQ_API_KEY,"
    "https://api.groq.com/openai/v1|openai/gpt-oss-20b|GROQ_API_KEY,"
    "https://openrouter.ai/api/v1|z-ai/glm-5.3:free|OPENROUTER_API_KEY,"
    "https://openrouter.ai/api/v1|nvidia/nemotron-3.5-super-vl:free|OPENROUTER_API_KEY"
)
DEFAULT_VISION = (
    "https://api.groq.com/openai/v1|qwen/qwen3.8-27b|GROQ_API_KEY,"
    "https://openrouter.ai/api/v1|nvidia/nemotron-3.5-super-vl:free|OPENROUTER_API_KEY"
)


def _chain(spec):
    out = []
    for item in spec.split(","):
        parts = item.strip().split("|")
        if len(parts) != 3:
            continue
        base, model, key_env = parts
        key = "none" if key_env == "NONE" else os.environ.get(key_env, "")
        if key:
            out.append((base, model, key))
    return out


CHAIN = _chain(os.environ.get("LLM_CHAIN", DEFAULT_CHAIN))
VISION = _chain(os.environ.get("VISION_CHAIN", DEFAULT_VISION))
_resting = {}  # model -> time it may be tried again
_lock = threading.Lock()


def _client(base, key, timeout):
    return OpenAI(base_url=base, api_key=key, timeout=timeout, max_retries=0)


def _cache_get(key):
    p = LLM_CACHE / f"{key}.json"
    if p.exists():
        try:
            return json.loads(p.read_text())["out"]
        except Exception:
            return None
    return None


def _cache_put(key, out):
    (LLM_CACHE / f"{key}.json").write_text(json.dumps({"out": out}, ensure_ascii=False))


def _rest(model, err):
    msg = str(err)
    secs = 60
    m = re.search(r"try again in (?:(\d+)m)?([\d.]+)s", msg)
    if m:
        secs = int(m.group(1) or 0) * 60 + float(m.group(2)) + 1
    if "per-day" in msg or "per day" in msg or "RPD" in msg or "TPD" in msg:
        secs = max(secs, 1800)
    with _lock:
        _resting[model] = time.time() + secs


def _available(chain):
    now = time.time()
    return [c for c in chain if _resting.get(c[1], 0) <= now]


def parse_json(text):
    if text is None:
        return None
    t = text.strip()
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t)
    try:
        return json.loads(t)
    except Exception:
        m = re.search(r"\{.*\}", t, re.S)
        if m:
            try:
                return json.loads(m.group(0))
            except Exception:
                return None
    return None


STRONG = int(os.environ.get("STRONG_MODELS", "2"))        # the first N models in the chain reason reliably
STRONG_WAIT = float(os.environ.get("STRONG_WAIT", "20"))  # seconds worth waiting for one before using a weaker model


def _strong_wait(left):
    """Seconds until a strong model is free again, if that is soon enough to be worth waiting for."""
    now = time.time()
    waits = [_resting.get(c[1], 0) - now for c in CHAIN[:STRONG]]
    if not waits or min(waits) <= 0:
        return None
    w = min(waits)
    return w if w <= min(STRONG_WAIT, left - 15) else None


def chat(messages, json_mode=True, max_tokens=900, deadline=40.0, cache=True, strong=True):
    """Return the model's reply (parsed JSON when json_mode), or None if every model failed.

    With strong=True a short per-minute rest on the strong models is waited out rather than
    handing a reasoning question to a weaker model."""
    if LLM_MOCK:
        return None
    key = hashlib.sha256(json.dumps([messages, json_mode, max_tokens], ensure_ascii=False).encode()).hexdigest()
    if cache:
        hit = _cache_get(key)
        if hit is not None:
            return parse_json(hit) if json_mode else hit
    start = time.time()
    tried = set()
    while True:
        left = deadline - (time.time() - start)
        todo = [c for c in _available(CHAIN) if (c[1], c[0]) not in tried]
        if not todo:
            # every model is resting: wait out a short per-minute limit if it ends before the deadline
            waits = [_resting.get(c[1], 0) - time.time() for c in CHAIN]
            soon = min((w for w in waits if w > 0), default=None)
            if soon is None or soon > left - 6:
                break
            time.sleep(soon)
            tried.clear()
            continue
        base, model, api_key = todo[0]
        if strong and all(c[1] != model for c in CHAIN[:STRONG]):
            w = _strong_wait(left)
            if w:
                print(f"llm: waiting {w:.0f}s for a strong model", file=sys.stderr, flush=True)
                time.sleep(w)
                tried.clear()
                continue
        tried.add((model, base))
        if left < 4:
            break
        kwargs = dict(model=model, messages=messages, max_tokens=max_tokens, temperature=0)
        if json_mode and "gpt-oss" in model:
            kwargs["response_format"] = {"type": "json_object"}
        if "gpt-oss" in model and "groq" in base:
            kwargs["reasoning_effort"] = os.environ.get("REASONING_EFFORT", "low")
        try:
            r = _client(base, api_key, min(left, 30)).chat.completions.create(**kwargs)
            out = r.choices[0].message.content
            if not out:
                continue
            if json_mode and parse_json(out) is None:
                continue
            print(f"llm {model}: ok in {time.time() - start:.1f}s", file=sys.stderr, flush=True)
            if cache:
                _cache_put(key, out)
            return parse_json(out) if json_mode else out
        except Exception as e:  # rate limit, timeout, provider error: try the next model
            print(f"llm {model}: {type(e).__name__} {str(e)[:200]}", file=sys.stderr, flush=True)
            if "429" in str(e) or "rate" in str(e).lower():
                _rest(model, e)
            continue
    return None


VISION_PROMPT = (
    "Transcribe all text in this image exactly, line by line, keeping every number, date and currency symbol (₹). "
    "Reproduce tables as rows with | between cells. Mark struck-through text as ~~text~~ and say where initials "
    "or a signature appear. Where a part is too degraded to read with confidence, write [ILLEGIBLE] for it. "
    "Never guess, complete or infer missing words. After the transcription, add one last line "
    "'LEGIBILITY: full', 'LEGIBILITY: partial' or 'LEGIBILITY: none'."
)


def vision(png_bytes, mime="image/png", prompt=VISION_PROMPT):
    """Transcribe an image. Returns text or None."""
    if LLM_MOCK:
        return None
    key = "v_" + hashlib.sha256(png_bytes + prompt.encode()).hexdigest()
    hit = _cache_get(key)
    if hit is not None:
        return hit
    b64 = base64.b64encode(png_bytes).decode()
    msg = [{"role": "user", "content": [
        {"type": "text", "text": prompt},
        {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}}]}]
    for base, model, api_key in _available(VISION):
        for attempt in range(3):
            try:
                r = _client(base, api_key, 90).chat.completions.create(
                    model=model, messages=msg, max_tokens=2500, temperature=0)
                out = r.choices[0].message.content
                if out:
                    _cache_put(key, out)
                    return out
            except Exception as e:
                if "429" in str(e):
                    m = re.search(r"try again in ([\d.]+)s", str(e))
                    if m and float(m.group(1)) < 30:
                        time.sleep(float(m.group(1)) + 1)
                        continue
                    _rest(model, e)
                break
    return None


def transcribe(audio_bytes, filename="audio.wav"):
    """Speech to text with Groq Whisper. Returns text or None."""
    if LLM_MOCK:
        return None
    key = "a_" + hashlib.sha256(audio_bytes).hexdigest()
    hit = _cache_get(key)
    if hit is not None:
        return hit
    api_key = os.environ.get("GROQ_API_KEY")
    if not api_key:
        return None
    for model in ("whisper-large-v3", "whisper-large-v3-turbo"):
        try:
            r = _client("https://api.groq.com/openai/v1", api_key, 120).audio.transcriptions.create(
                model=model, file=(filename, audio_bytes), language="en", temperature=0)
            if r.text:
                _cache_put(key, r.text)
                return r.text
        except Exception:
            continue
    return None
