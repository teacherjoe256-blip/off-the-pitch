# Off The Pitch bot

Posts footballers' lives off the pitch (social media posts, partners, holidays,
cars, birthdays...) to the Telegram channel **@offthepitchofficial**.

- Runs every hour on GitHub Actions, free. Your PC does not need to be on.
- Max 12 posts a day, one per hour, none between midnight and 7am Kampala time.
- Each post: funny hook, picture, short summary, source name.

## Change things
- **Players:** edit `players.txt` (about 730 players: top-5-league clubs, AFCON stars, icons, legends).
- **Posts per day / channel:** top of `bot.py`.

## Secrets needed (Settings > Secrets and variables > Actions)
- `TELEGRAM_BOT_TOKEN`: from @BotFather
- `GEMINI_API_KEY`: from Google AI Studio

## Run it now
Actions tab > "Post to Off The Pitch" > Run workflow.
