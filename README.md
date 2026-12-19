# Off The Pitch bot

Posts footballers' lives off the pitch (social media posts, partners, holidays,
cars, birthdays...) to the Telegram channel **@offthepitchofficial**.

- Runs every 30 minutes on GitHub Actions, day and night, free (public project). Your PC does not need to be on.
- One post per run, up to 48 a day. No repeats: same article, same story from another site, or the same player within 6 hours are all skipped.
- About 20 news sources (football desks plus showbiz desks where WAG/lifestyle stories land).
- Each post: funny hook, picture, short summary, source name.

## Change things
- **Players:** edit `players.txt` (about 730 players: top-5-league clubs, AFCON stars, icons, legends).
- **Posts per day / channel:** top of `bot.py`.

## Secrets needed (Settings > Secrets and variables > Actions)
- `TELEGRAM_BOT_TOKEN`: from @BotFather
- `GEMINI_API_KEY`: from Google AI Studio

## Run it now
Actions tab > "Post to Off The Pitch" > Run workflow.

## Extra posts
- **Birthdays** (first run after 8am Kampala): players from `players.txt` born today, with real dates from Wikidata (`birthdays.json`).
- **On this day** (first run after 2pm): a football moment from Wikipedia's "on this day", or a legend's birth/death anniversary (`legends.json`). Skipped if there's nothing real for the date.
- **Fan polls**: when a run finds no new story, the bot posts a poll instead (max 3 a day, at least 3 hours apart).
