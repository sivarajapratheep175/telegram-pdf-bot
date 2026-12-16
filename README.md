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

## Commands

- `/start` or `/lang` - choose English or Tamil
- `/help` - show commands
- `/status` - show the pending image count
- `/pdf` - create the PDF
- `/clear` - clear pending images

The maximum is 30 images per PDF and 20 MB per image. Pending images are kept only in memory and are cleared when the bot restarts.
