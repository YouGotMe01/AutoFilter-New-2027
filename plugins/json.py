import io
from pyrogram import Client, enums, filters
from pyrogram.types import InlineKeyboardMarkup, InlineKeyboardButton, Message, CallbackQuery

@Client.on_message(filters.command(["json", 'js', 'showjson']))
async def jsonify(_, message):
    if message.reply_to_message:
        the_real_message = message.reply_to_message
    else:
        the_real_message = message
    try:
        pk = InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton(
                        text="🔐 𝖢𝗅𝗈𝗌𝖾",
                        callback_data="close_data",
                        style=enums.ButtonStyle.DANGER
                    )
                ]
            ]
        )
        await message.reply_text(f"<code>{the_real_message}</code>", reply_markup=pk, quote=True)
    except Exception as e:
        buf = io.BytesIO(str(the_real_message).encode("utf8"))
        buf.name = "json.text"
        reply_markup = InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton(
                        text="🔐 𝖢𝗅𝗈𝗌𝖾",
                        callback_data="close_data",
                        style=enums.ButtonStyle.DANGER
                    )
                ]
            ]
        )
        await message.reply_document(
            document=buf,
            caption=str(e),
            disable_notification=True,
            quote=True,
            reply_markup=reply_markup
        )
