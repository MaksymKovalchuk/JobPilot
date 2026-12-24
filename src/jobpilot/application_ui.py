import asyncio

import httpx
from telegram import InlineKeyboardButton as Button
from telegram import InlineKeyboardMarkup as Keyboard
from telegram.error import TelegramError

from . import applications as app
from .browser import destination
from .greenhouse import endpoint
from .review_ui import deadline, send


def keyboard(key, buttons):
    return Keyboard(
        [[Button(text, callback_data=f"{verb}:{key}")] for text, verb in buttons]
        + [[Button("Скасувати подачу", callback_data="stop:" + key)]]
    )


def label(job, plan):
    return f"{job['recipient']} · {job['title']}\n{job['url']}\nПакет {plan['digest'][:12]}"


async def preview(home, bot, owner, token):
    key, job, plan, row = await asyncio.to_thread(app.form, home, owner, token)
    header = label(job, plan)
    await send(
        bot,
        owner,
        header
        + "\n\n"
        + (plan["reason"] or "Greenhouse · форму звірено. Дані кандидата не передано."),
    )
    fields = [
        f"{plan['labels'][name][:130]} [{name}]\n{value}" for name, value in plan["fields"].items()
    ]
    if not fields:
        fields = [f"{q}\n{v}" for _, q, v in job["fields"]]
    if plan["pending"]:
        fields += ["Уточнити на сайті · " + s for s in plan["pending"]]
    block = "Підготовлені поля"
    for field in fields:
        if len((block + field).encode("utf-16-le")) > 7500:
            await send(bot, owner, block)
            block = "Продовження"
        block += "\n\n" + field
    await send(bot, owner, block)
    if plan["reason"]:
        extra = []
        note = ""
        if destination(job["url"]):
            note = "\n\nЯкщо правила цієї форми дозволяють автозаповнення, відкрий її в окремому Chrome на Mac. Спочатку бот лише перегляне поля."
            extra = [
                [
                    Button(
                        "Автозаповнення дозволене · відкрити Chrome", callback_data="inspect:" + key
                    )
                ]
            ]
        for name, data in zip(job["files"], (row["cv"], row["letter"]), strict=True):
            await bot.send_document(
                chat_id=int(owner),
                document=data,
                filename=name,
                caption="Для ручної подачі · " + plan["digest"][:12],
            )
        await send(
            bot,
            owner,
            header
            + note
            + "\n\nЗаповни решту на сайті. Після підтвердження від сайту познач результат. Кнопка лише записує статус.",
            Keyboard(
                [
                    *extra,
                    [Button("Відкрити вакансію ↗", url=job["url"])],
                    [Button("Я подав вручну", callback_data="reported:" + key)],
                    [Button("Скасувати", callback_data="stop:" + key)],
                ]
            ),
        )
    else:
        files = ", ".join(plan["files"].values())
        await send(
            bot,
            owner,
            header
            + f"\n\n1/2 · Дозволити передачу в Greenhouse?\n{endpoint(job['url'])}\nВкладення · {files}\nЛише перелічені поля й файли. Діє до {deadline(row['expires'])}. Передача почнеться лише після другого підтвердження.",
            keyboard(key, [("Дозволяю передачу даних", "grant")]),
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
                    + "\n\n2/2 · Надіслати реальну заявку роботодавцю через Greenhouse?\n"
                    + ", ".join(plan["files"].values())
                    + f" · полів {len(plan['fields'])}\nДо {deadline(expires)}. Цю дію не можна відкликати.",
                    keyboard(key, [("Надіслати заявку зараз", "submit")]),
                )
                return
        await send(bot, owner, app.STATUS[state] + " · /applications")
    except (OSError, ValueError, TypeError, KeyError, AttributeError, httpx.HTTPError) as exc:
        text = {
            "locked": "Заявка вже зафіксована або потребує звірки. Повтор заблоковано.",
            "schema": "Форма змінилася. Переглянь її повторно через /approvals.",
            "no key": "Немає доступу до API. Відкрий форму повторно для ручної подачі.",
        }.get(str(exc), "Дія неактуальна або форму неможливо звірити. Перевір /approvals.")
        await send(bot, owner, text + " Статус · /applications")
