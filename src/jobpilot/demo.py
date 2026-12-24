"""Exercise the real shortlist and Telegram formatter without a bot or user data."""

import re
from html import unescape
from pathlib import Path
from tempfile import TemporaryDirectory

from .app import init, read
from .feeds import Post
from .presentation import card
from .queue import cards, decide, ingest


def preview():
    with TemporaryDirectory(prefix="jobpilot-demo-") as folder:
        home = Path(folder) / "private"
        init(home)
        profile, prefs = read(home)
        profile.skills = ["Flutter", "Dart", "REST", "BLoC"]
        profile.english = "B2"
        profile.years = {"Flutter": 4}
        (home / "profile.json").write_text(profile.model_dump_json())
        post = Post(
            "dou",
            "101",
            "",
            "Flutter Product Engineer",
            "Example Studio",
            "Remote worldwide. Build a mobile payments app. Own features from discovery to release. "
            "Requirements: Flutter, Dart, REST, BLoC and English B2. Nice to have: Swift.",
        )
        ingest(home, [post])
        ingest(home, [post])
        rows = cards(home, "new")
        if len(rows) != 1:
            raise ValueError("Unexpected demo queue")
        row = rows[0]
        message, keys = card(row, prefs, profile=profile)
        decide(home, row["id"], "saved")
        if len(cards(home, "saved")) != 1 or cards(home, "new"):
            raise ValueError("Unexpected demo state")
        return message, [[b.text for b in line] for line in keys.inline_keyboard]


def run():
    message, buttons = preview()
    return "\n".join(
        [
            "JOBPILOT  /  OFFLINE DEMO",
            "2 imports → 1 listing",
            "",
            unescape(re.sub("<[^>]+>", "", message)),
            "",
            *["   ·   ".join(line) for line in buttons],
            "",
            "Saved locally in the demo. Temporary workspace removed.",
        ]
    )
