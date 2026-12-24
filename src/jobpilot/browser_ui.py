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
                                tr("browser_ui.allow_transfer_and_fill"),
                                callback_data="fill:" + nonce,
                            )
                        ],
                        [
                            Button(
                                tr("browser_ui.close_without_filling"),
                                callback_data="dismiss:" + nonce,
                            )
                        ],
                    ]
                ),
            )
            return
        result = await assistant.apply(home, owner, key, cancel=verb == "dismiss")
        if result is None:
            await send(bot, owner, tr("browser_ui.window_closed_no_fields_filled"))
            return
        count, application = result
        await send(
            bot,
            owner,
            tr("browser_ui.fields_and_files_filled_0_check_text_attachmen", count),
            Keyboard(
                [
                    [
                        Button(
                            tr("application_ui.i_applied_manually"),
                            callback_data="reported:" + application,
                        )
                    ]
                ]
            ),
        )
    except (ValueError, OSError, KeyError, Error) as exc:
        if str(exc) == "busy":
            await send(
                bot,
                owner,
                tr("browser_ui.assistant_already_open_finish_and_close_its"),
            )
        elif verb == "fill":
            await send(
                bot,
                owner,
                tr("browser_ui.stopped_approval_expired_or_form_changed_some"),
            )
        else:
            await send(
                bot,
                owner,
                tr("browser_ui.check_approval_expiry_and_form_availability_use"),
            )
