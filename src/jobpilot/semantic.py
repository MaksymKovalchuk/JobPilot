"""Local semantic ordering. Never changes eligibility, application state or fit scores."""

import hashlib
import json
import os
import re
import struct
import subprocess
import tempfile
import threading
import time
from pathlib import Path

from telegram import InlineKeyboardButton as Button
from telegram import InlineKeyboardMarkup as Keyboard

from .app import ROOT, read
from .career import ALL_TRACKS
from .encoder import FILES
from .i18n import tr
from .queue import flag, grouped, lookup

LOCK = threading.Lock()
VECTOR = struct.Struct("<384f")
VERSION = "v1-128-mean-" + "-".join(FILES.values())
LIMIT = 200
MAX_CACHE = 4096
WORDS = re.compile(r"[\w+#]+", re.UNICODE)


def document(row):
    body = re.sub(r"https?://\S+|\S+@\S+", " ", row["description"][:5000])
    return " ".join((row["title"][:140] + " " + body).split())[:1200]


def dot(a, b):
    return sum(x * y for x, y in zip(a, b, strict=True))


def valid(v):
    return len(v) == 384 and 0.98 < dot(v, v) < 1.02


def encode(home, docs, queries):
    # Model installation belongs to this checkout. Test and demo homes stay isolated.
    if home.resolve() != ROOT / "private":
        return None
    python = ROOT / ".venv/semantic/bin/python"
    if not python.is_file():
        return None
    cache = home / "cache"
    cache.mkdir(mode=0o700, exist_ok=True)
    if cache.is_symlink() or cache.stat().st_mode & 0o077:
        return None
    files = [
        p
        for p in cache.glob("embedding-*.cache")
        if re.fullmatch(r"embedding-[a-f0-9]{64}\.cache", p.name)
    ]
    left = max(0, MAX_CACHE - len(files))
    used = set()
    vectors = {}
    missing = {}
    for text in dict.fromkeys(docs):
        digest = hashlib.sha256((VERSION + text).encode()).hexdigest()
        path = cache / f"embedding-{digest}.cache"
        if (
            not path.is_symlink()
            and path.is_file()
            and path.stat().st_size == VECTOR.size
            and path.stat().st_mtime > time.time() - 30 * 86400
        ):
            v = VECTOR.unpack(path.read_bytes())
            if valid(v):
                used.add(path)
                vectors[text] = v
                continue
        missing[text] = path
    # Persist each completed chunk so a slow device can make progress across retries.
    spare = sorted(
        (
            f
            for f in files
            if f not in used
            and not f.is_symlink()
            and f.is_file()
            and f.stat().st_size == VECTOR.size
        ),
        key=lambda f: f.stat().st_mtime,
        reverse=True,
    )
    pending = list(missing.items())
    query_vectors = []
    deadline = time.monotonic() + 30
    for start in range(0, max(len(pending), int(bool(queries))), 48):
        part = pending[start : start + 48]
        prefix = [] if start else queries
        batch = prefix + [name for name, _ in part]
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError()
        proc = subprocess.run(
            [str(python), "-I", str(Path(__file__).with_name("encoder.py"))],
            input=json.dumps(batch).encode(),
            capture_output=True,
            timeout=remaining,
            check=True,
            env={
                "TOKENIZERS_PARALLELISM": "false",
                "OMP_NUM_THREADS": "1",
                "OPENBLAS_NUM_THREADS": "1",
                "HF_HUB_OFFLINE": "1",
            },
        )
        result = json.loads(proc.stdout)
        if len(result) != len(batch) or not all(valid(v) for v in result):
            raise ValueError("invalid vectors")
        if prefix:
            query_vectors = result[: len(prefix)]
        for (text, path), v in zip(part, result[len(prefix) :], strict=True):
            vectors[text] = v
            if path.is_symlink():
                continue
            if not left and not path.exists() and spare:
                spare.pop().unlink(missing_ok=True)
                left += 1
            if left or path.is_file():
                if not path.exists():
                    left -= 1
                with tempfile.NamedTemporaryFile(
                    dir=cache, prefix="jobpilot-", suffix=".tmp", delete=False
                ) as f:
                    f.write(VECTOR.pack(*v))
                os.replace(f.name, path)
    return [vectors[t] for t in docs], query_vectors


def vectors(home, docs, queries):
    with LOCK:
        try:
            return encode(home, docs, queries)
        except (
            OSError,
            ValueError,
            TypeError,
            OverflowError,
            struct.error,
            subprocess.SubprocessError,
        ):
            return None


def pool(home, exclude=None):
    seen = {exclude} if exclude else set()
    result = []
    for row in grouped(home, "top", LIMIT):
        if row["family"] in seen:
            continue
        seen.add(row["family"])
        result.append(row)
    return result


def recommend(home):
    rows = pool(home)
    if not rows or flag(home, "learning") == "0":
        return rows[:5], False
    prefs = read(home)[1]
    tracks = [
        ALL_TRACKS[k] for k in dict.fromkeys([*prefs.tracks, *prefs.packs]) if k in ALL_TRACKS
    ]
    targets = [t.name + " " + ", ".join(t.focus[:8]) for t in tracks]
    saved = grouped(home, "saved", 5)
    if not saved and not targets:
        return rows[:5], False
    batch = vectors(home, [document(r) for r in rows + saved] + targets, [])
    if batch is None:
        return rows[:5], False
    docs, _ = batch
    split = len(rows) + len(saved)
    examples = docs[len(rows) : split]
    anchors = docs[split:]
    ranked = []
    for row, v in zip(rows, docs[: len(rows)], strict=True):
        matches = [(dot(v, a), t.name) for a, t in zip(anchors, tracks, strict=True)]
        matches.extend((dot(v, a), tr("sem.saved")) for a in examples)
        similarity, label = max(matches)
        boost = min(6, max(0, round((similarity - 0.25) * 10)))
        ranked.append((row["points"] + boost, dict(row, signal=label if boost else "")))
    # Background inference may overlap a save, skip, application or opt-out.
    current = {r["id"] for r in pool(home)}
    if flag(home, "learning") == "0":
        return pool(home)[:5], False
    ranked = [pair for pair in ranked if pair[1]["id"] in current]
    ranked.sort(key=lambda pair: pair[0], reverse=True)
    return [r for _, r in ranked[:5]], True


def search(home, query="", jid=None):
    seed = lookup(home, jid) if jid else None
    if jid is not None and (not seed or seed["status"] not in ("new", "saved")):
        return tr("sem.stale"), None
    rows = pool(home, seed["family"] if seed else None)
    if not rows:
        return tr("sem.empty"), None
    text = document(seed) if seed else query
    docs = [document(r) for r in rows]
    if seed:
        encoded = vectors(home, docs + [text], [])
        batch = (encoded[0][:-1], encoded[0][-1:]) if encoded else None
    else:
        batch = vectors(home, docs, [text])
    terms = {t for t in WORDS.findall(text.casefold()) if len(t) > 1}
    matches = []
    for i, (r, d) in enumerate(zip(rows, docs, strict=True)):
        words = set(WORDS.findall(d.casefold()))
        literal = len(terms & words) / max(1, len(terms))
        sim = dot(batch[0][i], batch[1][0]) if batch else 0
        if seed and batch and sim < 0.48:
            continue
        if sim < 0.30 and literal < (0.18 if seed else 0.5):
            continue
        score = 0.8 * sim + 0.2 * literal if batch else literal
        matches.append((score, r))
    if seed:
        latest = lookup(home, jid)
        if not latest or latest["status"] not in ("new", "saved"):
            return tr("sem.stale"), None
    current = {r["id"] for r in pool(home)}
    matches = [pair for pair in matches if pair[1]["id"] in current]
    if not matches:
        return tr("sem.empty") + ("" if batch else "\n" + tr("sem.basic")), None
    title = tr("sem.related" if seed else "sem.results")
    lines = [title if batch else title + " · " + tr("sem.basic")]
    buttons = []
    for i, (_, r) in enumerate(sorted(matches, key=lambda x: x[0], reverse=True)[:5], 1):
        title = " ".join(r["title"].split())[:84]
        company = " ".join((r["company"] or title).split())[:40]
        lines.append(f"{i}. {title}\n{company} · {r['points']}/100")
        buttons.append([Button(f"{i} · {company}", callback_data=f"pick:{r['id']}")])
    return "\n\n".join(lines + [tr("sem.note")]), Keyboard(buttons)
