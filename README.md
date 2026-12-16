# Telegram PDF Bot

Send Telegram photos or image documents and the bot combines them into one PDF.

## Setup

1. Create a Telegram bot with [BotFather](https://t.me/BotFather) and copy its token.
2. Put the token in `.env`:

   ```text
   PDF_BOT_TOKEN=your_token_here
   ```

3. Install dependencies and run:

   ```powershell
   py -m pip install -r requirements.txt
   py pdf_bot.py
   ```

## Deploy on Render

The bot runs Telegram long polling alongside a small HTTP health endpoint for Render. The included `render.yaml` configures a **Web Service** that listens on Render's `PORT` and responds to health checks at `/health`. Create a Blueprint from this repository and set `PDF_BOT_TOKEN` in the service's Render environment before deploying. Do not commit the `.env` file.

## Commands

- `/start` or `/lang` - choose English or Tamil
- `/help` - show commands
- `/status` - show the pending image count
- `/pdf` - create the PDF
- `/clear` - clear pending images

The maximum is 30 images per PDF and 20 MB per image. Pending images are kept only in memory and automatically deleted seven days after each upload. They are also cleared if the bot restarts. `/clear` removes them immediately. This applies to the bot's pending copies; PDFs already delivered to Telegram chats remain subject to Telegram's chat retention and deletion controls.
