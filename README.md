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

This bot uses Telegram long polling and does not serve HTTP requests. Deploy it as a **Background Worker**, not a Web Service. The included `render.yaml` sets the worker build and start commands. Create a Blueprint from this repository and set `PDF_BOT_TOKEN` in the worker's Render environment before deploying. Do not commit the `.env` file.

## Commands

- `/start` or `/lang` - choose English or Tamil
- `/help` - show commands
- `/status` - show the pending image count
- `/pdf` - create the PDF
- `/clear` - clear pending images

The maximum is 30 images per PDF and 20 MB per image. Pending images are kept only in memory and automatically deleted seven days after each upload. They are also cleared if the bot restarts. `/clear` removes them immediately. This applies to the bot's pending copies; PDFs already delivered to Telegram chats remain subject to Telegram's chat retention and deletion controls.
