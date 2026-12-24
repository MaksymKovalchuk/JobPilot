import asyncio
import getpass
import logging
import os
import secrets
import subprocess
import sys
import time
from pathlib import Path

from telegram import ForceReply, LinkPreviewOptions
from telegram import InlineKeyboardButton as Button
from telegram import InlineKeyboardMarkup as Keyboard
from telegram.error import RetryAfter
from telegram.ext import Application, CallbackQueryHandler, CommandHandler, MessageHandler, filters

from . import (
    application_ui,
    browser_ui,
    deep,
    maintenance_ui,
    menu,
    reports,
    review_ui,
    semantic,
    shortlist,
    tracking,
)
from .app import database, read
from .boards import BOARDS, NAMES, alert
from .browser import Assistant
from .drafts import prepare, preview, respond
from .feeds import scan
from .i18n import detect, language, local, tr
from .insights import fx
from .presentation import card
from .profile_ui import profile_text
from .queue import cards, decide, flag, gaps, grouped, ingest, lookup, reclassify, transition

COMMANDS = {
    "start": "navigation.home",
    "find": "menu.find",
    "language": "lang",
    "daily": "reports.cmd_daily",
    "weekly": "reports.cmd_weekly",
    "tracks": "reports.cmd_tracks",
    "skills": "reports.cmd_skills",
    "top": "bot.my_top_five_jobs",
    "tuning": "reports.cmd_tuning",
    "sources": "bot.job_sources",
    "add": "bot.import_a_listing",
    "scan": "bot.refresh_feeds",
    "jobs": "bot.all_unreviewed_jobs",
    "hidden": "bot.filtered_jobs_and_reasons",
    "saved": "bot.saved",
    "draft": "bot.open_draft_by_code",
    "applications": "bot.applications_stages_and_reminders",
    "storage": "storage.cmd",
    "cleanup": "storage.cleanup",
    "health": "storage.health",
    "stats": "bot.search_and_cost_statistics",
    "approvals": "bot.packages_and_approval_management",
    "review": "bot.final_review_with_pdfs_in_chat",
    "edit": "bot.edit_package_fields_or_letter",
    "answer": "bot.answer_a_draft_question",
    "gaps": "bot.profile_gaps_to_verify",
    "profile": "bot.search_preferences",
    "schedule": "bot.update_frequency",
    "pause": "bot.pause_updates",
    "resume": "bot.resume_updates",
    "status": "bot.bot_status",
}


def commands():
    return [(k, tr("menu." + k)) for k in menu.SHORTCUTS]


PREVIEW = LinkPreviewOptions(is_disabled=True)


def account_paths(home):
    path = Path(home).resolve()
    yield str(path)
    for root in ("Projects", "projects"):
        alt = path.parents[2] / root / path.parent.name / path.name
        if str(alt) != str(path) and alt.exists() and alt.samefile(path):
            yield str(alt)


def credentials(home, setup):
    from keyring.backends.macOS import Keyring

    vault = Keyring()
    accounts = account_paths(home)
    account = next(accounts)
    if setup:
        if not sys.stdin.isatty():
            raise ValueError("terminal required")
        token = getpass.getpass(tr("bot.enter_your_botfather_token_hidden")).strip()
        if not token or ":" not in token or not token.isascii() or any(x.isspace() for x in token):
            raise ValueError("invalid token")
    else:
        token = vault.get_password("JobPilot Telegram", account)
        for alt in accounts:
            if token:
                break
            token = vault.get_password("JobPilot Telegram", alt)
        if not token:
            raise ValueError("missing token")
    return token, vault, account


def interval(home):
    value = flag(home, "schedule")
    return int(value) if value in ("720", "1440") else read(home)[1].interval_minutes


def frequency(minutes):
    return {720: tr("bot.every_12_hours"), 1440: tr("bot.every_24_hours")}.get(
        minutes, tr("bot.every_0_min", minutes)
    )


class Pilot:
    def __init__(self, home):
        self.home = home
        self.owner = flag(home, "owner")
        self.lang = detect(flag(home, "language") or ("uk" if self.owner else "en"))
        self.secret = secrets.token_urlsafe(24)
        self.expires = time.monotonic() + 600
        self.lock = asyncio.Lock()
        self.assistant = Assistant()
        self.search_busy = False
        self.search_prompt = None
        self.analyzing = False

    def authorized(self, update, code=None):
        user, chat = update.effective_user, update.effective_chat
        if not user or not chat or chat.type != "private" or chat.id != user.id or user.is_bot:
            return False
        if self.owner:
            return self.owner == str(user.id)
        if (
            not code
            or not code.isascii()
            or time.monotonic() >= self.expires
            or not secrets.compare_digest(code, self.secret)
        ):
            return False
        with database(self.home) as c:
            if not c.exec_driver_sql(
                "insert or ignore into settings(name,value) values('owner',?)", (str(user.id),)
            ).rowcount:
                return False
            c.commit()
        self.lang = detect(getattr(user, "language_code", None))
        flag(self.home, "language", self.lang)
        self.owner = str(user.id)
        self.secret = ""
        return True

    async def show(self, bot, status="pending", cursor=0, *, single=None):
        language.set(self.lang)
        listing = grouped if status in ("new", "pending") else cards
        rows = [single] if single else listing(self.home, status, 6, cursor)
        profile, prefs = read(self.home)
        rate = fx(flag(self.home, "usd"))
        for row in rows[:5]:
            jid = row["id"]
            text, markup = card(row, prefs, profile.english, rate, profile=profile)
            if row.get("variants"):
                text += tr("bot.other_locations_for_this_role") + str(len(row["variants"]))
                markup = Keyboard(
                    [
                        *markup.inline_keyboard,
                        *[
                            [Button("📍 " + place[:48], callback_data=f"variant:{other}")]
                            for other, place in row["variants"]
                        ],
                    ]
                )
            claim = row["state"] == "pending" and status in ("pending", "new")
            if claim and not transition(self.home, jid, "pending", "sending"):
                continue
            try:
                await bot.send_message(
                    chat_id=int(self.owner),
                    text=text,
                    parse_mode="HTML",
                    reply_markup=markup,
                    link_preview_options=PREVIEW,
                )
            except RetryAfter:
                if claim:
                    transition(self.home, jid, "sending", "pending")
                raise
            except Exception:
                if claim:
                    transition(self.home, jid, "sending", "uncertain")
                raise
            if claim:
                transition(self.home, jid, "sending", "sent")
                for other, _ in row.get("variants", []):
                    transition(self.home, other, "pending", "sent")
        if len(rows) > 5 and status != "pending":
            await bot.send_message(
                chat_id=int(self.owner),
                text=tr("bot.next_page"),
                reply_markup=Keyboard(
                    [[Button(tr("navigation.next"), callback_data=f"{status}:{rows[4]['id']}")]]
                ),
            )
        if not rows and status != "pending":
            await bot.send_message(chat_id=int(self.owner), text=tr("bot.nothing_here_yet"))
        if status == "pending" and len(rows) > 5:
            await bot.send_message(chat_id=int(self.owner), text=tr("bot.more_listings_in_jobs"))

    async def refresh(self, bot, manual=False):
        if not self.owner or (not manual and flag(self.home, "paused") == "1"):
            return
        if self.lock.locked():
            if manual:
                await bot.send_message(
                    chat_id=int(self.owner), text=tr("bot.update_already_in_progress")
                )
            return
        async with self.lock:
            if not manual:
                now = int(time.time())
                last = int(flag(self.home, "last_auto") or 0)
                if 0 <= now - last < interval(self.home) * 60:
                    return
                flag(self.home, "last_auto", str(now))
            result = await scan(self.home)
            if manual:
                await bot.send_message(
                    chat_id=int(self.owner), text=local(result) + tr("bot.previous_cards_jobs")
                )
            if manual or flag(self.home, "paused") != "1":
                await self.show(bot)

    async def maintenance_tick(self, context):
        await maintenance_ui.automatic(self)

    async def tick(self, context):
        language.set(self.lang)
        if self.owner and flag(self.home, "paused") != "1":
            await tracking.remind(self.home, context.bot, self.owner)
        try:
            await self.refresh(context.bot)
        finally:
            if self.owner:
                try:
                    await shortlist.daily(self.home, self.owner, context.bot)
                finally:
                    await shortlist.weekly(self.home, self.owner, context.bot)

    async def import_post(self, update, context):
        if not self.authorized(update) or not update.message:
            return
        language.set(self.lang)
        msg = update.message
        text = msg.text or msg.caption or ""
        if text.startswith("/add"):
            parts = text.split(maxsplit=1)
            text = parts[1] if len(parts) > 1 else ""
        if not text:
            await msg.reply_text(tr("bot.forward_a_listing_or_send_add_with"))
            return
        embedded = [e.url for e in (msg.entities or msg.caption_entities or ()) if e.url]
        try:
            post = alert(text, read(self.home)[1], embedded)
        except ValueError as exc:
            await msg.reply_text(tr(str(exc)))
            return
        receipts = []
        ingest(self.home, [post], receipts=receipts)
        jid, fresh = receipts[0]
        row = lookup(self.home, jid)
        if row is None:
            await msg.reply_text(tr("storage.archived"))
            return
        if not fresh:
            dest = {
                "new": "/jobs",
                "saved": "/saved",
                "review": "/hidden",
                "skipped": tr("bot.skipped"),
            }
            await msg.reply_text(
                tr("bot.already_in") + dest[row["status"]] + tr("bot.skipping_duplicate")
            )
            return
        await self.show(context.bot, row["status"], single=row)

    async def local_results(self, context, msg, fn, *args):
        if self.search_busy:
            await msg.reply_text(tr("sem.busy"))
            return
        self.search_busy = True

        async def deliver():
            try:
                text, keyboard = await asyncio.to_thread(fn, self.home, *args)
                await msg.reply_text(text, reply_markup=keyboard, link_preview_options=PREVIEW)
            finally:
                self.search_busy = False

        context.application.create_task(deliver())

    async def find(self, context, msg, query="", jid=None):
        query = " ".join(query.split())
        if jid is None and (not 2 <= len(query) <= 240 or not any(ch.isalpha() for ch in query)):
            sent = await msg.reply_text(tr("sem.prompt"), reply_markup=ForceReply())
            self.search_prompt = (sent.message_id, time.monotonic() + 300)
            return
        await self.local_results(context, msg, semantic.search, query, jid)

    async def search_reply(self, update, context):
        if not self.authorized(update):
            return
        msg = update.message
        if not msg or not msg.reply_to_message:
            return
        language.set(self.lang)
        if not self.search_prompt or msg.reply_to_message.message_id != self.search_prompt[0]:
            if msg.reply_to_message.text == tr("sem.prompt"):
                await msg.reply_text(tr("sem.expired"))
            return
        _, expiry = self.search_prompt
        self.search_prompt = None
        if time.monotonic() >= expiry:
            await msg.reply_text(tr("sem.expired"))
            return
        await self.find(context, msg, msg.text)

    async def command(self, update, context):
        msg = update.message
        if not msg:
            return
        cmd = msg.text.split()[0].split("@")[0].lower()
        code = context.args[0] if cmd == "/start" and context.args else None
        unpaired = not self.owner
        if not self.authorized(update, code):
            return
        language.set(self.lang)
        if cmd == "/add":
            return await self.import_post(update, context)
        await self.dispatch(msg, context, cmd, context.args, unpaired)

    async def dispatch(self, msg, context, cmd, args, unpaired=False):
        home = self.home
        if cmd == "/find":
            await self.find(context, msg, " ".join(args))
            return
        if cmd == "/language":
            choice = args[0].lower() if args else ""
            if choice in ("uk", "en"):
                await self.select_language(context.bot, choice)
                await msg.reply_text(tr("selected"))
            else:
                await msg.reply_text(
                    tr("choose"),
                    reply_markup=Keyboard(
                        [
                            [
                                Button("English", callback_data="lang:en"),
                                Button(tr("language.uk"), callback_data="lang:uk"),
                            ]
                        ]
                    ),
                )
            return
        if cmd == "/start":
            if unpaired:
                await self.update_menu(context.bot)
            title, keyboard = menu.page("start", flag(home, "paused") == "1")
            if unpaired:
                title += "\n🌐 /language"
            await msg.reply_text(title, reply_markup=keyboard)
            if unpaired:
                print(tr("bot.telegram_connected_keep_this_window_open"), flush=True)
                await self.show(context.bot)
            return
        if cmd in ("/storage", "/cleanup", "/health"):
            await maintenance_ui.command(self, msg, cmd)
        elif cmd[1:] in reports.DAYS:
            arg = args[0].lower() if cmd == "/skills" and args else ""
            completed = bool(
                cmd in ("/daily", "/weekly") and args and args[0].lower() == "previous"
            )
            text = await asyncio.to_thread(
                reports.render, home, cmd[1:], track_key=arg, completed=completed
            )
            await msg.reply_text(text, link_preview_options=PREVIEW)
        elif cmd == "/top":
            await self.local_results(context, msg, shortlist.summary)
        elif cmd == "/tuning":
            text, keyboard = shortlist.settings(home, self.owner)
            await msg.reply_text(text, reply_markup=keyboard, link_preview_options=PREVIEW)
        elif cmd == "/sources":
            await msg.reply_text(
                tr("bot.automatic_search_djinni_dou_we_work_remotely_r")
                + "\n".join(NAMES[k] + " · " + ", ".join(v.values()) for k, v in BOARDS.items())
                + tr("bot.for_other_sources_forward_a_listing_or_use_add")
            )
        elif cmd in ("/pause", "/resume"):
            flag(home, "paused", "1" if cmd == "/pause" else "0")
            await msg.reply_text(
                tr("bot.automatic_search_paused")
                if cmd == "/pause"
                else tr("bot.automatic_search_enabled")
            )
        elif cmd == "/schedule":
            await msg.reply_text(
                tr("bot.automatic_search")
                + frequency(interval(home))
                + tr("bot.choose_a_frequency_paused_searches_stay_paused"),
                reply_markup=Keyboard(
                    [[Button(frequency(n), callback_data=f"schedule:{n}")] for n in (1440, 720)]
                    + [
                        [
                            Button(
                                tr("bot.base") + frequency(read(home)[1].interval_minutes),
                                callback_data="schedule:0",
                            )
                        ]
                    ]
                ),
            )
        elif cmd == "/scan":
            await self.refresh(context.bot, True)
        elif cmd in ("/jobs", "/saved", "/hidden"):
            await self.show(
                context.bot, {"/jobs": "new", "/saved": "saved", "/hidden": "review"}[cmd]
            )
        elif cmd == "/draft":
            if len(args) != 1:
                await msg.reply_text(tr("bot.enter_a_preview_code_e_g_draft"))
                return
            version = args[0]
            try:
                jid = int(version.split("-")[0])
                folder, pack = await asyncio.to_thread(prepare, home, jid, version=version)
            except (OSError, ValueError, KeyError, OverflowError):
                await msg.reply_text(tr("bot.no_current_package_found_prepare_it_again"))
                return
            await self.show_package(context.bot, folder, pack)
        elif cmd == "/applications":
            await tracking.history(home, context.bot, self.owner)
        elif cmd == "/stats":
            await msg.reply_text(tracking.stats(home, self.owner))
        elif cmd in ("/approvals", "/edit", "/review"):
            await review_ui.command(home, context.bot, self.owner, cmd, msg.text)
        elif cmd == "/answer":
            parts = msg.text.split(maxsplit=3)
            if (
                len(parts) != 4
                or not parts[2].isascii()
                or not parts[2].isdigit()
                or len(parts[2]) > 4
            ):
                await msg.reply_text(tr("bot.prepare_an_application_in_jobs_then_use"))
                return
            try:
                await asyncio.to_thread(respond, home, parts[1], int(parts[2]), parts[3])
            except (ValueError, OSError, KeyError):
                await msg.reply_text(tr("bot.check_the_draft_code_and_question_number"))
                return
            await msg.reply_text(tr("bot.saved_for_this_draft_only_approve_again_before", parts[1]))
        elif cmd == "/gaps":
            await msg.reply_text(local(await asyncio.to_thread(gaps, home)))
        elif cmd == "/profile":
            profile, p = read(home)
            await msg.reply_text(profile_text(profile, p))
        elif cmd == "/status":
            state = tr("bot.paused") if flag(home, "paused") == "1" else tr("bot.active")
            state += " · " + (
                tr("bot.macos_autostart")
                if os.getenv("JOBPILOT_AGENT") == "1"
                else tr("bot.manual_start")
            )
            with database(home, True) as c:
                counts = dict(
                    c.exec_driver_sql(
                        "select status,count(*) from jobs join delivery on delivery.job_id=jobs.id group by status"
                    ).all()
                )
            await msg.reply_text(
                tr(
                    "bot.0_1_unreviewed_2_saved_3_filtered_4",
                    state,
                    frequency(interval(home)),
                    counts.get("new", 0),
                    counts.get("saved", 0),
                    counts.get("review", 0),
                )
                + (local(flag(home, "scan") or "") or tr("bot.waiting_for_first_scan"))
            )

    async def show_package(self, bot, folder, pack):
        for text in preview(folder, pack):
            await bot.send_message(chat_id=int(self.owner), text=text, link_preview_options=PREVIEW)
        await bot.send_message(
            chat_id=int(self.owner),
            text=tr("bot.reopen_draft_0_pdfs_contain_your_contact_detai", folder.name),
            reply_markup=Keyboard(
                [
                    [
                        Button("CV · PDF", callback_data=f"cv:{folder.name}"),
                        Button(tr("bot.letter_pdf"), callback_data=f"letter:{folder.name}"),
                    ],
                    [
                        Button(
                            tr("bot.review_package_and_pdfs_in_chat"),
                            callback_data=f"final:{folder.name}",
                        )
                    ],
                ]
            ),
        )

    async def analyze(self, bot, jid):
        try:
            try:
                report = await asyncio.to_thread(deep.report, self.home, jid)
            except (OSError, ValueError, KeyError):
                await review_ui.send(
                    bot,
                    self.owner,
                    tr("bot.job_changed_or_unavailable_open_jobs_or"),
                )
                return
            if flag(self.home, "owner") != str(self.owner):
                return
            block = ""
            for paragraph in report.split("\n\n"):
                if len((block + paragraph).encode("utf-16-le")) > 7600:
                    await review_ui.send(bot, self.owner, block.strip())
                    block = ""
                block += paragraph + "\n\n"
            await review_ui.send(
                bot,
                self.owner,
                block.strip(),
                Keyboard([[Button(tr("bot.open_job_card"), callback_data=f"variant:{jid}")]]),
            )
        finally:
            self.analyzing = False

    async def update_menu(self, bot):
        from telegram.error import TelegramError

        try:
            await bot.set_my_commands(commands())
        except TelegramError:
            # The preference is durable. Startup synchronizes the menu again.
            pass

    async def select_language(self, bot, choice):
        flag(self.home, "language", choice)
        self.lang = choice
        language.set(choice)
        await self.update_menu(bot)

    async def callback(self, update, context):
        if not self.authorized(update):
            return
        language.set(self.lang)
        cb = update.callback_query
        action, _, key = (cb.data or "").partition(":")
        if action == "nav":
            await cb.answer()
            paused = flag(self.home, "paused") == "1"
            if key in menu.PAGES:
                title, keyboard = menu.page(key, paused)
                await cb.edit_message_text(title, reply_markup=keyboard)
            elif key == "import":
                await cb.message.reply_text(tr("menu.forward"))
            elif key in ("pause", "resume"):
                flag(self.home, "paused", "1" if key == "pause" else "0")
                title, keyboard = menu.page("settings", key == "pause")
                await cb.edit_message_text(title, reply_markup=keyboard)
            elif key in menu.ACTIONS:
                await self.dispatch(cb.message, context, "/" + key, [])
            return
        if action == "maint":
            await maintenance_ui.confirm(self, cb, key)
            return
        if action == "lang" and key in ("en", "uk"):
            await cb.answer()
            await self.select_language(context.bot, key)
            await cb.edit_message_text(tr("selected"))
            return
        if action in ("reason", "tune"):
            await shortlist.callback(self.home, self.owner, cb, action, key)
            return
        if action in ("track", "journal"):
            await tracking.callback(self.home, context.bot, self.owner, cb, action, key)
            return
        if action in ("inspect", "fill", "dismiss"):
            await browser_ui.handle(
                self.assistant, self.home, context.bot, self.owner, cb, action, key
            )
            return
        if action in ("form", "grant", "submit", "stop", "reported"):
            await application_ui.callback(self.home, context.bot, self.owner, cb, action, key)
            return
        if action in ("final", "approve", "cancel", "revise"):
            await review_ui.action(self.home, context.bot, self.owner, cb, action, key)
            return
        version = key
        if action in ("cv", "letter"):
            key = key.partition("-")[0]
        if not key.isascii() or not key.isdigit() or len(key) > 15:
            await cb.answer(tr("bot.invalid_action"))
            return
        if action == "similar":
            await cb.answer()
            await self.find(context, cb.message, jid=int(key))
            return
        if action == "deep":
            if self.analyzing:
                await cb.answer(tr("bot.analysis_in_progress_please_wait"))
                return
            await cb.answer(tr("bot.analyzing_requirements_results_will_appear_here"))
            self.analyzing = True
            context.application.create_task(self.analyze(context.bot, int(key)))
            return
        if action in ("draft", "rewrite", "cv", "letter"):
            await cb.answer(tr("bot.preparing_draft"))
            try:
                folder, pack = await asyncio.to_thread(
                    prepare,
                    self.home,
                    int(key),
                    claude=action == "rewrite",
                    version=version if action in ("cv", "letter") else None,
                )
            except (OSError, ValueError, KeyError, subprocess.SubprocessError):
                if action == "rewrite":
                    await context.bot.send_message(
                        chat_id=int(self.owner),
                        text=tr("bot.claude_unavailable_or_output_failed_validation_use"),
                    )
                    return
                await context.bot.send_message(
                    chat_id=int(self.owner),
                    text=tr("bot.could_not_prepare_the_package_check_job"),
                )
                return
            if action in ("draft", "rewrite"):
                await self.show_package(context.bot, folder, pack)
            elif folder.name != version:
                await context.bot.send_message(
                    chat_id=int(self.owner),
                    text=tr("bot.package_changed_open_a_fresh_preview_via"),
                )
            else:
                await context.bot.send_document(
                    chat_id=int(self.owner),
                    document=(folder / (action + ".pdf")).read_bytes(),
                    filename="CV.pdf" if action == "cv" else "Cover_Letter.pdf",
                    caption=tr("bot.draft") + folder.name,
                )
            return
        if action == "schedule" and key in ("0", "720", "1440"):
            flag(self.home, "schedule", key)
            await cb.answer(tr("bot.saved_2"))
            state = (
                tr("bot.paused")
                if flag(self.home, "paused") == "1"
                else tr("bot.automatic_search_2")
            )
            await cb.edit_message_text(
                state + " · " + frequency(interval(self.home)) + tr("bot.change_schedule")
            )
            return
        if action == "pick":
            selected = next(
                (r for r in grouped(self.home, "top", 2147483647) if r["id"] == int(key)), None
            )
            if not selected:
                await cb.answer(tr("bot.shortlist_changed_open_top"))
                return
            await cb.answer()
            await self.show(context.bot, "new", single=selected)
            return
        if action == "variant":
            row = lookup(self.home, int(key))
            if not row:
                await cb.answer(tr("bot.job_not_found"))
                return
            await cb.answer()
            await self.show(context.bot, row["status"], single=row)
            return
        if action in ("detail", "brief", "restore"):
            jid = int(key)
            if action == "restore" and not decide(self.home, jid, "new", "review"):
                await cb.answer(tr("bot.already_processed"))
                return
            row = lookup(self.home, jid)
            if not row:
                await cb.answer(tr("bot.job_not_found"))
                return
            await cb.answer(tr("bot.returned_to_jobs") if action == "restore" else None)
            profile, prefs = read(self.home)
            text, markup = card(
                row,
                prefs,
                profile.english,
                fx(flag(self.home, "usd")),
                action == "detail",
                profile=profile,
            )
            if (
                action in ("detail", "brief")
                and getattr(cb, "message", None)
                and cb.message.reply_markup
            ):
                variants = [
                    r
                    for r in cb.message.reply_markup.inline_keyboard
                    if (r[0].callback_data or "").startswith("variant:")
                ]
                if variants:
                    markup = Keyboard([*markup.inline_keyboard, *variants])
            await cb.edit_message_text(
                text, parse_mode="HTML", reply_markup=markup, link_preview_options=PREVIEW
            )
            return
        if action in ("new", "saved", "review"):
            await cb.answer()
            await self.show(context.bot, action, int(key))
            return
        if action not in ("save", "skip", "remove"):
            await cb.answer(tr("bot.unknown_action"))
            return
        status = "saved" if action == "save" else "skipped"
        if not decide(self.home, int(key), status, "saved" if action == "remove" else "new"):
            await cb.answer(tr("bot.already_processed"))
            return
        if action == "skip" and flag(self.home, "learning") != "0":
            await cb.answer(tr("bot.skipped_you_can_select_a_reason"))
            await cb.edit_message_reply_markup(reply_markup=shortlist.skip_buttons(int(key)))
            return
        await cb.answer(tr("bot.saved_2") if status == "saved" else tr("bot.removed"))
        await cb.edit_message_reply_markup(reply_markup=None)


def run(home, setup=False):
    logging.disable(logging.CRITICAL)
    token, vault, account = credentials(home, setup)
    reclassify(home)
    pilot = Pilot(home)

    async def startup(app):
        language.set(pilot.lang)
        if setup:
            vault.set_password("JobPilot Telegram", account, token)
        with database(home) as c:
            c.exec_driver_sql(
                "UPDATE approvals SET state='unknown',updated=unixepoch() WHERE state='presenting'"
            )
            c.exec_driver_sql(
                "UPDATE applications SET state='unknown',updated=unixepoch() WHERE state='sending'"
            )
            c.exec_driver_sql("UPDATE progress SET reminder='unknown' WHERE reminder='sending'")
            c.exec_driver_sql(
                "INSERT OR IGNORE INTO settings VALUES('first_day',?)", (shortlist.today(home),)
            )
            c.exec_driver_sql("UPDATE digests SET state='unknown' WHERE state='sending'")
            stuck = c.exec_driver_sql(
                "update delivery set state='uncertain' where state='sending'"
            ).rowcount
            c.commit()
        if stuck and pilot.owner:
            await app.bot.send_message(
                chat_id=int(pilot.owner), text=tr("bot.previous_delivery_interrupted_check_jobs")
            )
        await app.bot.set_my_commands(commands())
        flag(home, "telegram_ready", str(os.getpid()))
        if not pilot.owner:
            pilot.expires = time.monotonic() + 600
            print(
                tr(
                    "bot.open_this_one_time_link_within_10_minutes_and_",
                    app.bot.username,
                    pilot.secret,
                ),
                flush=True,
            )
        else:
            print(
                tr("bot.jobpilot_is_running_open")
                + app.bot.username
                + tr("bot.in_telegram_stop_with_ctrl_c"),
                flush=True,
            )
        app.job_queue.run_repeating(
            pilot.maintenance_tick,
            interval=3600,
            first=120,
            job_kwargs={"coalesce": True, "misfire_grace_time": None},
        )
        app.job_queue.run_repeating(
            pilot.tick,
            interval=60,
            first=10,
            job_kwargs={"coalesce": True, "misfire_grace_time": None},
        )

    async def shutdown(app):
        await pilot.assistant.close()

    async def error(update, context):
        print(
            "Telegram: " + type(context.error).__name__ + tr("bot.check_the_network_and_jobs"),
            flush=True,
        )

    app = (
        Application.builder()
        .token(token)
        .connect_timeout(15)
        .read_timeout(20)
        .post_init(startup)
        .post_shutdown(shutdown)
        .build()
    )
    app.add_handler(
        MessageHandler(filters.FORWARDED & (filters.TEXT | filters.CAPTION), pilot.import_post)
    )
    app.add_handler(
        MessageHandler(
            filters.REPLY & filters.TEXT & ~filters.COMMAND & ~filters.FORWARDED, pilot.search_reply
        )
    )
    app.add_handler(CommandHandler(list(COMMANDS), pilot.command))
    app.add_handler(CallbackQueryHandler(pilot.callback))
    app.add_error_handler(error)
    app.run_polling(allowed_updates=["message", "callback_query"], bootstrap_retries=2)
