"""Paths, dates and environment for the LaneSure claims-desk assistant."""
import datetime as dt
import os
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent

# Load app/.env without overriding variables already set (Cloud Run sets them directly).
_env = APP_DIR / ".env"
if _env.exists():
    for line in _env.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip())

DATA_DIR = Path(os.environ.get("DATA_DIR", APP_DIR.parent / "data")).resolve()
DOCS_DIR = DATA_DIR / "documents"
DB_PATH = DATA_DIR / "database" / "lanesure_claims.db"
CACHE_DIR = Path(os.environ.get("CACHE_DIR", APP_DIR / "cache"))
CACHE_DIR.mkdir(parents=True, exist_ok=True)

# The scenario date. "Today" in every question means this date.
TODAY = dt.date.fromisoformat(os.environ.get("TODAY", "2026-12-18"))

LLM_MOCK = os.environ.get("LLM_MOCK") == "1"
