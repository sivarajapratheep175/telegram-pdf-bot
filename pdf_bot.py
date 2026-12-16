"""Telegram bot for image-to-PDF, PDF merge, and PDF split workflows."""
import asyncio
import logging
import os
import re
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from functools import wraps
from http.client import HTTPException
from io import BytesIO
from time import time
from typing import AsyncGenerator, Awaitable, Callable
from urllib.error import URLError
from urllib.request import Request, urlopen

import img2pdf
from dotenv import load_dotenv
from PIL import Image, ImageOps
from pypdf import PdfReader, PdfWriter
from pypdf.errors import PdfReadError
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.error import BadRequest, TelegramError
from telegram.ext import (Application, ApplicationBuilder, CallbackQueryHandler,
                          CommandHandler, ContextTypes, MessageHandler,
                          PicklePersistence, filters)

load_dotenv()
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)

MAX_IMAGES = 30
MAX_MERGE_PDFS = 10
MAX_FILE_BYTES = 20 * 1024 * 1024
MAX_SESSION_BYTES = 100 * 1024 * 1024
MAX_OUTPUT_BYTES = 50 * 1024 * 1024
MAX_IMAGE_PIXELS = 20_000_000
SESSION_RETENTION_SECONDS = 30 * 60
SESSION_CLEANUP_INTERVAL_SECONDS = 60
SELF_PING_INTERVAL_SECONDS = 10 * 60
SELF_PING_TIMEOUT_SECONDS = 10
STATUS_MESSAGE_ID = "status_message_id"
STATUS_CHAT_ID = "status_chat_id"

TEXTS = {
    "en": {
        "welcome": "Choose a tool:",
        "help": (
            "Choose Images to PDF, Merge, or Split from the menu. "
            "Your files stay in memory and are deleted after 30 minutes, "
            "or sooner after the task finishes."
        ),
        "menu_images": "🖼 Images to PDF",
        "menu_merge": "📎 Merge",
        "menu_split": "✂️ Split",
        "menu_compress": "🗜 Compress",
        "menu_pdf_images": "📤 PDF to Images",
        "menu_more": "🧰 More",
        "menu_language": "🌐 Language",
        "language_prompt": "Choose a language:",
        "back": "⬅️ Back",
        "cancel": "✖️ Cancel",
        "done_button": "Done",
        "create_pdf": "Create PDF",
        "remove_last": "Remove last",
        "merge_button": "Merge PDFs",
        "one_pdf": "One PDF",
        "separate_pdfs": "Separate PDFs",
        "skip": "Skip",
        "all_pages": "All pages",
        "choose_range": "Choose page range",
        "split_button": "Split",
        "resume": "Resume",
        "image_prompt": "Send images, then tap Create PDF. Limit: {limit}.",
        "image_count": "{n} image(s) received. Send more or tap Done.",
        "image_empty": "No images received yet. Send at least one image, then tap Done.",
        "image_limit": "Limit reached: {limit} images. Remove one or create the PDF.",
        "image_output_prompt": "Create one PDF or a separate PDF for each image?",
        "image_name_prompt": "Send a name for the PDF, or tap Skip to use the default name.",
        "separate_name_prompt": "Send a base name for the PDFs, or tap Skip.",
        "merge_prompt": "Send at least two PDFs. They will be merged in this order:",
        "merge_one": "1. {name}\nSend another PDF to continue.",
        "merge_order_item": "{n}. {name}",
        "merge_need_two": "Add at least two valid PDFs before merging.",
        "merge_name_prompt": "Send a name for the merged PDF, or tap Skip.",
        "split_upload_prompt": "Send the PDF you want to split.",
        "split_choice_prompt": "This PDF has {pages} page(s). Choose all pages or enter a range.",
        "split_range_prompt": (
            "Enter pages using numbers and ranges, for example 1-3,5. "
            "Page numbers start at 1."
        ),
        "range_invalid": (
            "That page range is invalid. Use a format like 1-3,5 with page numbers "
            "between 1 and {pages}; don't repeat pages."
        ),
        "pdf_action_prompt": "What would you like to do with this PDF?",
        "active_session": "You have an unfinished task. Resume it or cancel it before starting another.",
        "cancelled": "Task cancelled. Your pending files were deleted.",
        "expired": "Your session expired and its pending files were deleted. Start again from the menu.",
        "no_session": "There is no active task. Choose a tool from the menu.",
        "feature_later": "This feature is planned for a later phase. Choose Images to PDF, Merge, or Split for now.",
        "more_later": "More tools will be added in later phases. For now, use Images to PDF, Merge, or Split.",
        "wrong_file": "This step needs {kind}. Send the requested file or use Back/Cancel.",
        "size_file": "That file is over the 20 MB download limit. Choose a smaller file.",
        "size_session": "This task has reached its 100 MB total file limit. Cancel or use smaller files.",
        "merge_limit": "You already have {limit} PDFs. Merge now or cancel and start again.",
        "size_output": (
            "{name} is over Telegram's 50 MB send limit. Use fewer/smaller inputs "
            "and try again."
        ),
        "kind_image": "an image",
        "kind_pdf": "a PDF",
        "kind_image_or_pdf": "an image or PDF",
        "kind_requested": "the requested file type",
        "download_progress": "Downloading and checking {name}…",
        "download_failed": "Telegram could not download that file. Please send it again.",
        "image_bad": "I couldn't read that image. Send a supported image file and try again.",
        "image_too_large_pixels": "That image has too many pixels to process. Choose a smaller image.",
        "pdf_invalid": "I couldn't read that PDF. Check that it opens correctly, then send it again.",
        "pdf_encrypted": "That PDF is password-protected. Password support is planned for Phase 2.",
        "name_invalid": "That name can't be used. Enter a shorter file name without only symbols.",
        "processing_images": "Creating PDF {current} of {total}…",
        "processing_merge": "Merging {count} PDFs…",
        "processing_split": "Preparing the selected pages…",
        "sending": "Sending file {current} of {total}…",
        "send_failed": "Telegram couldn't send {name}. Check the file size/connection and try again.",
        "complete_images": "Your PDF file(s) are ready.",
        "complete_merge": "Your merged PDF is ready.",
        "complete_split": "Your split PDF is ready.",
        "status_none": "No active task. Choose a tool from the menu.",
        "status_active": "{action}: {count} file(s) pending. They are deleted after 30 minutes.",
        "status_action": "Active task",
    },
    "ta": {
        "welcome": "ஒரு கருவியைத் தேர்ந்தெடுக்கவும்:",
        "help": (
            "படங்கள் → PDF, இணை அல்லது பிரி என்பதைத் தேர்ந்தெடுக்கவும். "
            "கோப்புகள் நினைவகத்தில் மட்டும் வைக்கப்பட்டு, வேலை முடிந்ததும் "
            "அல்லது 30 நிமிடங்களுக்குப் பிறகும் நீக்கப்படும்."
        ),
        "menu_images": "🖼 படங்கள் → PDF",
        "menu_merge": "📎 PDF இணை",
        "menu_split": "✂️ PDF பிரி",
        "menu_compress": "🗜 சுருக்கு",
        "menu_pdf_images": "📤 PDF → படங்கள்",
        "menu_more": "🧰 மேலும்",
        "menu_language": "🌐 மொழி",
        "language_prompt": "மொழியைத் தேர்ந்தெடுக்கவும்:",
        "back": "⬅️ பின்",
        "cancel": "✖️ ரத்து",
        "done_button": "முடிந்தது",
        "create_pdf": "PDF உருவாக்கு",
        "remove_last": "கடைசி படத்தை நீக்கு",
        "merge_button": "PDF-களை இணை",
        "one_pdf": "ஒரு PDF",
        "separate_pdfs": "தனி PDF-கள்",
        "skip": "தவிர்",
        "all_pages": "அனைத்து பக்கங்கள்",
        "choose_range": "பக்க வரம்பைத் தேர்வு",
        "split_button": "பிரி",
        "resume": "தொடரவும்",
        "image_prompt": "படங்களை அனுப்பி, PDF உருவாக்கு என்பதைத் தட்டவும். வரம்பு: {limit}.",
        "image_count": "{n} படம்(கள்) பெறப்பட்டன. மேலும் அனுப்பவும் அல்லது முடிந்தது என்பதைத் தட்டவும்.",
        "image_empty": "இன்னும் படம் வரவில்லை. குறைந்தது ஒரு படத்தை அனுப்புங்கள்.",
        "image_limit": "பட வரம்பு {limit} எட்டியது. ஒன்றை நீக்கவும் அல்லது PDF உருவாக்கவும்.",
        "image_output_prompt": "ஒரு PDF வேண்டுமா அல்லது ஒவ்வொரு படத்திற்கும் தனி PDF வேண்டுமா?",
        "image_name_prompt": "PDF-க்கு பெயரை அனுப்பவும் அல்லது இயல்புப் பெயருக்கு தவிர் என்பதைத் தட்டவும்.",
        "separate_name_prompt": "PDF-களுக்கான அடிப்படைப் பெயரை அனுப்பவும் அல்லது தவிர் என்பதைத் தட்டவும்.",
        "merge_prompt": "குறைந்தது இரண்டு PDF-களை அனுப்பவும். இந்த வரிசையில் இணைக்கப்படும்:",
        "merge_one": "1. {name}\nதொடர மேலும் ஒரு PDF அனுப்பவும்.",
        "merge_order_item": "{n}. {name}",
        "merge_need_two": "இணைக்க குறைந்தது இரண்டு சரியான PDF-களைச் சேர்க்கவும்.",
        "merge_name_prompt": "இணைக்கப்பட்ட PDF-க்கு பெயரை அனுப்பவும் அல்லது தவிர் என்பதைத் தட்டவும்.",
        "split_upload_prompt": "பிரிக்க வேண்டிய PDF-ஐ அனுப்பவும்.",
        "split_choice_prompt": "இந்த PDF-ல் {pages} பக்கம்(கள்) உள்ளன. அனைத்தையும் அல்லது வரம்பைத் தேர்ந்தெடுக்கவும்.",
        "split_range_prompt": "பக்கங்களை 1-3,5 போல உள்ளிடவும். பக்க எண்கள் 1-ல் தொடங்கும்.",
        "range_invalid": "பக்க வரம்பு தவறானது. {pages} வரை 1-3,5 போல உள்ளிடவும்; ஒரே பக்கத்தை மீண்டும் சேர்க்க வேண்டாம்.",
        "pdf_action_prompt": "இந்த PDF-ஐ என்ன செய்ய விரும்புகிறீர்கள்?",
        "active_session": "ஒரு பணி முடியாமல் உள்ளது. புதியதைத் தொடங்கும் முன் தொடரவும் அல்லது ரத்து செய்யவும்.",
        "cancelled": "பணி ரத்து செய்யப்பட்டது. நிலுவையிலுள்ள கோப்புகள் நீக்கப்பட்டன.",
        "expired": "அமர்வு காலாவதியானதால் கோப்புகள் நீக்கப்பட்டன. மெனுவிலிருந்து மீண்டும் தொடங்கவும்.",
        "no_session": "செயலில் பணி இல்லை. மெனுவிலிருந்து ஒரு கருவியைத் தேர்ந்தெடுக்கவும்.",
        "feature_later": "இந்த அம்சம் அடுத்த கட்டத்தில் சேர்க்கப்படும். இப்போது படங்கள் → PDF, இணை அல்லது பிரி பயன்படுத்தவும்.",
        "more_later": "மேலும் கருவிகள் அடுத்த கட்டங்களில் சேர்க்கப்படும். இப்போது படங்கள் → PDF, இணை அல்லது பிரி பயன்படுத்தவும்.",
        "wrong_file": "இந்த படிக்கு {kind} தேவை. சரியான கோப்பை அனுப்பவும் அல்லது பின்/ரத்து என்பதைத் தேர்ந்தெடுக்கவும்.",
        "size_file": "இந்தக் கோப்பு 20 MB பதிவிறக்க வரம்பை மீறுகிறது. சிறிய கோப்பைத் தேர்ந்தெடுக்கவும்.",
        "size_session": "இந்தப் பணியின் மொத்த கோப்பு வரம்பான 100 MB எட்டப்பட்டது. ரத்து செய்து சிறிய கோப்புகளைப் பயன்படுத்தவும்.",
        "merge_limit": "{limit} PDF-கள் வந்துவிட்டன. இப்போது இணைக்கவும் அல்லது ரத்து செய்து மீண்டும் தொடங்கவும்.",
        "size_output": "{name} Telegram-இன் 50 MB அனுப்பும் வரம்பை மீறுகிறது. சிறிய கோப்புகளைப் பயன்படுத்தி மீண்டும் முயற்சிக்கவும்.",
        "kind_image": "ஒரு படம்",
        "kind_pdf": "ஒரு PDF",
        "kind_image_or_pdf": "ஒரு படம் அல்லது PDF",
        "kind_requested": "கேட்ட கோப்பு வகை",
        "download_progress": "{name} பதிவிறக்கி சரிபார்க்கப்படுகிறது…",
        "download_failed": "Telegram-இல் இருந்து கோப்பைப் பதிவிறக்க முடியவில்லை. மீண்டும் அனுப்பவும்.",
        "image_bad": "இந்தப் படத்தைப் படிக்க முடியவில்லை. ஆதரிக்கப்படும் படக் கோப்பை அனுப்பி மீண்டும் முயற்சிக்கவும்.",
        "image_too_large_pixels": "இந்தப் படத்தில் செயலாக்க முடியாத அளவு பிக்சல்கள் உள்ளன. சிறிய படத்தைத் தேர்ந்தெடுக்கவும்.",
        "pdf_invalid": "இந்த PDF-ஐப் படிக்க முடியவில்லை. சரியாகத் திறக்கிறதா என்று பார்த்து மீண்டும் அனுப்பவும்.",
        "pdf_encrypted": "இந்த PDF கடவுச்சொல்லால் பாதுகாக்கப்பட்டுள்ளது. கடவுச்சொல் அம்சம் இரண்டாம் கட்டத்தில் வரும்.",
        "name_invalid": "இந்தப் பெயரைப் பயன்படுத்த முடியாது. குறுகிய கோப்புப் பெயரை உள்ளிடவும்.",
        "processing_images": "{total}-இல் {current} PDF உருவாக்கப்படுகிறது…",
        "processing_merge": "{count} PDF-கள் இணைக்கப்படுகின்றன…",
        "processing_split": "தேர்ந்தெடுத்த பக்கங்கள் தயாராகின்றன…",
        "sending": "{total}-இல் {current} கோப்பு அனுப்பப்படுகிறது…",
        "send_failed": "{name} அனுப்ப முடியவில்லை. கோப்பு அளவு/இணைப்பைச் சரிபார்த்து மீண்டும் முயற்சிக்கவும்.",
        "complete_images": "உங்கள் PDF கோப்பு(கள்) தயார்.",
        "complete_merge": "இணைக்கப்பட்ட PDF தயார்.",
        "complete_split": "பிரிக்கப்பட்ட PDF தயார்.",
        "status_none": "செயலில் பணி இல்லை. மெனுவிலிருந்து ஒரு கருவியைத் தேர்ந்தெடுக்கவும்.",
        "status_active": "{action}: {count} கோப்பு(கள்) நிலுவையில் உள்ளன. 30 நிமிடங்களுக்குப் பிறகு நீக்கப்படும்.",
        "status_action": "செயலில் உள்ள பணி",
    },
}


@dataclass(slots=True)
class StoredFile:
    name: str
    data: bytes
    page_count: int = 0


@dataclass(slots=True)
class UserSession:
    action: str
    stage: str
    files: list[StoredFile] = field(default_factory=list)
    image_output: str = "single"
    base_name: str | None = None
    updated_at: float = field(default_factory=time)


class PdfInputError(ValueError):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class PageRangeError(ValueError):
    pass


SESSIONS: dict[int, UserSession] = {}
USER_LOCKS: dict[int, tuple[asyncio.Lock, int]] = {}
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


def send_self_ping(url: str) -> int:
    request = Request(url, method="HEAD")
    with urlopen(request, timeout=SELF_PING_TIMEOUT_SECONDS) as response:
        return response.status


async def self_ping(_context: ContextTypes.DEFAULT_TYPE):
    base_url = os.getenv("RENDER_EXTERNAL_URL")
    if not base_url:
        logging.warning("Self-ping skipped: RENDER_EXTERNAL_URL is not set")
        return

    url = f"{base_url.rstrip('/')}/health"
    try:
        status = await asyncio.to_thread(send_self_ping, url)
        if status != 200:
            logging.warning("Self-ping returned HTTP %d", status)
    except (HTTPException, OSError, URLError, ValueError) as error:
        logging.warning("Self-ping failed (%s)", type(error).__name__)


def t(context: ContextTypes.DEFAULT_TYPE, key: str, **values: object) -> str:
    language = context.user_data.get("lang", "en")
    return TEXTS[language][key].format(**values)


def active_session(user_id: int, now: float | None = None) -> UserSession | None:
    session = SESSIONS.get(user_id)
    if session is not None:
        current_time = time() if now is None else now
        if current_time - session.updated_at >= SESSION_RETENTION_SECONDS:
            SESSIONS.pop(user_id, None)
            return None
        session.updated_at = current_time
    return session


def expire_sessions(now: float | None = None) -> int:
    current_time = time() if now is None else now
    expired = [
        user_id for user_id, session in SESSIONS.items()
        if current_time - session.updated_at >= SESSION_RETENTION_SECONDS
    ]
    for user_id in expired:
        SESSIONS.pop(user_id, None)
    return len(expired)


async def cleanup_expired_sessions(_context: ContextTypes.DEFAULT_TYPE):
    removed = expire_sessions()
    if removed:
        logging.info("Removed %d expired user session(s)", removed)


@asynccontextmanager
async def user_update_lock(user_id: int) -> AsyncGenerator[None, None]:
    lock, references = USER_LOCKS.get(user_id, (asyncio.Lock(), 0))
    USER_LOCKS[user_id] = (lock, references + 1)
    acquired = False
    try:
        await lock.acquire()
        acquired = True
        yield
    finally:
        if acquired:
            lock.release()
        current_lock, references = USER_LOCKS[user_id]
        if references == 1:
            USER_LOCKS.pop(user_id, None)
        else:
            USER_LOCKS[user_id] = (current_lock, references - 1)


def serialize_user_updates(
    handler: Callable[[Update, ContextTypes.DEFAULT_TYPE], Awaitable[None]],
) -> Callable[[Update, ContextTypes.DEFAULT_TYPE], Awaitable[None]]:
    @wraps(handler)
    async def wrapped(update: Update, context: ContextTypes.DEFAULT_TYPE):
        user = update.effective_user
        if user is None:
            return await handler(update, context)
        async with user_update_lock(user.id):
            return await handler(update, context)

    return wrapped


def safe_stem(name: str) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", name.strip())
    if cleaned.lower().endswith(".pdf"):
        cleaned = cleaned[:-4]
    return cleaned.strip(" .")[:80]


def safe_display_name(name: str) -> str:
    cleaned = re.sub(r"[\r\n\x00-\x1f]+", " ", name).strip()
    return cleaned[:120] or "document.pdf"


def parse_page_range(value: str, page_count: int) -> list[int]:
    selected: list[int] = []
    seen: set[int] = set()
    parts = value.split(",")
    if not parts or any(not part.strip() for part in parts):
        raise PageRangeError

    for part in parts:
        match = re.fullmatch(r"\s*(\d+)\s*(?:-\s*(\d+)\s*)?", part)
        if match is None:
            raise PageRangeError
        start = int(match.group(1))
        end = int(match.group(2) or start)
        if start < 1 or end < start or end > page_count:
            raise PageRangeError
        pages = range(start, end + 1)
        if any(page in seen for page in pages):
            raise PageRangeError
        selected.extend(page - 1 for page in pages)
        seen.update(pages)
    return selected


def open_pdf(data: bytes) -> tuple[PdfReader, int]:
    try:
        reader = PdfReader(BytesIO(data), strict=False)
        if reader.is_encrypted:
            raise PdfInputError("encrypted")
        page_count = len(reader.pages)
    except PdfInputError:
        raise
    except (PdfReadError, OSError, ValueError, EOFError) as error:
        raise PdfInputError("invalid") from error
    if page_count < 1:
        raise PdfInputError("invalid")
    return reader, page_count


def merge_pdf_files(files: list[StoredFile]) -> bytes:
    writer = PdfWriter()
    readers: list[PdfReader] = []
    for item in files:
        reader, _ = open_pdf(item.data)
        readers.append(reader)
        writer.append(reader)
    output = BytesIO()
    writer.write(output)
    return output.getvalue()


def split_pdf_pages(data: bytes, page_indexes: list[int]) -> bytes:
    reader, page_count = open_pdf(data)
    if any(index < 0 or index >= page_count for index in page_indexes):
        raise PageRangeError
    writer = PdfWriter()
    for index in page_indexes:
        writer.add_page(reader.pages[index])
    output = BytesIO()
    writer.write(output)
    return output.getvalue()


def to_jpeg(data: bytes) -> bytes:
    with Image.open(BytesIO(data)) as source:
        if source.width * source.height > MAX_IMAGE_PIXELS:
            raise Image.DecompressionBombError("Image exceeds configured pixel limit")
        source.load()
        image = ImageOps.exif_transpose(source).convert("RGBA")
    page = Image.new("RGB", image.size, "white")
    page.paste(image, mask=image.getchannel("A"))
    output = BytesIO()
    page.save(output, "JPEG", quality=90, optimize=True)
    return output.getvalue()


def main_menu_keyboard(context: ContextTypes.DEFAULT_TYPE) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton(t(context, "menu_images"), callback_data="menu:images"),
        ],
        [
            InlineKeyboardButton(t(context, "menu_merge"), callback_data="menu:merge"),
            InlineKeyboardButton(t(context, "menu_split"), callback_data="menu:split"),
        ],
        [
            InlineKeyboardButton(t(context, "menu_language"), callback_data="menu:language"),
        ],
    ])


def nav_keyboard(context: ContextTypes.DEFAULT_TYPE) -> list[list[InlineKeyboardButton]]:
    return [[
        InlineKeyboardButton(t(context, "back"), callback_data="nav:menu"),
        InlineKeyboardButton(t(context, "cancel"), callback_data="nav:cancel"),
    ]]


def language_keyboard(context: ContextTypes.DEFAULT_TYPE) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("தமிழ்", callback_data="lang:ta"),
            InlineKeyboardButton("English", callback_data="lang:en"),
        ],
        [
            InlineKeyboardButton(t(context, "back"), callback_data="nav:menu"),
            InlineKeyboardButton(t(context, "cancel"), callback_data="nav:cancel"),
        ],
    ])


def session_keyboard(
    context: ContextTypes.DEFAULT_TYPE,
    session: UserSession,
) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    if session.stage == "collect_images":
        if session.files:
            rows.extend([
                [InlineKeyboardButton(t(context, "create_pdf"), callback_data="flow:images_done")],
                [InlineKeyboardButton(t(context, "remove_last"), callback_data="flow:remove_last")],
            ])
    elif session.stage == "choose_image_output":
        rows.extend([
            [InlineKeyboardButton(t(context, "one_pdf"), callback_data="flow:image_single")],
            [InlineKeyboardButton(t(context, "separate_pdfs"), callback_data="flow:image_separate")],
        ])
    elif session.stage == "image_name" or session.stage == "merge_name":
        rows.append([InlineKeyboardButton(t(context, "skip"), callback_data="flow:skip_name")])
    elif session.stage == "collect_pdfs" and len(session.files) >= 2:
        rows.append([
            InlineKeyboardButton(t(context, "merge_button"), callback_data="flow:merge")
        ])
    elif session.stage == "split_choice":
        rows.extend([
            [InlineKeyboardButton(t(context, "all_pages"), callback_data="flow:split_all")],
            [InlineKeyboardButton(t(context, "choose_range"), callback_data="flow:split_range")],
        ])
    elif session.stage == "pdf_action":
        rows.extend([
            [InlineKeyboardButton(t(context, "split_button"), callback_data="flow:pdf_split")],
            [InlineKeyboardButton(t(context, "merge_button"), callback_data="flow:pdf_merge")],
        ])
    rows.append([
        InlineKeyboardButton(t(context, "back"), callback_data="flow:back"),
        InlineKeyboardButton(t(context, "cancel"), callback_data="nav:cancel"),
    ])
    return InlineKeyboardMarkup(rows)


def session_prompt(
    context: ContextTypes.DEFAULT_TYPE,
    session: UserSession,
) -> str:
    if session.stage == "collect_images":
        if session.files:
            return t(context, "image_count", n=len(session.files))
        return t(context, "image_prompt", limit=MAX_IMAGES)
    if session.stage == "choose_image_output":
        return t(context, "image_output_prompt")
    if session.stage == "image_name":
        if session.image_output == "separate":
            return t(context, "separate_name_prompt")
        return t(context, "image_name_prompt")
    if session.stage == "collect_pdfs":
        if not session.files:
            return t(context, "merge_prompt")
        if len(session.files) == 1:
            return t(context, "merge_one", name=session.files[0].name)
        order = "\n".join(
            t(context, "merge_order_item", n=index, name=item.name)
            for index, item in enumerate(session.files, 1)
        )
        return f"{t(context, 'merge_prompt')}\n{order}"
    if session.stage == "merge_name":
        return t(context, "merge_name_prompt")
    if session.stage == "split_upload":
        return t(context, "split_upload_prompt")
    if session.stage == "split_choice":
        return t(context, "split_choice_prompt", pages=session.files[0].page_count)
    if session.stage == "split_range":
        return t(context, "split_range_prompt")
    return t(context, "pdf_action_prompt")


async def show_status(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    text: str,
    keyboard: InlineKeyboardMarkup | None = None,
):
    chat = update.effective_chat
    if chat is None:
        raise RuntimeError("Cannot display bot status without a chat")
    chat_id = chat.id
    message_id = context.user_data.get(STATUS_MESSAGE_ID)
    status_chat_id = context.user_data.get(STATUS_CHAT_ID)
    if message_id is not None and status_chat_id == chat_id:
        try:
            await context.bot.delete_message(chat_id=chat_id, message_id=message_id)
        except BadRequest as error:
            message = str(error).lower()
            if not any(term in message for term in (
                "message to delete not found",
                "message can't be deleted",
                "message cannot be deleted",
            )):
                raise
        context.user_data.pop(STATUS_MESSAGE_ID, None)
        context.user_data.pop(STATUS_CHAT_ID, None)
    sent = await context.bot.send_message(
        chat_id=chat_id,
        text=text,
        reply_markup=keyboard,
    )
    context.user_data[STATUS_MESSAGE_ID] = sent.message_id
    context.user_data[STATUS_CHAT_ID] = chat_id


async def show_session(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    session: UserSession,
):
    session.updated_at = time()
    await show_status(
        update,
        context,
        session_prompt(context, session),
        session_keyboard(context, session),
    )


async def show_home(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await show_status(
        update,
        context,
        t(context, "welcome"),
        main_menu_keyboard(context),
    )


async def show_active_session(update: Update, context: ContextTypes.DEFAULT_TYPE):
    session = active_session(update.effective_user.id)
    if session is None:
        await show_home(update, context)
        return
    await show_status(
        update,
        context,
        t(context, "active_session"),
        InlineKeyboardMarkup([
            [InlineKeyboardButton(t(context, "resume"), callback_data="flow:resume")],
            [
                InlineKeyboardButton(t(context, "back"), callback_data="nav:menu"),
                InlineKeyboardButton(t(context, "cancel"), callback_data="flow:cancel"),
            ],
        ]),
    )


def file_count(session: UserSession) -> int:
    return len(session.files)


def session_bytes(session: UserSession) -> int:
    return sum(len(item.data) for item in session.files)


async def begin_action(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    action: str,
):
    user_id = update.effective_user.id
    existing = active_session(user_id)
    if existing is not None:
        await show_active_session(update, context)
        return
    initial_stage = {
        "images": "collect_images",
        "merge": "collect_pdfs",
        "split": "split_upload",
    }.get(action, "placeholder")
    session = UserSession(action=action, stage=initial_stage)
    SESSIONS[user_id] = session
    await show_session(update, context, session)


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if "lang" not in context.user_data:
        await show_status(
            update,
            context,
            t(context, "language_prompt"),
            language_keyboard(context),
        )
        return
    if active_session(update.effective_user.id) is not None:
        await show_active_session(update, context)
    else:
        await show_home(update, context)


async def language_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await show_status(
        update,
        context,
        t(context, "language_prompt"),
        language_keyboard(context),
    )


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await show_status(
        update,
        context,
        t(context, "help"),
        main_menu_keyboard(context),
    )


async def status_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    session = active_session(update.effective_user.id)
    if session is None:
        await show_status(update, context, t(context, "status_none"), main_menu_keyboard(context))
        return
    await show_status(
        update,
        context,
        t(context, "status_active", action=t(context, "status_action"), count=file_count(session)),
        session_keyboard(context, session),
    )


async def cancel_session(update: Update, context: ContextTypes.DEFAULT_TYPE):
    SESSIONS.pop(update.effective_user.id, None)
    await show_status(
        update,
        context,
        t(context, "cancelled"),
        main_menu_keyboard(context),
    )


async def clear_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await cancel_session(update, context)


def is_pdf_document(document) -> bool:
    filename = (document.file_name or "").lower()
    mime_type = (document.mime_type or "").lower()
    return mime_type == "application/pdf" or filename.endswith(".pdf")


def is_image_document(document) -> bool:
    filename = (document.file_name or "").lower()
    mime_type = (document.mime_type or "").lower()
    return mime_type.startswith("image/") or filename.endswith(
        (".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff", ".gif")
    )


async def download_file(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    source,
    filename: str,
    keyboard: InlineKeyboardMarkup | None = None,
) -> bytes | None:
    size = getattr(source, "file_size", None)
    if size is not None and size > MAX_FILE_BYTES:
        await show_status(update, context, t(context, "size_file"), keyboard)
        return None
    await show_status(
        update,
        context,
        t(context, "download_progress", name=filename),
        keyboard,
    )
    try:
        telegram_file = await source.get_file()
        data = bytes(await telegram_file.download_as_bytearray())
    except (TelegramError, OSError):
        logging.info("Telegram file download failed")
        await show_status(update, context, t(context, "download_failed"), keyboard)
        return None
    if len(data) > MAX_FILE_BYTES:
        await show_status(update, context, t(context, "size_file"), keyboard)
        return None
    return data


def checked_pdf(data: bytes) -> tuple[PdfReader, int]:
    return open_pdf(data)


async def add_image(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    session: UserSession,
    source,
    filename: str,
):
    if len(session.files) >= MAX_IMAGES:
        await show_status(
            update,
            context,
            t(context, "image_limit", limit=MAX_IMAGES),
            session_keyboard(context, session),
        )
        return
    session.updated_at = time()
    data = await download_file(
        update,
        context,
        source,
        filename,
        session_keyboard(context, session),
    )
    if data is None:
        return
    try:
        jpeg = await asyncio.to_thread(to_jpeg, data)
    except Image.DecompressionBombError:
        await show_status(
            update,
            context,
            t(context, "image_too_large_pixels"),
            session_keyboard(context, session),
        )
        return
    except (OSError, ValueError):
        await show_status(update, context, t(context, "image_bad"), session_keyboard(context, session))
        return
    if session_bytes(session) + len(jpeg) > MAX_SESSION_BYTES:
        await show_status(update, context, t(context, "size_session"), session_keyboard(context, session))
        return
    session.files.append(StoredFile(name=filename, data=jpeg))
    await show_session(update, context, session)


async def add_pdf(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    session: UserSession,
    source,
    filename: str,
):
    if session.action == "merge" and len(session.files) >= MAX_MERGE_PDFS:
        await show_status(
            update,
            context,
            t(context, "merge_limit", limit=MAX_MERGE_PDFS),
            session_keyboard(context, session),
        )
        return
    session.updated_at = time()
    data = await download_file(
        update,
        context,
        source,
        filename,
        session_keyboard(context, session),
    )
    if data is None:
        return
    if session_bytes(session) + len(data) > MAX_SESSION_BYTES:
        await show_status(update, context, t(context, "size_session"), session_keyboard(context, session))
        return
    try:
        _, page_count = await asyncio.to_thread(checked_pdf, data)
    except PdfInputError as error:
        key = "pdf_encrypted" if error.reason == "encrypted" else "pdf_invalid"
        await show_status(update, context, t(context, key), session_keyboard(context, session))
        return
    session.files.append(StoredFile(name=filename, data=data, page_count=page_count))
    if session.action == "split":
        session.stage = "split_choice"
    await show_session(update, context, session)


async def handle_media(update: Update, context: ContextTypes.DEFAULT_TYPE):
    message = update.effective_message
    if message is None:
        return
    user_id = update.effective_user.id
    session = active_session(user_id)
    photo = message.photo[-1] if message.photo else None
    document = message.document
    if document is not None and document.file_name:
        filename = document.file_name
    elif document is not None and is_pdf_document(document):
        filename = "document.pdf"
    else:
        filename = f"image_{len(session.files) + 1 if session else 1}.jpg"
    filename = safe_display_name(filename)

    if photo is not None or (document is not None and is_image_document(document)):
        if session is None or session.action != "images" or session.stage != "collect_images":
            if session is None:
                await show_home(update, context)
            else:
                await show_status(
                    update,
                    context,
                    t(context, "wrong_file", kind=t(context, "kind_pdf")),
                    session_keyboard(context, session),
                )
            return
        source = photo or document
        await add_image(update, context, session, source, filename)
        return

    if document is not None and is_pdf_document(document):
        if session is None:
            data = await download_file(
                update,
                context,
                document,
                filename,
                InlineKeyboardMarkup(nav_keyboard(context)),
            )
            if data is None:
                return
            try:
                _, page_count = await asyncio.to_thread(checked_pdf, data)
            except PdfInputError as error:
                key = "pdf_encrypted" if error.reason == "encrypted" else "pdf_invalid"
                await show_status(
                    update,
                    context,
                    t(context, key),
                    InlineKeyboardMarkup(nav_keyboard(context)),
                )
                return
            session = UserSession(
                action="pdf_action",
                stage="pdf_action",
                files=[StoredFile(filename, data, page_count)],
            )
            SESSIONS[user_id] = session
            await show_session(update, context, session)
            return
        if session.action == "merge" and session.stage == "collect_pdfs":
            await add_pdf(update, context, session, document, filename)
            return
        if session.action == "split" and session.stage == "split_upload":
            await add_pdf(update, context, session, document, filename)
            return
        await show_status(
            update,
            context,
            t(
                context,
                "wrong_file",
                kind=t(
                    context,
                    "kind_image" if session.action == "images" else "kind_requested",
                ),
            ),
            session_keyboard(context, session),
        )
        return

    if session is None:
        await show_home(update, context)
    else:
        await show_status(
            update,
            context,
            t(context, "wrong_file", kind=t(context, "kind_image_or_pdf")),
            session_keyboard(context, session),
        )


async def text_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    message = update.effective_message
    if message is None:
        return
    session = active_session(update.effective_user.id)
    if session is None:
        await show_home(update, context)
        return
    value = message.text.strip()
    if session.stage in {"image_name", "merge_name"}:
        stem = safe_stem(value)
        if not stem:
            await show_status(
                update,
                context,
                t(context, "name_invalid"),
                session_keyboard(context, session),
            )
            return
        session.base_name = stem
        if session.stage == "image_name":
            await create_image_pdfs(update, context, session)
        else:
            await create_merged_pdf(update, context, session)
        return
    if session.stage == "split_range":
        try:
            page_indexes = parse_page_range(value, session.files[0].page_count)
        except PageRangeError:
            await show_status(
                update,
                context,
                t(context, "range_invalid", pages=session.files[0].page_count),
                session_keyboard(context, session),
            )
            return
        await create_split_pdf(update, context, session, page_indexes)
        return
    await show_session(update, context, session)


async def unknown_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    session = active_session(update.effective_user.id)
    if session is None:
        await show_home(update, context)
    else:
        await show_session(update, context, session)


async def image_done(update: Update, context: ContextTypes.DEFAULT_TYPE):
    session = active_session(update.effective_user.id)
    if session is None or session.action != "images":
        await show_status(update, context, t(context, "no_session"), main_menu_keyboard(context))
        return
    if not session.files:
        await show_status(
            update,
            context,
            t(context, "image_empty"),
            session_keyboard(context, session),
        )
        return
    session.stage = "choose_image_output"
    await show_session(update, context, session)


async def create_image_pdfs(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    session: UserSession,
):
    previous_stage = session.stage
    session.stage = "processing"
    outputs: list[tuple[str, bytes]] = []
    try:
        if session.image_output == "single":
            await show_status(
                update,
                context,
                t(context, "processing_images", current=1, total=1),
                session_keyboard(context, session),
            )
            data = await asyncio.to_thread(
                img2pdf.convert,
                [item.data for item in session.files],
            )
            outputs.append((f"{session.base_name or 'images'}.pdf", data))
        else:
            for index, item in enumerate(session.files, 1):
                session.stage = "processing"
                await show_status(
                    update,
                    context,
                    t(context, "processing_images", current=index, total=len(session.files)),
                    session_keyboard(context, session),
                )
                data = await asyncio.to_thread(img2pdf.convert, [item.data])
                stem = session.base_name or "image"
                outputs.append((f"{stem}_{index}.pdf", data))
    except (OSError, ValueError, img2pdf.ImageOpenError):
        session.stage = previous_stage
        logging.info("Image-to-PDF conversion failed")
        await show_status(
            update,
            context,
            t(context, "image_bad"),
            session_keyboard(context, session),
        )
        return
    await deliver_outputs(
        update,
        context,
        session,
        outputs,
        "complete_images",
        previous_stage,
    )


async def create_merged_pdf(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    session: UserSession,
):
    if len(session.files) < 2:
        session.stage = "collect_pdfs"
        await show_status(
            update,
            context,
            t(context, "merge_need_two"),
            session_keyboard(context, session),
        )
        return
    previous_stage = session.stage
    session.stage = "processing"
    await show_status(
        update,
        context,
        t(context, "processing_merge", count=len(session.files)),
        session_keyboard(context, session),
    )
    try:
        data = await asyncio.to_thread(merge_pdf_files, session.files)
    except PdfInputError as error:
        session.stage = previous_stage
        key = "pdf_encrypted" if error.reason == "encrypted" else "pdf_invalid"
        await show_status(update, context, t(context, key), session_keyboard(context, session))
        return
    except (PdfReadError, OSError, ValueError):
        session.stage = previous_stage
        logging.info("PDF merge failed")
        await show_status(update, context, t(context, "pdf_invalid"), session_keyboard(context, session))
        return
    name = f"{session.base_name or 'merged'}.pdf"
    await deliver_outputs(
        update,
        context,
        session,
        [(name, data)],
        "complete_merge",
        previous_stage,
    )


async def create_split_pdf(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    session: UserSession,
    page_indexes: list[int],
):
    previous_stage = session.stage
    session.stage = "processing"
    await show_status(
        update,
        context,
        t(context, "processing_split"),
        session_keyboard(context, session),
    )
    try:
        data = await asyncio.to_thread(
            split_pdf_pages,
            session.files[0].data,
            page_indexes,
        )
    except (PdfInputError, PdfReadError, OSError, ValueError):
        session.stage = previous_stage
        logging.info("PDF split failed")
        await show_status(update, context, t(context, "pdf_invalid"), session_keyboard(context, session))
        return
    original_stem = safe_stem(session.files[0].name) or "split"
    await deliver_outputs(
        update,
        context,
        session,
        [(f"{original_stem}_split.pdf", data)],
        "complete_split",
        previous_stage,
    )


async def deliver_outputs(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    session: UserSession,
    outputs: list[tuple[str, bytes]],
    completed_key: str,
    recovery_stage: str,
):
    oversized = next((name for name, data in outputs if len(data) > MAX_OUTPUT_BYTES), None)
    if oversized is not None:
        session.stage = recovery_stage
        await show_status(
            update,
            context,
            t(context, "size_output", name=oversized),
            session_keyboard(context, session),
        )
        return
    chat = update.effective_chat
    if chat is None:
        raise RuntimeError("Cannot send PDF without a chat")
    for index, (name, data) in enumerate(outputs, 1):
        await show_status(
            update,
            context,
            t(context, "sending", current=index, total=len(outputs)),
            session_keyboard(context, session),
        )
        try:
            await context.bot.send_document(
                chat_id=chat.id,
                document=BytesIO(data),
                filename=name,
                caption=t(context, completed_key),
            )
        except TelegramError:
            session.stage = recovery_stage
            logging.info("Telegram failed to send generated PDF")
            await show_status(
                update,
                context,
                t(context, "send_failed", name=name),
                session_keyboard(context, session),
            )
            return
    SESSIONS.pop(update.effective_user.id, None)
    await show_status(update, context, t(context, completed_key), main_menu_keyboard(context))


async def handle_back(update: Update, context: ContextTypes.DEFAULT_TYPE):
    session = active_session(update.effective_user.id)
    if session is None:
        await show_home(update, context)
        return
    if session.stage in {"collect_images", "collect_pdfs", "split_upload"}:
        if not session.files:
            SESSIONS.pop(update.effective_user.id, None)
        await show_home(update, context)
        return
    if session.stage in {"image_name", "choose_image_output"}:
        if session.stage == "image_name":
            session.stage = "choose_image_output"
        else:
            session.stage = "collect_images"
    elif session.stage == "merge_name":
        session.stage = "collect_pdfs"
    elif session.stage == "split_range":
        session.stage = "split_choice"
    elif session.stage == "split_choice":
        session.files.clear()
        session.stage = "split_upload"
    elif session.stage == "processing":
        await show_status(
            update,
            context,
            t(context, "active_session"),
            session_keyboard(context, session),
        )
        return
    else:
        await show_status(
            update,
            context,
            t(context, "active_session"),
            InlineKeyboardMarkup([
                [InlineKeyboardButton(t(context, "resume"), callback_data="flow:resume")],
                [
                    InlineKeyboardButton(t(context, "back"), callback_data="nav:menu"),
                    InlineKeyboardButton(t(context, "cancel"), callback_data="flow:cancel"),
                ],
            ]),
        )
        return
    await show_session(update, context, session)


async def buttons(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if query is None or query.data is None:
        return
    await query.answer()
    data = query.data

    if data.startswith("lang:"):
        context.user_data["lang"] = data.split(":", 1)[1]
        await show_home(update, context)
        return
    if data == "nav:menu":
        await show_home(update, context)
        return
    if data == "nav:cancel":
        await cancel_session(update, context)
        return
    if data.startswith("menu:"):
        action = data.split(":", 1)[1]
        if action == "language":
            await show_status(update, context, t(context, "language_prompt"), language_keyboard(context))
        elif action in {"images", "merge", "split"}:
            await begin_action(update, context, action)
        return
    if data == "flow:cancel":
        await cancel_session(update, context)
    elif data == "flow:resume":
        session = active_session(update.effective_user.id)
        if session is None:
            await show_home(update, context)
        else:
            await show_session(update, context, session)
    elif data == "flow:back":
        await handle_back(update, context)
    elif data == "flow:images_done":
        await image_done(update, context)
    elif data == "flow:remove_last":
        session = active_session(update.effective_user.id)
        if session is None or session.action != "images" or session.stage != "collect_images":
            await show_status(update, context, t(context, "no_session"), main_menu_keyboard(context))
        elif not session.files:
            await show_status(
                update,
                context,
                t(context, "image_empty"),
                session_keyboard(context, session),
            )
        else:
            session.files.pop()
            await show_session(update, context, session)
    elif data in {"flow:image_single", "flow:image_separate"}:
        session = active_session(update.effective_user.id)
        if session is None or session.action != "images":
            await show_home(update, context)
            return
        session.image_output = "single" if data == "flow:image_single" else "separate"
        session.stage = "image_name"
        await show_session(update, context, session)
    elif data == "flow:skip_name":
        session = active_session(update.effective_user.id)
        if session is None:
            await show_home(update, context)
        elif session.stage == "image_name":
            session.base_name = None
            await create_image_pdfs(update, context, session)
        elif session.stage == "merge_name":
            session.base_name = None
            await create_merged_pdf(update, context, session)
    elif data == "flow:merge":
        session = active_session(update.effective_user.id)
        if session is None or session.action != "merge":
            await show_home(update, context)
        elif len(session.files) < 2:
            await show_status(
                update,
                context,
                t(context, "merge_need_two"),
                session_keyboard(context, session),
            )
        else:
            session.stage = "merge_name"
            await show_session(update, context, session)
    elif data == "flow:split_all":
        session = active_session(update.effective_user.id)
        if session is None or session.action != "split" or not session.files:
            await show_home(update, context)
        else:
            await create_split_pdf(
                update,
                context,
                session,
                list(range(session.files[0].page_count)),
            )
    elif data == "flow:split_range":
        session = active_session(update.effective_user.id)
        if session is None or session.action != "split" or not session.files:
            await show_home(update, context)
        else:
            session.stage = "split_range"
            await show_session(update, context, session)
    elif data in {"flow:pdf_split", "flow:pdf_merge"}:
        session = active_session(update.effective_user.id)
        if session is None or session.action != "pdf_action" or not session.files:
            await show_home(update, context)
        elif data == "flow:pdf_split":
            session.action = "split"
            session.stage = "split_choice"
            await show_session(update, context, session)
        else:
            session.action = "merge"
            session.stage = "collect_pdfs"
            await show_session(update, context, session)


async def pdf_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    session = active_session(update.effective_user.id)
    if session is not None and session.action == "images":
        if session.stage == "collect_images":
            await image_done(update, context)
        else:
            await show_session(update, context, session)
    else:
        await begin_action(update, context, "images")


async def application_error(update: object, context: ContextTypes.DEFAULT_TYPE):
    error_name = type(context.error).__name__ if context.error is not None else "UnknownError"
    logging.error("Unhandled bot update (%s)", error_name)


def main():
    token = os.getenv("PDF_BOT_TOKEN")
    if not token:
        raise SystemExit("PDF_BOT_TOKEN is missing in the .env file or Render environment")
    app = (
        ApplicationBuilder()
        .token(token)
        .concurrent_updates(16)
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
        cleanup_expired_sessions,
        interval=SESSION_CLEANUP_INTERVAL_SECONDS,
        first=SESSION_CLEANUP_INTERVAL_SECONDS,
        name="expire-user-files",
    )
    app.job_queue.run_repeating(
        self_ping,
        interval=SELF_PING_INTERVAL_SECONDS,
        first=SELF_PING_INTERVAL_SECONDS,
        name="self-ping",
    )
    app.add_handler(CommandHandler("start", serialize_user_updates(start)))
    app.add_handler(CommandHandler("lang", serialize_user_updates(language_command)))
    app.add_handler(CommandHandler("help", serialize_user_updates(help_command)))
    app.add_handler(CommandHandler("status", serialize_user_updates(status_command)))
    app.add_handler(CommandHandler("clear", serialize_user_updates(clear_command)))
    app.add_handler(CommandHandler("pdf", serialize_user_updates(pdf_command)))
    app.add_handler(MessageHandler(
        filters.PHOTO | filters.Document.ALL,
        serialize_user_updates(handle_media),
    ))
    app.add_handler(MessageHandler(
        filters.TEXT & ~filters.COMMAND,
        serialize_user_updates(text_message),
    ))
    app.add_handler(CallbackQueryHandler(serialize_user_updates(buttons)))
    app.add_error_handler(application_error)
    app.run_polling()


if __name__ == "__main__":
    main()
