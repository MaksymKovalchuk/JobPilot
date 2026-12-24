"""The site may autosave immediately. Never type until the owner reviews the fields."""

from playwright.async_api import Error
from telegram import InlineKeyboardButton as Button
from telegram import InlineKeyboardMarkup as Keyboard
from telegram.error import TelegramError

from .i18n import tr
from .review_ui import send


async def handle(assistant, home, bot, owner, cb, verb, key):
    try:
        await cb.answer()
    except TelegramError:
        return
    try:
        if verb == "inspect":
            nonce, job, items, mark = await assistant.inspect(home, owner, key)
            header = tr(
                "browser_ui.0_1_2_package_3", job["recipient"], job["title"], job["url"], mark
            )
            block = header + tr("browser_ui.chrome_detected_fields")
            for item in items:
                piece = f"\n\n{item.meta['label']} → {item.value}"
                if len((block + piece).encode("utf-16-le")) > 7400:
                    await send(bot, owner, block)
                    block = header
                block += piece
            await send(bot, owner, block)
            await send(
                bot,
                owner,
                header
                + tr("browser_ui.allow_filling_0_fields_and_files_the_website_m", len(items)),
                Keyboard(
                    [
                        [
                            Button(
                                tr("Дозволяю передати й заповнити"), callback_data="fill:" + nonce
                            )
                        ],
                        [Button(tr("Закрити без заповнення"), callback_data="dismiss:" + nonce)],
                    ]
                ),
            )
            return
        result = await assistant.apply(home, owner, key, cancel=verb == "dismiss")
        if result is None:
            await send(bot, owner, tr("Вікно закрито. Поля не заповнювалися."))
            return
        count, application = result
        await send(
            bot,
            owner,
            tr("browser_ui.fields_and_files_filled_0_check_text_attachmen", count),
            Keyboard([[Button(tr("Я подав вручну"), callback_data="reported:" + application)]]),
        )
    except (ValueError, OSError, KeyError, Error) as exc:
        if str(exc) == "busy":
            await send(
                bot,
                owner,
                tr("Уже відкрите вікно асистента. Заверши роботу й закрий його в Chrome."),
            )
        elif verb == "fill":
            await send(
                bot,
                owner,
                tr(
                    "Зупинено. Дозвіл застарів або форма змінилась. Частина полів могла заповнитися. Перевір Chrome вручну."
                ),
            )
        else:
            await send(
                bot,
                owner,
                tr(
                    "Перевір термін згоди й доступність форми. За потреби скористайся прямим посиланням для ручної подачі."
                ),
            )
