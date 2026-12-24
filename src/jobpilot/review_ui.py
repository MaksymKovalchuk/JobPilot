"""Telegram presentation for the owner's local approval workflow."""

import asyncio
import json
from datetime import datetime

from telegram import InlineKeyboardButton as Button
from telegram import InlineKeyboardMarkup as Keyboard
from telegram import LinkPreviewOptions
from telegram.error import TelegramError

from . import approvals
from .i18n import tr

NO_PREVIEW = LinkPreviewOptions(is_disabled=True)


def deadline(timestamp):
    return datetime.fromtimestamp(timestamp).astimezone().strftime("%d.%m %H:%M %Z")


def instructions(version):
    return tr(
        "review_ui.edit_final_package_0_edit_1_letter_new_full_le",
        version,
        version,
        version,
        version,
        version,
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
            "missing recipient": tr(
                "review_ui.set_the_employer_via_edit_0_company_company_na", version, version
            ),
            "missing listing": tr(
                "Немає перевіреного посилання на оголошення. Підтвердження недоступне."
            ),
            "already approved": tr(
                "Цей пакет уже погоджено. Переглянути або відкликати — /approvals"
            ),
        }.get(
            str(exc),
            tr(
                "Пакет неактуальний або файли змінилися. Відкрий /jobs чи /saved та підготуй новий перегляд."
            ),
        )
        await send(bot, owner, reason)
        return
    data = json.loads(snap.payload)
    mark = snap.digest[:12]
    try:
        await send(
            bot,
            owner,
            tr(
                "review_ui.package_0_1_employer_2_job_3_4_local_form_v1_s",
                mark,
                version,
                data["recipient"],
                data["title"],
                data["url"],
                data["letter"],
            ),
        )
        block = tr("review_ui.package_fields_0", mark)
        for field, question, answer in data["fields"]:
            item = f"\n\n{field} · {question}\n{answer}"
            if len((block + item).encode("utf-16-le")) > 7600:
                await send(bot, owner, block)
                block = tr("review_ui.package_fields_0_continued", mark)
            block += item
        await send(bot, owner, block)
        for name, raw in zip(data["files"], (snap.cv, snap.letter), strict=True):
            await bot.send_document(
                chat_id=int(owner), document=raw, filename=name, caption=f"{mark} · {name}"
            )
        keyboard = Keyboard(
            [
                [Button(tr("✅ Підтвердити пакет"), callback_data="approve:" + token)],
                [
                    Button(tr("✏️ Редагувати"), callback_data="revise:" + token),
                    Button(tr("Скасувати"), callback_data="cancel:" + token),
                ],
            ]
        )
        await send(
            bot,
            owner,
            tr(
                "review_ui.package_0_1_2_attachments_cv_pdf_and_cover_let",
                mark,
                data["recipient"],
                data["title"],
                len(data["fields"]),
                data["omitted"],
                deadline(expires),
            ),
            keyboard,
        )
    except (Exception, asyncio.CancelledError):
        await asyncio.to_thread(approvals.decide, home, owner, token, "unknown")
        raise
    if not await asyncio.to_thread(approvals.delivered, home, owner, token):
        await send(bot, owner, tr("Пакет змінився під час перегляду. Перевір /approvals."))


async def action(home, bot, owner, cb, verb, key):
    if verb == "final":
        await cb.answer(tr("Готую фінальний перегляд"))
        await show(home, bot, owner, key)
        return
    try:
        state, version, changed = await asyncio.to_thread(approvals.decide, home, owner, key, verb)
    except ValueError:
        await cb.answer(tr("Невідома версія"))
        return
    try:
        await cb.answer(tr(approvals.LABELS[state]))
    except TelegramError:
        # The transaction has committed even if Telegram expired its callback.
        if not changed:
            await send(bot, owner, tr(approvals.LABELS[state]) + " · /approvals")
    if not changed:
        return
    if verb == "revise" and state == "stale":
        await send(bot, owner, instructions(version))
    elif state == "approved":
        await send(
            bot,
            owner,
            tr("review_ui.package_0_approved_locally_nothing_submitted_s", version),
            Keyboard(
                [
                    [Button(tr("Перевірити форму · PDF у чаті"), callback_data="form:" + key)],
                    [Button(tr("Відкликати згоду"), callback_data="cancel:" + key)],
                ]
            ),
        )
    else:
        await send(
            bot,
            owner,
            tr(
                "review_ui.0_1_nothing_submitted_status_approvals",
                tr(approvals.LABELS[state]),
                version,
            ),
        )


async def command(home, bot, owner, cmd, text):
    parts = text.split(maxsplit=3)
    if cmd == "/approvals":
        records = await asyncio.to_thread(approvals.history, home, owner)
        lines = (
            [tr("Останні пакети · лише локальне погодження")]
            if records
            else [tr("Пакетів ще немає. Почни з /jobs.")]
        )
        buttons = []
        for token, state, version, company, title, expires, mark in records:
            lines.append(
                f"{company[:50]} · {title[:70]}\n{tr(approvals.LABELS[state])} · {mark}\n{version} · {deadline(expires)}"
            )
            if state == "approved":
                buttons.append(
                    [Button(tr("review_ui.form_and_pdfs") + mark, callback_data="form:" + token)]
                )
            if state in ("pending", "approved"):
                buttons.append(
                    [Button(tr("review_ui.cancel_0", mark), callback_data="cancel:" + token)]
                )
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
                tr(
                    "Зміну не збережено. Перевір код і поле. Лист до 1800 символів, відповідь до 900. Назву з оголошення змінити не можна."
                ),
            )
            return
        await send(
            bot,
            owner,
            tr("review_ui.changes_saved_previous_approval_revoked_review", parts[1]),
        )
    else:
        await send(
            bot,
            owner,
            tr(
                "Відкрий /jobs або /saved і підготуй відгук. Перегляд із PDF у чаті — /review код_пакета. Правки — /edit код_пакета letter текст."
            ),
        )
