"""Translate UI templates before interpolation. Never rewrite a candidate's documents."""

import json
import re
from contextvars import ContextVar
from pathlib import Path

ROOT = Path(__file__).with_name("locales")
CAT = {k: json.loads((ROOT / f"{k}.json").read_text()) for k in ("en", "uk")}
# Legacy internal callers use Ukrainian. CLI and Telegram select the public default explicitly.
language = ContextVar("language", default="uk")


def detect(code):
    return "uk" if (code or "").lower().split("-")[0] == "uk" else "en"


def tr(key, *values):
    template = CAT[language.get()].get(key, CAT["en"].get(key, key))
    return template.format(*values) if values else template


# Scoring persists canonical Ukrainian labels. Translate only generated explanations
# at display time. These expressions are never applied to a posting or user answer.
_terms = {
    key: v
    for key, v in CAT["en"].items()
    if key == CAT["uk"][key] and re.search("[а-яіїєґА-Я]", key)
}
_pattern = re.compile(
    r"(?<![а-яіїєґА-ЯІЇЄҐ])(?:"
    + "|".join(map(re.escape, sorted(_terms, key=len, reverse=True)))
    + r")(?![а-яіїєґА-ЯІЇЄҐ])"
)


def local(text):
    return _pattern.sub(lambda m: _terms[m[0]], text) if language.get() == "en" else text
