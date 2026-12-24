"""The site may autosave immediately. Never type until the owner reviews the fields."""

from playwright.async_api import Error
from telegram import InlineKeyboardButton as Button
from telegram import InlineKeyboardMarkup as Keyboard
from telegram.error import TelegramError

from .review_ui import send


async def handle(assistant, home, bot, owner, cb, verb, key):
    try:
        await cb.answer()
    except TelegramError:
        return
    try:
        if verb == "inspect":
            nonce, job, items, mark = await assistant.inspect(home, owner, key)
            header = f"{job['recipient']} · {job['title']}\n{job['url']}\nПакет {mark}"
            block = header + "\n\nChrome · розпізнані поля"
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
                + f"\n\nДозволити внесення {len(items)} полів і файлів? Сайт може одразу зберегти дані. Дозвіл одноразовий, до 5 хвилин у межах згоди на пакет. Остаточна подача вручну в Chrome.",
                Keyboard(
                    [
                        [Button("Дозволяю передати й заповнити", callback_data="fill:" + nonce)],
                        [Button("Закрити без заповнення", callback_data="dismiss:" + nonce)],
                    ]
                ),
            )
            return
        result = await assistant.apply(home, owner, key, cancel=verb == "dismiss")
        if result is None:
            await send(bot, owner, "Вікно закрито. Поля не заповнювалися.")
            return
        count, application = result
        await send(
            bot,
            owner,
            f"Заповнено полів і файлів · {count}. Перевір у Chrome текст, вкладення та решту запитань. Бот не натискає Submit. Після підтвердження на сайті запиши результат.",
            Keyboard([[Button("Я подав вручну", callback_data="reported:" + application)]]),
        )
    except (ValueError, OSError, KeyError, Error) as exc:
        if str(exc) == "busy":
            await send(
                bot, owner, "Уже відкрите вікно асистента. Заверши роботу й закрий його в Chrome."
            )
        elif verb == "fill":
            await send(
                bot,
                owner,
                "Зупинено. Дозвіл застарів або форма змінилась. Частина полів могла заповнитися. Перевір Chrome вручну.",
            )
        else:
            await send(
                bot,
                owner,
                "Перевір термін згоди й доступність форми. За потреби скористайся прямим посиланням для ручної подачі.",
            )
