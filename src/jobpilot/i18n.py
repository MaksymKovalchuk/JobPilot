"""Stable message IDs. Keep document contents and employer text outside the translator."""

import json
import re
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

ROOT = Path(__file__).with_name("locales")
CAT = {k: json.loads((ROOT / f"{k}.json").read_text()) for k in ("en", "uk")}
# Older internal callers use Ukrainian. CLI and Telegram set the user locale explicitly.
language = ContextVar("language", default="uk")


def detect(code):
    return "uk" if (code or "").lower().split("-")[0] == "uk" else "en"


# Values already present in SQLite and immutable application drafts. Never edit
# these to change the UI. New application and approval states use stable IDs.
_FROZEN = json.loads((ROOT / "legacy.json").read_text())
_IDS = {v: k for k, v in _FROZEN.items() if "{" not in v}
_writing_score = ContextVar("writing_score", default=False)


@contextmanager
def storage_locale():
    """Serialize scores consistently even when a scan runs in an English chat."""
    token = _writing_score.set(True)
    try:
        yield
    finally:
        _writing_score.reset(token)


def stored(key: str, *values: object) -> str:
    """Encode a field whose existing wire format must remain byte-compatible."""
    template = _FROZEN[key]
    return template.format(*values) if values else template


def tr(key: str, *values: object) -> str:
    if _writing_score.get():
        return stored(key, *values)
    template = CAT[language.get()].get(key, CAT["en"].get(key, key))
    return template.format(*values) if values else template


def persisted(key, *, namespace="applications."):
    """Read legacy consent reasons and current IDs without changing the payload."""
    message_id = _IDS.get(key, key)
    return tr(message_id) if message_id.startswith(namespace) else key


_pattern = re.compile(
    r"(?<![а-яіїєґА-ЯІЇЄҐ])(?:"
    + "|".join(map(re.escape, sorted(_IDS, key=len, reverse=True)))
    + r")(?![а-яіїєґА-ЯІЇЄҐ])"
)


def local(text):
    """Render old generated score fragments only. Never pass an entire posting here."""
    return _pattern.sub(lambda m: tr(_IDS[m[0]]), text) if language.get() == "en" else text
