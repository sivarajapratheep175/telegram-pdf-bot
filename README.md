# Telegram PDF Bot

The bot supports English and Tamil. Phase 1 includes Images to PDF, PDF Merge, and PDF Split. Other menu entries are marked as coming in later phases.

## Windows setup

1. Create a Telegram bot with [BotFather](https://t.me/BotFather).
2. Set `PDF_BOT_TOKEN=your_token_here` in `.env` beside `pdf_bot.py`.
3. In PowerShell, install and test:

   ```powershell
   py -m pip install -r requirements.txt
   py -m unittest -v
   py pdf_bot.py
   ```

No separate software such as Tesseract is needed for Phase 1. OCR will be covered in Phase 3.

## Phase 1 workflows

- **Images to PDF:** Send up to 30 images, tap Done, choose one PDF or separate PDFs, then provide a name or Skip.
- **Merge:** Send 2–10 PDFs. The bot displays their arrival order; tap Merge, then provide a name or Skip.
- **Split:** Send a PDF, choose All pages or a range such as `1-3,5`.
- If a PDF is sent without selecting a tool, the bot asks whether to Split or add it to a Merge.

## Limits and privacy

- Maximum 20 MB per input file; maximum 50 MB per output PDF.
- A task can hold up to 100 MB total in memory.
- Each user's files are stored separately in process memory, never written to disk, and deleted after the task finishes, when cancelled, after 30 minutes of inactivity, or when the bot restarts.
- PDFs already sent to a Telegram chat remain subject to Telegram's chat retention and deletion controls.

## Render

`render.yaml` configures a Web Service. The bot runs Telegram polling and a small health endpoint on `0.0.0.0:$PORT` (`/health`). It self-pings this endpoint with a lightweight HEAD request every 10 minutes using Render's `RENDER_EXTERNAL_URL`. Set `PDF_BOT_TOKEN` in the Render environment; do not commit `.env`.
