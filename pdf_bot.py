"""Telegram bot that combines images into one PDF."""
import asyncio
import logging
import os
from io import BytesIO
from time import time

import img2pdf
from dotenv import load_dotenv
from PIL import Image, ImageOps
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.error import TelegramError
from telegram.ext import (Application, ApplicationBuilder, CallbackQueryHandler,
                          CommandHandler, ContextTypes, MessageHandler,
                          PicklePersistence, filters)

load_dotenv()
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)  # keeps the token out of logs

MAX_IMAGES = 30
MAX_FILE_BYTES = 20 * 1024 * 1024
IMAGE_RETENTION_SECONDS = 7 * 24 * 60 * 60
IMAGE_CLEANUP_INTERVAL_SECONDS = 5 * 60
TEXTS = {
    "en": {
        "welcome": (
            "Send me one or more images and I will make a PDF.\n"
            "Your pending images are automatically deleted 7 days after upload."
        ),
        "help": (
            "Commands:\n"
            "/start - choose a language\n"
            "/help - show this help\n"
            "/status - show image count\n"
            "/pdf - create and send the PDF\n"
            "/clear - remove all pending images\n\n"
            "Pending images are automatically deleted 7 days after upload."
        ),
        "added": "Added image {n}.",
        "make": "Make PDF",
        "clear": "Clear",
        "cleared": "All pending images were cleared.",
        "empty": "Send one or more images first.",
        "full": "The limit is {n} images. Create the PDF now.",
        "bad": "I could not read that image.",
        "large": "That image is larger than 20 MB.",
        "failed": "I could not create the PDF. Please try again.",
        "done": "Your PDF is ready.",
        "status": "{n} of {limit} images are pending.",
        "unsupported": "Send a photo or an image document.",
    },
    "ta": {
        "welcome": (
            "படங்களை அனுப்புங்கள், PDF ஆக்கித் தருகிறேன்.\n"
            "நீங்கள் அனுப்பிய படங்கள் 7 நாட்களுக்குப் பிறகு தானாகவே நீக்கப்படும்."
        ),
        "help": (
            "கட்டளைகள்:\n"
            "/start - மொழியைத் தேர்வு செய்யவும்\n"
            "/help - உதவியைக் காட்டவும்\n"
            "/status - பட எண்ணிக்கையைப் பார்க்கவும்\n"
            "/pdf - PDF உருவாக்கி அனுப்பவும்\n"
            "/clear - சேர்த்த படங்கள் அனைத்தையும் அழிக்கவும்\n\n"
            "நீங்கள் அனுப்பிய படங்கள் 7 நாட்களுக்குப் பிறகு தானாகவே நீக்கப்படும்."
        ),
        "added": "{n}வது படம் சேர்க்கப்பட்டது.",
        "make": "PDF உருவாக்கு",
        "clear": "அழி",
        "cleared": "சேர்த்த படங்கள் அனைத்தும் அழிக்கப்பட்டது.",
        "empty": "முதலில் ஒன்று அல்லது அதிக படங்களை அனுப்புங்கள்.",
        "full": "அதிகபட்சம் {n} படங்கள். இப்போது PDF உருவாக்குங்கள்.",
        "bad": "அந்தப் படத்தைப் படிக்க முடியவில்லை.",
        "large": "அந்தப் படம் 20 MB-க்கு அதிகமாக உள்ளது.",
        "failed": "PDF உருவாக்க முடியவில்லை. மீண்டும் முயற்சிக்கவும்.",
        "done": "உங்கள் PDF தயார்.",
        "status": "{limit} படங்களில் {n} படங்கள் தயாராக உள்ளன.",
        "unsupported": "புகைப்படம் அல்லது படக் கோப்பை அனுப்புங்கள்.",
    },
}
# Images stay in memory only. A bot restart or process exit clears pending images.
PENDING: dict[int, list[tuple[float, bytes]]] = {}
HEALTH_SERVER: asyncio.AbstractServer | None = None


async def handle_health_request(
    reader: asyncio.StreamReader,
    writer: asyncio.StreamWriter,
):
    status = "404 Not Found"
    body = b"Not found\n"
    method = ""
    try:
        request_line = await asyncio.wait_for(reader.readline(), timeout=5)
        parts = request_line.decode("ascii", "replace").split()
        if len(parts) != 3:
            status, body = "400 Bad Request", b"Bad request\n"
        else:
            method, path, _ = parts
            if method not in {"GET", "HEAD"}:
                status, body = "405 Method Not Allowed", b"Method not allowed\n"
            elif path in {"/", "/health"}:
                status, body = "200 OK", b"OK\n"
    except asyncio.TimeoutError:
        status, body = "408 Request Timeout", b"Request timeout\n"

    response_body = b"" if method == "HEAD" and status == "200 OK" else body
    response = (
        f"HTTP/1.1 {status}\r\n"
        "Content-Type: text/plain; charset=utf-8\r\n"
        f"Content-Length: {len(body)}\r\n"
        "Connection: close\r\n\r\n"
    ).encode("ascii") + response_body
    try:
        writer.write(response)
        await writer.drain()
    except ConnectionError:
        pass
    finally:
        writer.close()
        try:
            await writer.wait_closed()
        except ConnectionError:
            pass


async def start_health_server(_application: Application):
    global HEALTH_SERVER
    port = int(os.environ.get("PORT", "10000"))
    if not 1 <= port <= 65535:
        raise ValueError("PORT must be between 1 and 65535")
    HEALTH_SERVER = await asyncio.start_server(
        handle_health_request,
        host="0.0.0.0",
        port=port,
    )
    logging.info("Health server listening on 0.0.0.0:%d", port)


async def stop_health_server(_application: Application):
    global HEALTH_SERVER
    server = HEALTH_SERVER
    HEALTH_SERVER = None
    if server is not None:
        server.close()
        await server.wait_closed()
        logging.info("Health server stopped")


def t(context, key, **kw):
    return TEXTS[context.user_data.get("lang", "en")][key].format(**kw)


def pending_images(user_id: int, now: float | None = None) -> list[tuple[float, bytes]]:
    cutoff = (time() if now is None else now) - IMAGE_RETENTION_SECONDS
    active = [
        item for item in PENDING.get(user_id, [])
        if item[0] > cutoff
    ]
    if active:
        PENDING[user_id] = active
    else:
        PENDING.pop(user_id, None)
    return active


async def cleanup_expired_images(context: ContextTypes.DEFAULT_TYPE):
    now = time()
    expired_count = 0
    for user_id in list(PENDING):
        before = len(PENDING[user_id])
        active = pending_images(user_id, now)
        expired_count += before - len(active)
    if expired_count:
        logging.info("Removed %d expired pending image(s)", expired_count)


def to_jpeg(data: bytes) -> bytes:
    """Fix rotation and transparency so img2pdf accepts the image."""
    with Image.open(BytesIO(data)) as source:
        source.load()
        img = ImageOps.exif_transpose(source).convert("RGBA")
    page = Image.new("RGB", img.size, "white")
    page.paste(img, mask=img.getchannel("A"))
    out = BytesIO()
    page.save(out, "JPEG", quality=90, optimize=True)
    return out.getvalue()


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    keyboard = InlineKeyboardMarkup([[
        InlineKeyboardButton("தமிழ்", callback_data="lang:ta"),
        InlineKeyboardButton("English", callback_data="lang:en"),
    ]])
    await update.message.reply_text("மொழி / Language:", reply_markup=keyboard)


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(t(context, "help"))


async def status(update: Update, context: ContextTypes.DEFAULT_TYPE):
    count = len(pending_images(update.effective_user.id))
    await update.message.reply_text(t(context, "status", n=count, limit=MAX_IMAGES))


async def add_image(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.message
    user_id = update.effective_user.id
    images = pending_images(user_id)
    if len(images) >= MAX_IMAGES:
        await msg.reply_text(t(context, "full", n=MAX_IMAGES))
        return

    source = msg.photo[-1] if msg.photo else msg.document
    if source is None:
        await msg.reply_text(t(context, "unsupported"))
        return
    if getattr(source, "file_size", 0) and source.file_size > MAX_FILE_BYTES:
        await msg.reply_text(t(context, "large"))
        return

    try:
        file = await source.get_file()
        downloaded = bytes(await file.download_as_bytearray())
        if len(downloaded) > MAX_FILE_BYTES:
            await msg.reply_text(t(context, "large"))
            return
        images.append((time(), to_jpeg(downloaded)))
        PENDING[user_id] = images
    except (OSError, ValueError):
        logging.exception("Could not add image")
        await msg.reply_text(t(context, "bad"))
        return

    await delete_status(context, msg.chat_id)
    sent = await msg.reply_text(
        t(context, "added", n=len(images)),
        reply_markup=keyboard_for(context),
    )
    context.user_data["status"] = sent.message_id


def keyboard_for(context: ContextTypes.DEFAULT_TYPE) -> InlineKeyboardMarkup:
    keyboard = InlineKeyboardMarkup([[
        InlineKeyboardButton(t(context, "make"), callback_data="pdf:make"),
        InlineKeyboardButton(t(context, "clear"), callback_data="pdf:clear"),
    ]])
    return keyboard


async def delete_status(context: ContextTypes.DEFAULT_TYPE, chat_id: int):
    old = context.user_data.pop("status", None)
    if old:
        try:
            await context.bot.delete_message(chat_id, old)
        except TelegramError:
            pass


async def make_pdf(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    images = [data for _, data in pending_images(user_id)]
    if not images:
        await update.effective_message.reply_text(t(context, "empty"))
        await delete_status(context, update.effective_chat.id)
        return
    try:
        pdf = img2pdf.convert(images)
    except (OSError, ValueError, img2pdf.ImageOpenError):
        logging.exception("Could not create PDF")
        await update.effective_message.reply_text(t(context, "failed"))
        return

    await update.effective_message.reply_document(
        document=BytesIO(pdf),
        filename="images.pdf",
        caption=t(context, "done"),
    )
    PENDING.pop(user_id, None)
    await delete_status(context, update.effective_chat.id)


async def clear(update: Update, context: ContextTypes.DEFAULT_TYPE):
    PENDING.pop(update.effective_user.id, None)
    await update.effective_message.reply_text(t(context, "cleared"))
    await delete_status(context, update.effective_chat.id)


async def buttons(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    group, value = query.data.split(":", 1)
    if group == "lang":
        context.user_data["lang"] = value
        await query.edit_message_text(t(context, "welcome"))
    elif value == "make":
        await make_pdf(update, context)
    else:
        await clear(update, context)


async def unknown_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(t(context, "unsupported"))


async def application_error(update: object, context: ContextTypes.DEFAULT_TYPE):
    logging.exception("Unhandled bot update", exc_info=context.error)


def main():
    token = os.getenv("PDF_BOT_TOKEN")
    if not token:
        raise SystemExit("PDF_BOT_TOKEN is missing in the .env file")
    app = (
        ApplicationBuilder()
        .token(token)
        .post_init(start_health_server)
        .post_shutdown(stop_health_server)
        .persistence(PicklePersistence("pdf_bot.pkl"))
        .build()
    )
    if app.job_queue is None:
        raise RuntimeError(
            'JobQueue is unavailable. Install dependencies with '
            '`pip install "python-telegram-bot[job-queue]>=22,<23"`.'
        )
    app.job_queue.run_repeating(
        cleanup_expired_images,
        interval=IMAGE_CLEANUP_INTERVAL_SECONDS,
        first=IMAGE_CLEANUP_INTERVAL_SECONDS,
        name="expire-pending-images",
    )
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("lang", start))
    app.add_handler(CommandHandler("help", help_command))
    app.add_handler(CommandHandler("status", status))
    app.add_handler(CommandHandler("pdf", make_pdf))
    app.add_handler(CommandHandler("clear", clear))
    app.add_handler(MessageHandler(filters.PHOTO | filters.Document.IMAGE, add_image))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, unknown_message))
    app.add_handler(CallbackQueryHandler(buttons))
    app.add_error_handler(application_error)
    app.run_polling()


if __name__ == "__main__":
    main()
