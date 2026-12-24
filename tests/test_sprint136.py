"""Language-neutral state, catalog integrity and backwards compatibility."""

import ast
import json
import re
from string import Formatter

import pytest

from jobpilot import applications, approvals, bot, i18n, menu, personal, tracking
from jobpilot.advice import review
from jobpilot.app import database, init, read
from jobpilot.feeds import Post
from jobpilot.geography import FilterReason
from jobpilot.insights import analyse
from jobpilot.queue import ingest, lookup


@pytest.fixture(autouse=True)
def language_scope():
    token = i18n.language.set("en")
    yield
    i18n.language.reset(token)


def unique(pairs):
    assert len(dict(pairs)) == len(pairs), "duplicate translation ID"
    return dict(pairs)


def test_catalog_contract():
    catalogs = [
        json.loads((i18n.ROOT / f"{lang}.json").read_text(), object_pairs_hook=unique)
        for lang in ("en", "uk", "legacy")
    ]
    en, uk, old = catalogs
    assert en.keys() == uk.keys() and old.keys() <= uk.keys()
    for key in en:
        assert re.fullmatch(r"[a-z_][a-z_0-9]*(?:\.[a-z_0-9]+)*", key), key

        def fields(template):
            return sorted(
                (k, spec, conv) for _, k, spec, conv in Formatter().parse(template) if k is not None
            )

        assert fields(en[key]) == fields(uk[key]), key
        if key in old:
            assert fields(old[key]) == fields(en[key]), key
    for mapping in (
        applications.STATUS,
        approvals.LABELS,
        tracking.STAGES,
        personal.REASONS,
        bot.COMMANDS,
        personal.TAG_LABELS,
    ):
        assert set(mapping.values()) <= en.keys(), set(mapping.values()) - en.keys()
    assert {"menu." + name for name in set(menu.PAGES) | menu.ACTIONS} <= en.keys()


def test_static_translation_calls():
    for file in i18n.ROOT.parent.rglob("*.py"):
        for node in ast.walk(ast.parse(file.read_text())):
            if not isinstance(node, ast.Call) or not node.args:
                continue
            func = getattr(node.func, "id", None)
            if func not in {"tr", "stored", "Button"}:
                continue
            key = node.args[0]
            for part in ast.walk(key):
                if not isinstance(part, ast.Constant) or not isinstance(part.value, str):
                    continue
                assert not re.search("[а-яА-ЯіїєґІЇЄҐ]", part.value), (file, node.lineno)
            if isinstance(key, ast.Constant) and func != "Button":
                catalog = i18n.CAT["en"] if func == "tr" else i18n._FROZEN
                assert key.value in catalog, (file, node.lineno, key.value)


@pytest.mark.parametrize("lang", ["en", "uk"])
def test_behavior_ignores_translation_changes(tmp_path, monkeypatch, lang):
    h = tmp_path / "private"
    init(h)
    profile, prefs = read(h)
    prefs.exclude_us_local = True
    prefs.modes = ["remote"]
    i18n.language.set(lang)
    monkeypatch.setitem(i18n.CAT[lang], "filter.office_only", "Changed office wording")
    monkeypatch.setitem(i18n.CAT[lang], "lang.preferred", "optional wording")
    title = "Flutter Developer"
    text = "Office only in Seattle. Flutter Dart. English C1 preferred."
    a = analyse(title, text, prefs, place="Seattle")
    result = review(title, text, profile, prefs, a, "Seattle")
    assert a.filter_reason == FilterReason.US_OFFICE and a.english_optional
    assert result.conditions.location_rank == -1 and result.priority == 0
    assert not any(x.startswith("English") for x in result.match.verify)
    assert i18n.persisted("Ця платформа потребує ручної подачі.") == i18n.tr(
        "applications.this_platform_requires_manual_submission"
    )
    assert (
        i18n.tr(applications.STATUS["preview"])
        == {"uk": "Очікує дозволу на передачу", "en": "Awaiting transfer approval"}[lang]
    )


def test_language_switch_preserves_storage(tmp_path):
    h = tmp_path / "private"
    init(h)
    post = Post(
        "dou",
        "job:1",
        "",
        "Flutter Developer",
        "Example",
        "Remote Spain. Flutter Dart. 5 years of Flutter experience. English C1.",
    )
    snapshots = []
    for lang in ("en", "uk"):
        i18n.language.set(lang)
        ingest(h, [post])
        from jobpilot.queue import reclassify

        reclassify(h)
        assert i18n.language.get() == lang
        with database(h, True) as c:
            snapshots.append(
                c.exec_driver_sql("select tier,points,tags,explanation from recommendations").one()
            )
    assert snapshots[0] == snapshots[1]
    i18n.language.set("en")
    assert not re.search("[а-яА-Яіїєґ]", i18n.local(lookup(h, 1)["explanation"]))


def test_employer_labels_are_not_translated():
    from jobpilot.application_ui import pending_label

    for label in (
        "Меню",
        "application.status.preview",
        "greenhouse.check_required_contact_fields_and_resume",
    ):
        assert pending_label({"employer_label": label}) == label
    assert pending_label("Звір обов’язкові контакти й поле резюме") == i18n.tr(
        "greenhouse.check_required_contact_fields_and_resume"
    )


def test_legacy_text_and_drift(monkeypatch):
    old = i18n.stored("advice.strong_fit")
    monkeypatch.setitem(i18n.CAT["uk"], "advice.strong_fit", "Changed")
    with i18n.storage_locale():
        assert i18n.tr("advice.strong_fit") == old
    assert (
        i18n.local(i18n.stored("experience.required", "Flutter", 2, "4"))
        == "Flutter 2+ yrs (required 4+)"
    )
    assert i18n.local(i18n.stored("score.base", 52, 79)) == "Base 52 · priority cap 79"
    assert i18n.local(i18n.stored("score.adjustment", -2)) == "Preference -2 · "
    assert not re.search(
        "[а-яА-Яіїєґ]", i18n.local(i18n.stored("score.track_detail", 10, 5, 0, 3, 4))
    )
