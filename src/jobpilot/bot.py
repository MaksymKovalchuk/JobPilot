import asyncio
import getpass
import logging
import os
import secrets
import subprocess
import sys
import time
from pathlib import Path

from telegram import InlineKeyboardButton as Button
from telegram import InlineKeyboardMarkup as Keyboard
from telegram import LinkPreviewOptions
from telegram.error import RetryAfter
from telegram.ext import Application, CallbackQueryHandler, CommandHandler, MessageHandler, filters

from . import application_ui, browser_ui, deep, review_ui, shortlist, tracking
from .app import database, read
from .boards import BOARDS, NAMES, alert
from .browser import Assistant
from .drafts import prepare, preview, respond
from .feeds import scan
from .insights import fx
from .presentation import card
from .queue import cards, decide, flag, gaps, grouped, ingest, lookup, reclassify, transition

COMMANDS = {
    "start": "Меню",
    "top": "Моя добірка до 5 вакансій",
    "tuning": "Вподобання й щоденна добірка",
    "sources": "Джерела вакансій",
    "add": "Імпорт оголошення",
    "scan": "Оновити стрічки",
    "jobs": "Усі нерозглянуті",
    "hidden": "Відсіяні з поясненнями",
    "saved": "Збережені",
    "draft": "Відкрити чернетку за кодом",
    "applications": "Заявки, етапи та нагадування",
    "stats": "Статистика пошуку й витрат",
    "approvals": "Пакети й відкликання згоди",
    "review": "Фінальний перегляд із PDF у чаті",
    "edit": "Змінити поля або лист пакета",
    "answer": "Уточнення до чернетки",
    "gaps": "Що уточнити в профілі",
    "profile": "Параметри пошуку",
    "schedule": "Частота автооновлення",
    "pause": "Пауза автооновлення",
    "resume": "Увімкнути автооновлення",
    "status": "Стан бота",
}
HELP = "JobPilot · Пошук вакансій\n\n" + "\n".join(
    f"/{k} — {v}" for k, v in COMMANDS.items() if k != "start"
)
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
        token = getpass.getpass("Встав токен BotFather (введення приховане): ").strip()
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
    return {720: "кожні 12 год", 1440: "кожні 24 год"}.get(minutes, f"кожні {minutes} хв")


class Pilot:
    def __init__(self, home):
        self.home = home
        self.owner = flag(home, "owner")
        self.secret = secrets.token_urlsafe(24)
        self.expires = time.monotonic() + 600
        self.lock = asyncio.Lock()
        self.assistant = Assistant()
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
        self.owner = str(user.id)
        self.secret = ""
        return True

    async def show(self, bot, status="pending", cursor=0, *, single=None):
        listing = grouped if status in ("new", "pending") else cards
        rows = [single] if single else listing(self.home, status, 6, cursor)
        profile, prefs = read(self.home)
        rate = fx(flag(self.home, "usd"))
        for row in rows[:5]:
            jid = row["id"]
            text, markup = card(row, prefs, profile.english, rate, profile=profile)
            if row.get("variants"):
                text += "\n🌐 Інші локації цієї ролі · " + str(len(row["variants"]))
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
                text="Наступна сторінка",
                reply_markup=Keyboard(
                    [[Button("Далі", callback_data=f"{status}:{rows[4]['id']}")]]
                ),
            )
        if not rows and status != "pending":
            await bot.send_message(chat_id=int(self.owner), text="Тут поки порожньо.")
        if status == "pending" and len(rows) > 5:
            await bot.send_message(chat_id=int(self.owner), text="Більше вакансій у /jobs")

    async def refresh(self, bot, manual=False):
        if not self.owner or (not manual and flag(self.home, "paused") == "1"):
            return
        if self.lock.locked():
            if manual:
                await bot.send_message(chat_id=int(self.owner), text="Оновлення вже триває.")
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
                    chat_id=int(self.owner), text=result + "\nПопередні картки — /jobs"
                )
            if manual or flag(self.home, "paused") != "1":
                await self.show(bot)

    async def tick(self, context):
        if self.owner and flag(self.home, "paused") != "1":
            await tracking.remind(self.home, context.bot, self.owner)
        await self.refresh(context.bot)
        if self.owner:
            await shortlist.daily(self.home, self.owner, context.bot)

    async def import_post(self, update, context):
        if not self.authorized(update) or not update.message:
            return
        msg = update.message
        text = msg.text or msg.caption or ""
        if text.startswith("/add"):
            parts = text.split(maxsplit=1)
            text = parts[1] if len(parts) > 1 else ""
        if not text:
            await msg.reply_text(
                "Перешли текст одного оголошення або надішли /add, назву та опис одним повідомленням. Можна додати прямий лінк. Прибери приватні дані."
            )
            return
        embedded = [e.url for e in (msg.entities or msg.caption_entities or ()) if e.url]
        try:
            post = alert(text, read(self.home)[1], embedded)
        except ValueError as exc:
            await msg.reply_text(str(exc))
            return
        receipts = []
        ingest(self.home, [post], receipts=receipts)
        jid, fresh = receipts[0]
        row = lookup(self.home, jid)
        if not fresh:
            dest = {"new": "/jobs", "saved": "/saved", "review": "/hidden", "skipped": "пропущених"}
            await msg.reply_text("Уже є серед " + dest[row["status"]] + ". Повторно не додаю.")
            return
        await self.show(context.bot, row["status"], single=row)

    async def command(self, update, context):
        msg = update.message
        if not msg:
            return
        cmd = msg.text.split()[0].split("@")[0].lower()
        code = context.args[0] if cmd == "/start" and context.args else None
        unpaired = not self.owner
        if not self.authorized(update, code):
            return
        home = self.home
        if cmd == "/start":
            await msg.reply_text(HELP)
            if unpaired:
                print("Telegram підключено. Залиш це вікно відкритим.", flush=True)
                await self.show(context.bot)
            return
        if cmd in ("/top", "/tuning"):
            text, keyboard = (
                shortlist.summary(home) if cmd == "/top" else shortlist.settings(home, self.owner)
            )
            await msg.reply_text(text, reply_markup=keyboard, link_preview_options=PREVIEW)
        elif cmd == "/sources":
            await msg.reply_text(
                "Автопошук · Djinni, DOU, We Work Remotely, Remotive, Jobicy\n"
                + "\n".join(NAMES[k] + " · " + ", ".join(v.values()) for k, v in BOARDS.items())
                + "\n\nДля інших джерел перешли одне оголошення або використай /add. Остання перевірка — /status"
            )
        elif cmd == "/add":
            await self.import_post(update, context)
        elif cmd in ("/pause", "/resume"):
            flag(home, "paused", "1" if cmd == "/pause" else "0")
            await msg.reply_text(
                "Автопошук призупинено." if cmd == "/pause" else "Автопошук увімкнено."
            )
        elif cmd == "/schedule":
            await msg.reply_text(
                "Автопошук · "
                + frequency(interval(home))
                + "\nВибери частоту. Пауза зберігається.",
                reply_markup=Keyboard(
                    [[Button(frequency(n), callback_data=f"schedule:{n}")] for n in (1440, 720)]
                    + [
                        [
                            Button(
                                "Базово · " + frequency(read(home)[1].interval_minutes),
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
            if len(context.args) != 1:
                await msg.reply_text("Вкажи код із перегляду, наприклад /draft 12-abcdef123456")
                return
            version = context.args[0]
            try:
                jid = int(version.split("-")[0])
                folder, pack = await asyncio.to_thread(prepare, home, jid, version=version)
            except (OSError, ValueError, KeyError, OverflowError):
                await msg.reply_text(
                    "Не знайдено актуального пакета. Підготуй його знову через /jobs або /saved."
                )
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
                await msg.reply_text(
                    "Підготуй відгук у /jobs. Потім /answer код_пакета номер текст"
                )
                return
            try:
                await asyncio.to_thread(respond, home, parts[1], int(parts[2]), parts[3])
            except (ValueError, OSError, KeyError):
                await msg.reply_text(
                    "Перевір код і номер питання в актуальній чернетці. До 900 символів."
                )
                return
            await msg.reply_text(
                f"Збережено тільки для цієї чернетки. Потрібне нове підтвердження. Перегляд із PDF у чаті — /review {parts[1]}"
            )
        elif cmd == "/gaps":
            await msg.reply_text(await asyncio.to_thread(gaps, home))
        elif cmd == "/profile":
            profile, p = read(home)
            pay = (
                f"{p.pay.minimum} {p.pay.currency} {p.pay.basis}/{p.pay.period}"
                if p.pay
                else "уточнити"
            )
            await msg.reply_text(
                f"{profile.title} · English {profile.english}\n{p.work_country or '?'} · {', '.join(p.modes)} · {pay}\nРелокація по світу: {'так' if p.relocation_worldwide else 'уточнити'}\n"
                + ("США · офіс і US-only у /hidden\n" if p.exclude_us_local else "")
                + "\n".join(p.roles)
            )
        elif cmd == "/status":
            state = "Пауза" if flag(home, "paused") == "1" else "Активний"
            state += " · " + (
                "автозапуск macOS" if os.getenv("JOBPILOT_AGENT") == "1" else "ручний запуск"
            )
            with database(home, True) as c:
                counts = dict(
                    c.exec_driver_sql("select status,count(*) from jobs group by status").all()
                )
            await msg.reply_text(
                f"{state} · {frequency(interval(home))}\nНерозглянуті: {counts.get('new', 0)} · Збережені: {counts.get('saved', 0)} · Відсіяні: {counts.get('review', 0)}\n"
                + (flag(home, "scan") or "Очікую першого сканування")
            )

    async def show_package(self, bot, folder, pack):
        for text in preview(folder, pack):
            await bot.send_message(chat_id=int(self.owner), text=text, link_preview_options=PREVIEW)
        await bot.send_message(
            chat_id=int(self.owner),
            text=f"Відкрити повторно · /draft {folder.name}\nPDF містять твої контакти. Вибери документ для перегляду в цьому чаті.",
            reply_markup=Keyboard(
                [
                    [
                        Button("CV · PDF", callback_data=f"cv:{folder.name}"),
                        Button("Лист · PDF", callback_data=f"letter:{folder.name}"),
                    ],
                    [Button("Перевірити пакет і PDF у чаті", callback_data=f"final:{folder.name}")],
                ]
            ),
        )

    async def analyze(self, bot, jid):
        try:
            try:
                report = await asyncio.to_thread(deep.report, self.home, jid)
            except (OSError, ValueError, KeyError):
                await review_ui.send(
                    bot, self.owner, "Вакансія змінилась або недоступна. Відкрий /jobs чи /saved."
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
                Keyboard([[Button("Відкрити картку", callback_data=f"variant:{jid}")]]),
            )
        finally:
            self.analyzing = False

    async def callback(self, update, context):
        if not self.authorized(update):
            return
        cb = update.callback_query
        action, _, key = (cb.data or "").partition(":")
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
            await cb.answer("Некоректна дія")
            return
        if action == "deep":
            if self.analyzing:
                await cb.answer("Аналіз уже триває. Зачекай на результат.")
                return
            await cb.answer("Аналізую вимоги. Результат надійде сюди.")
            self.analyzing = True
            context.application.create_task(self.analyze(context.bot, int(key)))
            return
        if action in ("draft", "rewrite", "cv", "letter"):
            await cb.answer("Готую чернетку…")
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
                        text="Claude недоступний або текст не пройшов перевірку. Локальна версія доступна через «Підготувати відгук».",
                    )
                    return
                await context.bot.send_message(
                    chat_id=int(self.owner),
                    text="Не вдалося підготувати пакет. Перевір статус вакансії, каталог фактів та PDF.",
                )
                return
            if action in ("draft", "rewrite"):
                await self.show_package(context.bot, folder, pack)
            elif folder.name != version:
                await context.bot.send_message(
                    chat_id=int(self.owner),
                    text="Пакет змінився. Відкрий новий перегляд через /jobs або /saved.",
                )
            else:
                await context.bot.send_document(
                    chat_id=int(self.owner),
                    document=(folder / (action + ".pdf")).read_bytes(),
                    filename="CV.pdf" if action == "cv" else "Cover_Letter.pdf",
                    caption="Чернетка · " + folder.name,
                )
            return
        if action == "schedule" and key in ("0", "720", "1440"):
            flag(self.home, "schedule", key)
            await cb.answer("Збережено")
            state = "Пауза" if flag(self.home, "paused") == "1" else "Автопошук"
            await cb.edit_message_text(
                state + " · " + frequency(interval(self.home)) + "\nЗмінити /schedule"
            )
            return
        if action == "pick":
            selected = next(
                (r for r in grouped(self.home, "top", 2147483647) if r["id"] == int(key)), None
            )
            if not selected:
                await cb.answer("Добірка змінилася. Відкрий /top")
                return
            await cb.answer()
            await self.show(context.bot, "new", single=selected)
            return
        if action == "variant":
            row = lookup(self.home, int(key))
            if not row:
                await cb.answer("Вакансію не знайдено")
                return
            await cb.answer()
            await self.show(context.bot, row["status"], single=row)
            return
        if action in ("detail", "brief", "restore"):
            jid = int(key)
            if action == "restore" and not decide(self.home, jid, "new", "review"):
                await cb.answer("Уже опрацьовано")
                return
            row = lookup(self.home, jid)
            if not row:
                await cb.answer("Вакансію не знайдено")
                return
            await cb.answer("Повернуто до /jobs" if action == "restore" else None)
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
            await cb.answer("Невідома дія")
            return
        status = "saved" if action == "save" else "skipped"
        if not decide(self.home, int(key), status, "saved" if action == "remove" else "new"):
            await cb.answer("Уже опрацьовано")
            return
        if action == "skip" and flag(self.home, "learning") != "0":
            await cb.answer("Пропущено. За бажанням вибери причину.")
            await cb.edit_message_reply_markup(reply_markup=shortlist.skip_buttons(int(key)))
            return
        await cb.answer("Збережено" if status == "saved" else "Прибрано")
        await cb.edit_message_reply_markup(reply_markup=None)


def run(home, setup=False):
    logging.disable(logging.CRITICAL)
    token, vault, account = credentials(home, setup)
    reclassify(home)
    pilot = Pilot(home)

    async def startup(app):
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
                "INSERT OR IGNORE INTO settings VALUES('first_day',?)", (shortlist.today(),)
            )
            c.exec_driver_sql("UPDATE digests SET state='unknown' WHERE state='sending'")
            stuck = c.exec_driver_sql(
                "update delivery set state='uncertain' where state='sending'"
            ).rowcount
            c.commit()
        if stuck and pilot.owner:
            await app.bot.send_message(
                chat_id=int(pilot.owner), text="Попередню доставку перервано. Перевір /jobs."
            )
        await app.bot.set_my_commands(list(COMMANDS.items()))
        flag(home, "telegram_ready", str(os.getpid()))
        if not pilot.owner:
            pilot.expires = time.monotonic() + 600
            print(
                f"Відкрий одноразове посилання за 10 хвилин і натисни Start. Не пересилай його.\nhttps://t.me/{app.bot.username}?start={pilot.secret}",
                flush=True,
            )
        else:
            print(
                "JobPilot працює. Відкрий @" + app.bot.username + " у Telegram. Зупинка: Ctrl+C",
                flush=True,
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
            "Telegram: " + type(context.error).__name__ + ". Перевір мережу та /jobs.", flush=True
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
    app.add_handler(CommandHandler(list(COMMANDS), pilot.command))
    app.add_handler(CallbackQueryHandler(pilot.callback))
    app.add_error_handler(error)
    app.run_polling(allowed_updates=["message", "callback_query"], bootstrap_retries=2)
