import asyncio

import httpx
from telegram import InlineKeyboardButton as Button
from telegram import InlineKeyboardMarkup as Keyboard
from telegram.error import TelegramError

from . import applications as app
from .browser import destination
from .greenhouse import endpoint
from .i18n import tr
from .review_ui import deadline, send


def keyboard(key, buttons):
    return Keyboard(
        [[Button(text, callback_data=f"{verb}:{key}")] for text, verb in buttons]
        + [[Button(tr("Скасувати подачу"), callback_data="stop:" + key)]]
    )


def label(job, plan):
    return tr(
        "application_ui.0_1_2_package_3",
        job["recipient"],
        job["title"],
        job["url"],
        plan["digest"][:12],
    )


async def preview(home, bot, owner, token):
    key, job, plan, row = await asyncio.to_thread(app.form, home, owner, token)
    header = label(job, plan)
    await send(
        bot,
        owner,
        header
        + "\n\n"
        + (tr(plan["reason"]) or tr("Greenhouse · форму звірено. Дані кандидата не передано.")),
    )
    fields = [
        f"{plan['labels'][name][:130]} [{name}]\n{value}" for name, value in plan["fields"].items()
    ]
    if not fields:
        fields = [f"{q}\n{v}" for _, q, v in job["fields"]]
    if plan["pending"]:
        fields += [tr("application_ui.check_on_the_website") + tr(s) for s in plan["pending"]]
    block = tr("Підготовлені поля")
    for field in fields:
        if len((block + field).encode("utf-16-le")) > 7500:
            await send(bot, owner, block)
            block = tr("Продовження")
        block += "\n\n" + field
    await send(bot, owner, block)
    if plan["reason"]:
        extra = []
        note = ""
        if destination(job["url"]):
            note = tr("application_ui.if_this_form_allows_autofill_open_it_in_a_sepa")
            extra = [
                [
                    Button(
                        tr("Автозаповнення дозволене · відкрити Chrome"),
                        callback_data="inspect:" + key,
                    )
                ]
            ]
        for name, data in zip(job["files"], (row["cv"], row["letter"]), strict=True):
            await bot.send_document(
                chat_id=int(owner),
                document=data,
                filename=name,
                caption=tr("application_ui.for_manual_submission") + plan["digest"][:12],
            )
        await send(
            bot,
            owner,
            header + note + tr("application_ui.complete_the_remaining_fields_on_the_site_reco"),
            Keyboard(
                [
                    *extra,
                    [Button(tr("Відкрити вакансію ↗"), url=job["url"])],
                    [Button(tr("Я подав вручну"), callback_data="reported:" + key)],
                    [Button(tr("Скасувати"), callback_data="stop:" + key)],
                ]
            ),
        )
    else:
        files = ", ".join(plan["files"].values())
        await send(
            bot,
            owner,
            header
            + tr(
                "application_ui.1_2_allow_data_transfer_to_greenhouse_0_attach",
                endpoint(job["url"]),
                files,
                deadline(row["expires"]),
            ),
            keyboard(key, [(tr("Дозволяю передачу даних"), "grant")]),
        )


async def callback(home, bot, owner, cb, verb, key):
    try:
        await cb.answer()
    except TelegramError:
        pass
    try:
        if verb == "form":
            await preview(home, bot, owner, key)
            return
        if verb == "submit":
            state = await asyncio.to_thread(app.dispatch, home, owner, key)
        else:
            state, job, plan, expires = await asyncio.to_thread(app.advance, home, owner, key, verb)
            if state == "ready":
                await send(
                    bot,
                    owner,
                    label(job, plan)
                    + tr("application_ui.2_2_send_a_real_application_to_the_employer_vi")
                    + ", ".join(plan["files"].values())
                    + tr(
                        "application_ui.fields_0_until_1_this_action_cannot_be_undone",
                        len(plan["fields"]),
                        deadline(expires),
                    ),
                    keyboard(key, [(tr("Надіслати заявку зараз"), "submit")]),
                )
                return
        await send(bot, owner, tr(app.STATUS[state]) + " · /applications")
    except (OSError, ValueError, TypeError, KeyError, AttributeError, httpx.HTTPError) as exc:
        text = {
            "locked": tr("Заявка вже зафіксована або потребує звірки. Повтор заблоковано."),
            "schema": tr("Форма змінилася. Переглянь її повторно через /approvals."),
            "no key": tr("Немає доступу до API. Відкрий форму повторно для ручної подачі."),
        }.get(str(exc), tr("Дія неактуальна або форму неможливо звірити. Перевір /approvals."))
        await send(bot, owner, text + tr("application_ui.status_applications"))
