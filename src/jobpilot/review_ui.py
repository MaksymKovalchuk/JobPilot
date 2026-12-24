"""Telegram presentation for the owner's local approval workflow."""

import asyncio
import json
from datetime import datetime

from telegram import InlineKeyboardButton as Button
from telegram import InlineKeyboardMarkup as Keyboard
from telegram import LinkPreviewOptions
from telegram.error import TelegramError

from . import approvals

NO_PREVIEW = LinkPreviewOptions(is_disabled=True)


def deadline(timestamp):
    return datetime.fromtimestamp(timestamp).astimezone().strftime("%d.%m %H:%M %Z")


def instructions(version):
    return (
        f"Редагування фінального пакета {version}\n"
        f"/edit {version} letter Новий текст усього листа\n"
        f"/edit {version} q1 Нова відповідь\n"
        "Для стандартних полів q1–q4 введи - замість відповіді, щоб вилучити поле. reset повертає оригінал.\n"
        f"/answer {version} 1 Відповідь на уточнення\n"
        f"Перегляд полів із PDF у Telegram — /review {version}\n"
        "Твої правки застосовуються до фінального пакета. Після зміни потрібна нова згода."
    )


async def send(bot, owner, text, keyboard=None):
    await bot.send_message(
        chat_id=int(owner), text=text, reply_markup=keyboard, link_preview_options=NO_PREVIEW
    )


async def show(home, bot, owner, version):
    try:
        token, snap, expires = await asyncio.to_thread(approvals.begin, home, owner, version)
    except (ValueError, KeyError, OSError) as exc:
        reason = {
            "missing recipient": f"Вкажи роботодавця через /edit {version} company Назва компанії, потім /review {version}",
            "missing listing": "Немає перевіреного посилання на оголошення. Підтвердження недоступне.",
            "already approved": "Цей пакет уже погоджено. Переглянути або відкликати — /approvals",
        }.get(
            str(exc),
            "Пакет неактуальний або файли змінилися. Відкрий /jobs чи /saved та підготуй новий перегляд.",
        )
        await send(bot, owner, reason)
        return
    data = json.loads(snap.payload)
    mark = snap.digest[:12]
    try:
        await send(
            bot,
            owner,
            f"Пакет {mark} · {version}\nРоботодавець · {data['recipient']}\nВакансія · {data['title']}\n{data['url']}\n\nЛокальна форма v1. Поля сайту ще не звірено. Це згода лише на вміст пакета.\n\nСупровідний лист\n{data['letter']}",
        )
        block = f"Поля пакета {mark}"
        for field, question, answer in data["fields"]:
            item = f"\n\n{field} · {question}\n{answer}"
            if len((block + item).encode("utf-16-le")) > 7600:
                await send(bot, owner, block)
                block = f"Поля пакета {mark} · продовження"
            block += item
        await send(bot, owner, block)
        for name, raw in zip(data["files"], (snap.cv, snap.letter), strict=True):
            await bot.send_document(
                chat_id=int(owner), document=raw, filename=name, caption=f"{mark} · {name}"
            )
        keyboard = Keyboard(
            [
                [Button("✅ Підтвердити пакет", callback_data="approve:" + token)],
                [
                    Button("✏️ Редагувати", callback_data="revise:" + token),
                    Button("Скасувати", callback_data="cancel:" + token),
                ],
            ]
        )
        await send(
            bot,
            owner,
            f"Пакет {mark} · {data['recipient']}\n{data['title']}\n"
            f"Вкладення · CV.pdf і Cover_Letter.pdf\nПолів · {len(data['fields'])} · Без відповіді, не включено · {data['omitted']}\n"
            f"Діє до {deadline(expires)}\nПідтвердження не надсилає заявку роботодавцю.",
            keyboard,
        )
    except (Exception, asyncio.CancelledError):
        await asyncio.to_thread(approvals.decide, home, owner, token, "unknown")
        raise
    if not await asyncio.to_thread(approvals.delivered, home, owner, token):
        await send(bot, owner, "Пакет змінився під час перегляду. Перевір /approvals.")


async def action(home, bot, owner, cb, verb, key):
    if verb == "final":
        await cb.answer("Готую фінальний перегляд")
        await show(home, bot, owner, key)
        return
    try:
        state, version, changed = await asyncio.to_thread(approvals.decide, home, owner, key, verb)
    except ValueError:
        await cb.answer("Невідома версія")
        return
    try:
        await cb.answer(approvals.LABELS[state])
    except TelegramError:
        # The transaction has committed even if Telegram expired its callback.
        if not changed:
            await send(bot, owner, approvals.LABELS[state] + " · /approvals")
    if not changed:
        return
    if verb == "revise" and state == "stale":
        await send(bot, owner, instructions(version))
    elif state == "approved":
        await send(
            bot,
            owner,
            f"✅ Пакет {version} погоджено локально. Заявку не надіслано. Статус — /approvals",
            Keyboard(
                [
                    [Button("Перевірити форму · PDF у чаті", callback_data="form:" + key)],
                    [Button("Відкликати згоду", callback_data="cancel:" + key)],
                ]
            ),
        )
    else:
        await send(
            bot,
            owner,
            f"{approvals.LABELS[state]} · {version}\nЗаявку не надіслано. Статус — /approvals",
        )


async def command(home, bot, owner, cmd, text):
    parts = text.split(maxsplit=3)
    if cmd == "/approvals":
        records = await asyncio.to_thread(approvals.history, home, owner)
        lines = (
            ["Останні пакети · лише локальне погодження"]
            if records
            else ["Пакетів ще немає. Почни з /jobs."]
        )
        buttons = []
        for token, state, version, company, title, expires, mark in records:
            lines.append(
                f"{company[:50]} · {title[:70]}\n{approvals.LABELS[state]} · {mark}\n{version} · {deadline(expires)}"
            )
            if state == "approved":
                buttons.append([Button("Форма й PDF · " + mark, callback_data="form:" + token)])
            if state in ("pending", "approved"):
                buttons.append([Button(f"Скасувати · {mark}", callback_data="cancel:" + token)])
        await send(bot, owner, "\n\n".join(lines), Keyboard(buttons) if buttons else None)
    elif cmd == "/review" and len(parts) == 2:
        await show(home, bot, owner, parts[1])
    elif cmd == "/edit" and len(parts) == 4:
        try:
            await asyncio.to_thread(approvals.edit, home, owner, *parts[1:])
        except (ValueError, OSError, KeyError):
            await send(
                bot,
                owner,
                "Зміну не збережено. Перевір код і поле. Лист до 1800 символів, відповідь до 900. Назву з оголошення змінити не можна.",
            )
            return
        await send(
            bot,
            owner,
            f"Зміни збережено. Попередня згода для вакансії більше не діє.\nПерегляд із PDF у чаті — /review {parts[1]}",
        )
    else:
        await send(
            bot,
            owner,
            "Відкрий /jobs або /saved і підготуй відгук. Перегляд із PDF у чаті — /review код_пакета. Правки — /edit код_пакета letter текст.",
        )
