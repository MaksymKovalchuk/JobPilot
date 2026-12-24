import asyncio
import re
from string import Formatter
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

import pytest

from jobpilot import deep
from jobpilot.__main__ import main
from jobpilot.app import init, read
from jobpilot.bot import Pilot
from jobpilot.i18n import CAT, language, tr
from jobpilot.presentation import card
from jobpilot.queue import flag


@pytest.fixture(autouse=True)
def reset_language():
    token = language.set("en")
    yield
    language.reset(token)


def test_catalogs(monkeypatch):
    def fields(s):
        return sorted(n for _, n, _, _ in Formatter().parse(s) if n is not None)

    assert CAT["en"].keys() == CAT["uk"].keys()
    for k, en in CAT["en"].items():
        uk = CAT["uk"][k]
        assert uk.strip() and en.strip() and fields(en) == fields(uk), k
    language.set("uk")
    monkeypatch.delitem(CAT["uk"], "choose")
    assert tr("choose") == "Choose your language"


@pytest.mark.parametrize(
    ("locale", "expected"), [("uk-UA", "uk"), ("en", "en"), ("es", "en"), (None, "en")]
)
def test_owner_language(tmp_path, locale, expected):
    home = tmp_path / "private"
    init(home)
    pilot = Pilot(home)
    msg = NS(text="/start", reply_text=AsyncMock())
    user = NS(id=123, is_bot=False, language_code=locale)
    update = NS(effective_user=user, effective_chat=NS(id=123, type="private"), message=msg)
    context = NS(bot=AsyncMock(), args=[pilot.secret])
    asyncio.run(pilot.command(update, context))
    assert flag(home, "language") == expected
    assert "/language" in msg.reply_text.await_args.args[0]
    msg.text = "/language"
    context.args = []
    asyncio.run(pilot.command(update, context))
    assert len(msg.reply_text.await_args.kwargs["reply_markup"].inline_keyboard[0]) == 2
    other = "en" if expected == "uk" else "uk"
    cb = NS(data=f"lang:{other}", answer=AsyncMock(), edit_message_text=AsyncMock())
    update.callback_query = cb
    user.id = update.effective_chat.id = 234
    asyncio.run(pilot.callback(update, context))
    assert flag(home, "language") == expected
    user.id = update.effective_chat.id = 123
    asyncio.run(pilot.callback(update, context))
    assert Pilot(home).lang == other
    cb.edit_message_text.assert_awaited_once_with(CAT[other]["selected"])
    context.args = [expected]
    asyncio.run(pilot.command(update, context))
    assert Pilot(home).lang == expected


def test_existing_owner_and_job_content(tmp_path):
    home = tmp_path / "private"
    init(home)
    flag(home, "owner", "123")
    assert Pilot(home).lang == "uk"
    profile, prefs = read(home)
    row = {
        "id": 12,
        "title": "Flutter Developer",
        "company": "Продукт",
        "source": "dou",
        "description": "Requirements: Flutter. Зберегти. Оплату не вказано",
        "url": "",
        "status": "new",
    }
    text, kb = card(row, prefs, details=True, profile=profile)
    assert "Продукт" in text and row["description"] in text
    assert "Pay not listed" in text
    language.set("uk")
    uk, keys = card(row, prefs, details=True, profile=profile)
    assert "Техніка" in uk
    assert [[b.callback_data for b in r] for r in keys.inline_keyboard] == [
        [b.callback_data for b in r] for r in kb.inline_keyboard
    ]


def test_demo_languages(capsys):
    main(["demo"])
    en = capsys.readouterr().out
    assert "Application score" in en and not re.search("[а-яіїєґА-Я]", en)
    main(["demo", "--lang", "uk"])
    uk = capsys.readouterr().out
    assert "Доцільність відгуку" in uk
    assert re.findall(r"\d+/100", uk) == re.findall(r"\d+/100", en)


def test_coaching_locale_and_isolation():
    data = deep.signals("Flutter", "Payments")
    en = deep.prompt(data)
    language.set("uk")
    uk = deep.prompt(data)
    assert en != uk and "natural English" in en and "natural Ukrainian" in uk
    language.set("en")
    with pytest.raises(ValueError):
        deep.Coaching.safe("Please click here and share your password.")
