"""
Off The Pitch - Telegram channel auto-poster.

Reads football news feeds, keeps only stories about famous players' lives
off the pitch (social media posts, partners, holidays, cars, birthdays...),
asks an AI (Groq) for a funny hook and a short summary, and posts them to the
Telegram channel with the story's picture and the source site's name.

Runs once and exits. GitHub Actions starts it every hour.

Secrets (set in GitHub > Settings > Secrets and variables > Actions):
  TELEGRAM_BOT_TOKEN   token from @BotFather
  GROQ_API_KEY         key from console.groq.com (free; writes hooks + summaries)
  GEMINI_API_KEY       optional backup AI
"""

import datetime as dt
import difflib
import hashlib
import html
import json
import os
import re
import sys
import time
import unicodedata
from pathlib import Path

import feedparser
import requests

# ------------------------------------------------------------------ settings
CHANNEL = os.environ.get("CHANNEL", "@offthepitchofficial")
MAX_POSTS_PER_DAY = int(os.environ.get("MAX_POSTS_PER_DAY", "48"))
MAX_AI_CHECKS_PER_RUN = 15         # stories the AI looks at per run
MAX_QUEUE = 8                      # approved stories saved for later slots
QUEUE_MAX_AGE_HOURS = 24
SAME_PLAYER_GAP_HOURS = 6          # no same player twice within this time
MAX_POSTS_PER_RUN = int(os.environ.get("MAX_POSTS_PER_RUN", "1"))
QUIET_START, QUIET_END = 0, 0          # no quiet hours: posts day and night
TZ = dt.timezone(dt.timedelta(hours=3))  # Africa/Kampala
MAX_STORY_AGE_HOURS = 36
DRY_RUN = os.environ.get("DRY_RUN") == "1"   # print instead of posting

GEMINI_MODELS = [m for m in [os.environ.get("GEMINI_MODEL"),
                 "gemini-3.5-flash-lite", "gemini-3.8-flash",
                 "gemini-flash-lite-latest", "gemini-flash-latest"] if m]

FEEDS = {
    # football news
    "https://www.dailymail.co.uk/sport/football/index.rss": "Daily Mail",
    "https://www.dailymail.co.uk/sport/index.rss": "Daily Mail",
    "https://www.dailystar.co.uk/sport/football/?service=rss": "Daily Star",
    "https://www.thesun.co.uk/sport/football/feed/": "The Sun",
    "https://www.mirror.co.uk/sport/football/?service=rss": "Mirror",
    "https://www.independent.co.uk/sport/football/rss": "The Independent",
    "https://www.standard.co.uk/sport/football/rss": "Evening Standard",
    "https://metro.co.uk/sport/football/feed/": "Metro",
    "https://www.express.co.uk/posts/rss/78/football": "Express",
    "https://www.dailyrecord.co.uk/sport/football/?service=rss": "Daily Record",
    "https://www.givemesport.com/feed/": "GiveMeSport",
    "https://feeds.bbci.co.uk/sport/football/rss.xml": "BBC Sport",
    "https://www.liverpoolecho.co.uk/sport/football/?service=rss": "Liverpool Echo",
    "https://www.football.london/?service=rss": "Football.London",
    "https://www.manchestereveningnews.co.uk/sport/football/?service=rss": "Manchester Evening News",
    # Spain, Italy and beyond
    "https://www.marca.com/en/rss/football.xml": "Marca",
    "https://www.football-espana.net/feed": "Football Espana",
    "https://football-italia.net/feed/": "Football Italia",
    "https://kawowo.com/feed/": "Kawowo Sports",
    # celebrity / showbiz desks (where WAG and lifestyle stories often land)
    "https://www.dailymail.co.uk/tvshowbiz/index.rss": "Daily Mail",
    "https://www.mirror.co.uk/3am/?service=rss": "Mirror",
    "https://www.dailystar.co.uk/showbiz/?service=rss": "Daily Star",
}

# Stories about these things are what the channel is about
LIFESTYLE = re.compile(
    r"instagram|tiktok|snapchat|social media|\binsta\b|selfie|\bsnaps?\b|"
    r"\bposts?\b|posted|shares?\b|shared|took to|fans (react|go wild|spot|notice)|"
    r"wife|girlfriend|boyfriend|partner|fianc|\bwags?\b|wedding|engaged|engagement|"
    r"birthday|holiday|vacation|beach|yacht|mansion|house|home|supercar|"
    r"lamborghini|ferrari|rolls[- ]royce|bugatti|mercedes|private jet|watch|"
    r"outfit|fashion|tattoo|haircut|hairstyle|unrecognisable|loved-up|stuns|glam|"
    r"christmas|santa|baby|newborn|son\b|daughter|family|kids|party|dinner|"
    r"restaurant|music video|rapper|singer|celebrity|lavish|luxury|pictured|"
    r"charity|donat|foodbank|hospital visit|surprise|celebrat|funny|hilarious|"
    r"viral|banter|prank|danc|joke|laugh|emotional|tribute|opens up|podcast|"
    r"interview|gaming|fifa|ea fc|meets|fan |fans|gift|present|wears|shirt",
    re.I)

# Stories about these things are NOT what the channel is about
BLOCK = re.compile(
    r"betting|free bets?|\bbet\b|predictions?|preview|\btips?\b|\bodds\b|"
    r"\blive\b|how to watch|kick-off|on tv|player ratings|transfer news|"
    r"darts|boxing|wwe|ufc|cricket|rugby|tennis|golf|\bf1\b|nfl|nba|"
    r"died|death|dies|funeral|tragedy|arrested|court|charged|jailed|police|"
    r"abuse|assault|suicide|cancer|drugs ban|legal action|lawsuit|\bsues?\b|surgery",
    re.I)

# Without AI, a story needs one of these in the HEADLINE to be posted
TITLE_STRONG = re.compile(
    r"instagram|tiktok|snapchat|social media|\bsnaps?\b|selfie|wife|girlfriend|"
    r"fianc|\bwags?\b|wedding|engaged|birthday|holiday|vacation|beach|yacht|"
    r"mansion|supercar|\bcar\b|lamborghini|ferrari|rolls[- ]royce|private jet|"
    r"outfit|tattoo|haircut|unrecognisable|loved-up|christmas|santa|baby|"
    r"family|party|lavish|luxury|pictured|dances|youtube|fans react|celebrity",
    re.I)

HOOKS_FALLBACK = [
    "Life is good for some people 😮‍💨",
    "Off the pitch, but still scoring 😏",
    "The group chat is going to love this one 👀",
    "Ballers gonna ball, even on their day off 💸",
    "Football? Never heard of her 😂",
    "Main character energy 🎬",
]

ROOT = Path(__file__).parent
STATE_FILE = ROOT / "state.json"
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131 Safari/537.36"}


# ------------------------------------------------------------------ helpers
def log(*a):
    print(*a, flush=True)


# Surnames that are everyday words, first names or shared by many people.
# For these the bot needs the full name in the headline.
NO_SURNAME_ALONE = set("""
rice james white king young walker stones mount gray wood dunk pope can stage
ache said terrier orban baku samba edouard andre anthony scott collins foster
anderson rogers barry simon leon karl tomas arnold nicolas jackson smith cole
williams jones taylor johnson davies brown wilson ferguson garner gordon
barnes murphy henderson davis adams david gomes fernandes fernandez silva
martinez diaz perez gomez lopez garcia sanchez rodriguez gonzalez torres
moreno romero alvarez hernandez jimenez ramos pereira costa santos nunes
ruiz neto pedro guerra castro paz lang mir dias duro sow tah raum sano kane
mendes lopes simeone thuram fofana traore diallo sarr gueye camara keita
diarra kone toure ayew cole keane mohamed musa muller neves vieira junior
bailey hall palmer gallagher mendy dia boateng neville owen wright terry
richards carlos cafu becker alba busquets silva villa mata hazard kompany
lewis martin williams vivian larsson lorenzo maria paul roberto jesus
angel luis jose juan gaya abdul ali ahmed hegazi ashour tau
""".split())


def plain(text):
    """lower-case and remove accents, so 'Mbappé' == 'mbappe'."""
    text = unicodedata.normalize("NFKD", text or "")
    return "".join(ch for ch in text if not unicodedata.combining(ch)).lower()


def load_players():
    players = []
    for line in (ROOT / "players.txt").read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        names = [plain(n.strip()) for n in line.split("|") if n.strip()]
        first = names[0]
        parts = first.split()
        if len(parts) > 1:
            surname = parts[-1]
            if len(surname) >= 4 and surname not in NO_SURNAME_ALONE:
                names.append(surname)
            # "Van Dijk", "De Bruyne", "Mac Allister", "El Kaabi" style surnames
            if len(parts) > 2 and parts[-2] in {"van", "de", "di", "mac", "le", "el", "ben", "dos", "da", "ter", "del", "lo"}:
                names.append(" ".join(parts[-2:]))
        pat = re.compile(r"(?<![\w])(" + "|".join(re.escape(n) for n in set(names)) + r")(?![\w])")
        players.append((line.split("|")[0].strip(), pat))
    return players


def load_state():
    if STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    return {"seen": {}, "posted_titles": [], "daily": {}}


def save_state(state):
    cutoff = (dt.datetime.now(TZ) - dt.timedelta(days=7)).isoformat()
    state["seen"] = {k: v for k, v in state["seen"].items() if v >= cutoff}
    state["posted_titles"] = state["posted_titles"][-80:]
    keep_days = sorted(state["daily"])[-7:]
    state["daily"] = {d: state["daily"][d] for d in keep_days}
    STATE_FILE.write_text(json.dumps(state, indent=1, ensure_ascii=False), encoding="utf-8")


def key_for(link):
    return hashlib.sha1(link.split("?")[0].encode()).hexdigest()[:16]


def clean(text):
    text = re.sub(r"<[^>]+>", " ", text or "")
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


def entry_image(e):
    for k in ("media_content", "media_thumbnail"):
        for m in e.get(k) or []:
            if m.get("url"):
                return m["url"]
    for l in e.get("links", []):
        if l.get("type", "").startswith("image"):
            return l.get("href")
    return None


def entry_time(e):
    for k in ("published_parsed", "updated_parsed"):
        if e.get(k):
            return dt.datetime.fromtimestamp(time.mktime(e[k]), dt.timezone.utc)
    return dt.datetime.now(dt.timezone.utc)


def read_article(url):
    """Get the big picture and the opening paragraphs of the article."""
    try:
        r = requests.get(url, headers=UA, timeout=25)
        page = r.text
    except Exception as ex:
        log("  could not open article:", ex)
        return None, ""
    img = None
    for tag in re.findall(r"<meta[^>]+>", page):
        if re.search(r'(property|name)=["\'](og:image|twitter:image)["\']', tag):
            m = re.search(r'content=["\']([^"\']+)', tag)
            if m:
                img = html.unescape(m.group(1))
                break
    paras = [clean(p) for p in re.findall(r"<p[^>]*>(.*?)</p>", page, re.S)]
    paras = [p for p in paras if len(p) > 60 and "cookie" not in p.lower()]
    return img, " ".join(paras)[:1800]


# ------------------------------------------------------------------ AI
GROQ_MODELS = [m for m in [os.environ.get("GROQ_MODEL"),
               "openai/gpt-oss-120b", "openai/gpt-oss-20b"] if m]


def build_prompt(title, summary, body, already=()):
    done = "\n".join("- " + t for t in already) or "- (none)"
    return f"""You run a fun Telegram channel called "Off The Pitch" about famous
footballers' lives away from football: their social media posts, stories,
partners, holidays, cars, homes, fashion, families and celebrations.

Here is a news story:
HEADLINE: {title}
FEED SUMMARY: {summary}
ARTICLE TEXT: {body}

1. Decide if it fits the channel. It fits if it is mainly about a famous
   footballer (or famous retired footballer) as a PERSON rather than a
   player: personal life, lifestyle, social media posts, partners and family,
   fashion, cars, homes, holidays, birthdays, celebrations, charity visits,
   funny or viral moments, banter, light-hearted interview or press-conference
   moments, music, gaming, gifts and fan interactions. Stories about a
   footballer's partner, children or family fit if the footballer is part of
   the story. It does NOT fit if it is mainly a match report, tactics,
   transfer or contract news, injury news, about a manager, or about crime,
   court cases, illness, death or abuse.
2. If it fits, write:
   - "hook": ONE short funny line with 1-2 emojis about THIS story, that makes
     people want to read. Playful banter, never mean, never sexual.
   - "summary": 2-4 short sentences in your own words (do not copy the
     article's sentences). Always name the player in full in the first
     sentence. Give the key details: who, what they posted or did, and how
     fans reacted if mentioned. Max 450 characters. No links, no hashtags.

3. These stories were ALREADY posted recently. If this news is about the same
   event as any of them (even from a different site, with a different
   headline), it does NOT fit:
{done}

Reply with JSON only, no other text:
{{"fits": true or false, "reason": "a few words why", "hook": "...", "summary": "..."}}"""


def parse_json(text):
    m = re.search(r"\{.*\}", text or "", re.S)
    return json.loads(m.group(0)) if m else None


def ask_groq(prompt):
    key = os.environ.get("GROQ_API_KEY", "").strip()
    if not key:
        return None
    for model in GROQ_MODELS:
        try:
            r = requests.post("https://api.groq.com/openai/v1/chat/completions",
                              headers={"Authorization": f"Bearer {key}"},
                              json={"model": model, "temperature": 0.9,
                                    "messages": [{"role": "user", "content": prompt}]},
                              timeout=90)
        except Exception as ex:
            log("  groq error:", ex)
            continue
        if r.status_code == 429:
            wait = min(float(r.headers.get("retry-after", "15") or 15), 30)
            log(f"  groq {model} busy, waiting {wait:.0f}s")
            time.sleep(wait)
            try:
                r = requests.post("https://api.groq.com/openai/v1/chat/completions",
                                  headers={"Authorization": f"Bearer {key}"},
                                  json={"model": model, "temperature": 0.9,
                                        "messages": [{"role": "user", "content": prompt}]},
                                  timeout=90)
            except Exception as ex:
                log("  groq error:", ex)
                continue
        if r.status_code != 200:
            log(f"  groq {model} returned {r.status_code}: {r.text[:200]}")
            continue  # model retired or busy: try the next one
        try:
            data = parse_json(r.json()["choices"][0]["message"]["content"])
            if data is not None:
                log(f"  (written by {model})")
                return data
        except Exception as ex:
            log("  could not read groq reply:", ex)
    return None


def ask_gemini(prompt):
    key = os.environ.get("GEMINI_API_KEY")
    if not key:
        return None
    body_json = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"responseMimeType": "application/json", "temperature": 0.9},
    }
    for model in GEMINI_MODELS:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        try:
            r = requests.post(url, headers={"x-goog-api-key": key}, json=body_json, timeout=60)
        except Exception as ex:
            log("  gemini error:", ex)
            continue
        if r.status_code != 200:
            log(f"  gemini {model} returned {r.status_code}: {r.text[:200]}")
            continue
        try:
            return parse_json(r.json()["candidates"][0]["content"]["parts"][0]["text"])
        except Exception as ex:
            log("  could not read gemini reply:", ex)
    return None


def ask_ai(title, summary, body, already=()):
    """Groq first, Gemini as a backup. None means no AI is available."""
    prompt = build_prompt(title, summary, body, already)
    return ask_groq(prompt) or ask_gemini(prompt)


# ------------------------------------------------------------------ Telegram
def send(photo, caption):
    if DRY_RUN:
        log("----- DRY RUN POST -----")
        log("photo:", photo)
        log(caption)
        log("------------------------")
        return True
    token = os.environ["TELEGRAM_BOT_TOKEN"].strip()
    api = f"https://api.telegram.org/bot{token}"
    if photo:
        r = requests.post(f"{api}/sendPhoto", data={
            "chat_id": CHANNEL, "photo": photo, "caption": caption, "parse_mode": "HTML"}, timeout=60)
        if r.ok:
            return True
        log("  photo post failed, trying upload:", r.text[:200])
        try:
            img = requests.get(photo, headers=UA, timeout=30).content
            r = requests.post(f"{api}/sendPhoto", data={
                "chat_id": CHANNEL, "caption": caption, "parse_mode": "HTML"},
                files={"photo": ("pic.jpg", img)}, timeout=60)
            if r.ok:
                return True
            log("  upload failed:", r.text[:200])
        except Exception as ex:
            log("  upload failed:", ex)
    r = requests.post(f"{api}/sendMessage", data={
        "chat_id": CHANNEL, "text": caption, "parse_mode": "HTML"}, timeout=60)
    if not r.ok:
        log("  text post failed:", r.text[:300])
    return r.ok


def make_caption(hook, summary, source):
    cap = (f"<b>{html.escape(hook, quote=False)}</b>\n\n{html.escape(summary, quote=False)}\n\n"
           f"📰 Source: {html.escape(source, quote=False)}")
    return cap[:1024]



# ------------------------------------------------------------------ extras
BIRTHDAY_HOUR = 8          # birthday post at the first run after 8am Kampala
ON_THIS_DAY_HOUR = 14      # "on this day" at the first run after 2pm
MAX_POLLS_PER_DAY = 3
POLL_GAP_HOURS = 3
FOOTBALL_WORDS = re.compile(
    r"football|soccer|fifa|uefa|world cup|premier league|champions league|"
    r"european cup|ballon d'or|la liga|serie a|bundesliga|ligue 1|fa cup|"
    r"africa cup of nations|afcon|copa am|euro 19|euro 20|footballer|"
    r"manchester united|liverpool f|real madrid|barcelona|arsenal|chelsea|"
    r"juventus|ac milan|bayern|paris saint", re.I)

BIRTHDAY_LINES = [
    "Cake, candles and probably a Rolex 🎁",
    "Somebody check their Instagram stories tonight 👀",
    "The group chat is about to go crazy 🥳",
    "Another year richer, in every sense 💸",
]


def load_birthdays():
    try:
        return json.loads((ROOT / "birthdays.json").read_text(encoding="utf-8"))
    except Exception:
        return {}


def send_text(text):
    if DRY_RUN:
        log("----- DRY RUN TEXT -----\n" + text + "\n------------------------")
        return True
    token = os.environ["TELEGRAM_BOT_TOKEN"].strip()
    r = requests.post(f"https://api.telegram.org/bot{token}/sendMessage", data={
        "chat_id": CHANNEL, "text": text, "parse_mode": "HTML",
        "disable_web_page_preview": "true"}, timeout=60)
    if not r.ok:
        log("  text post failed:", r.text[:300])
    return r.ok


def send_poll(question, options):
    if DRY_RUN:
        log("----- DRY RUN POLL -----", question, options)
        return True
    token = os.environ["TELEGRAM_BOT_TOKEN"].strip()
    r = requests.post(f"https://api.telegram.org/bot{token}/sendPoll", data={
        "chat_id": CHANNEL, "question": question, "is_anonymous": "true",
        "options": json.dumps(options)}, timeout=60)
    if not r.ok:
        log("  poll failed:", r.text[:300])
    return r.ok


def birthday_post(now):
    """Players on our list born on today's date (real dates from Wikidata)."""
    md = now.strftime("%m-%d")
    people = []
    for name, info in load_birthdays().items():
        born = info.get("born", "")
        if born[5:] == md:
            age = now.year - int(born[:4])
            people.append((info.get("fame", 0), name, age))
    if not people:
        return None
    people.sort(reverse=True)
    people = people[:6]
    lines = [f"🎂 <b>{html.escape(n)}</b> turns <b>{a}</b> today" for _, n, a in people]
    head = "<b>🎉 Footballers' birthdays today!</b>" if len(people) > 1 else "<b>🎉 Birthday alert!</b>"
    line = BIRTHDAY_LINES[now.toordinal() % len(BIRTHDAY_LINES)]
    return f"{head}\n\n" + "\n".join(lines) + f"\n\n{line}\n\nDrop a 🎂 to wish them well!"


def on_this_day_post(now):
    """A real football moment from this date: a Wikipedia football event, or a
    legend's birth or death anniversary (dates from Wikidata)."""
    md = now.strftime("%m-%d")
    # 1. Wikipedia's "on this day" events about football
    url = f"https://en.wikipedia.org/api/rest_v1/feed/onthisday/all/{now:%m}/{now:%d}"
    events = []
    try:
        data = requests.get(url, headers={"User-Agent": "OffThePitchBot/1.0 (github.com/teacherjoe256-blip/off-the-pitch)"},
                            timeout=30).json()
        for kind in ("selected", "events"):
            for e in data.get(kind, []) or []:
                text = e.get("text", "")
                extra = " ".join(p.get("description", "") or "" for p in e.get("pages", []))
                if FOOTBALL_WORDS.search(text + " " + extra) and not re.search(
                        r"american football|nfl|super bowl|rugby|australian rules|gaelic|college football",
                        text + " " + extra, re.I):
                    events.append((e.get("year"), text))
    except Exception as ex:
        log("  on this day: could not read Wikipedia:", ex)
    if events:
        events.sort(key=lambda x: -(x[0] or 0))
        year, text = events[now.toordinal() % len(events)]
        prompt = f"""Rewrite this real football history fact as a short, fun Telegram post for
the channel "Off The Pitch". Keep every fact exactly as given; do not add any
new facts, names, numbers or details. 2 sentences max, 1-2 emojis.
FACT: On this day in {year}: {text}
Reply with JSON only: {{"post": "..."}}"""
        ai = ask_groq(prompt)
        body = (ai or {}).get("post") or f"{year}: {text}"
        return f"<b>📅 On this day in {year}</b>\n\n{html.escape(body)}"
    # 2. legends born or lost on this day
    try:
        legends = json.loads((ROOT / "legends.json").read_text(encoding="utf-8"))
    except Exception:
        legends = []
    on_birthday_list = set(load_birthdays())
    picks = []
    for p in legends:
        if p.get("died", "")[5:] == md:
            picks.append((p["fame"] + 5, "died", p))
        elif p.get("born", "")[5:] == md and p["name"] not in on_birthday_list:
            picks.append((p["fame"], "born", p))
    if not picks:
        log("  on this day: nothing for today")
        return None
    picks.sort(key=lambda x: -x[0])
    _, kind, p = picks[0]
    name = html.escape(p["name"])
    if kind == "died":
        year = p["died"][:4]
        return (f"<b>📅 On this day in {year}</b>\n\nThe football world lost <b>{name}</b>. "
                f"Gone but never forgotten 🕊️\n\nDrop a 🙏 for a true legend.")
    year = p["born"][:4]
    if p.get("died"):
        return (f"<b>📅 On this day in {year}</b>\n\nThe legendary <b>{name}</b> was born ⚽✨ "
                f"\n\nWhat's your favourite memory of him? 👇")
    age = now.year - int(year)
    return (f"<b>📅 On this day in {year}</b>\n\nFootball icon <b>{name}</b> was born. "
            f"He turns {age} today 🎂⚽\n\nDrop a 🎂 for the legend!")


POLL_TEMPLATES = [
    ("Who has the best drip? 👔🔥", "any"),
    ("Whose garage of cars would you take? 🏎️", "any"),
    ("Who would you swap lives with for a day? 💸", "any"),
    ("Who would you invite to your birthday party? 🎉", "any"),
    ("Who has the best hairstyle? 💇‍♂️", "any"),
    ("Who's the funniest footballer on social media? 😂", "any"),
    ("Who would you want as your neighbour? 🏡", "any"),
    ("Who would win a FIFA/EA FC match between them? 🎮", "any"),
    ("Which legend lived the best life off the pitch? 🌴", "legend"),
    ("Which legend had the best style back in the day? 😎", "legend"),
]


def poll_post(now):
    b = load_birthdays()
    stars = [n for n, i in b.items() if i.get("fame", 0) >= 60 and int(i["born"][:4]) >= 1988]
    legends = [n for n, i in b.items() if i.get("fame", 0) >= 70 and int(i["born"][:4]) < 1988]
    if len(stars) < 4 or len(legends) < 4:
        return None
    import random
    rnd = random.Random(now.strftime("%Y%m%d%H"))
    question, pool = rnd.choice(POLL_TEMPLATES)
    options = rnd.sample(legends if pool == "legend" else stars, 4)
    return question, options


# ------------------------------------------------------------------ main
def main():
    now = dt.datetime.now(TZ)
    today = now.date().isoformat()
    state = load_state()
    posted_today = state["daily"].get(today, 0)

    if not DRY_RUN and QUIET_START <= now.hour < QUIET_END:
        log("Quiet hours in Kampala, not posting now.")
        return
    if posted_today >= MAX_POSTS_PER_DAY:
        log(f"Already posted {posted_today} today. Done.")
        return

    if not DRY_RUN and not os.environ.get("TELEGRAM_BOT_TOKEN"):
        log("TELEGRAM_BOT_TOKEN secret is missing. Add it in GitHub > Settings > "
            "Secrets and variables > Actions, then run again.")
        sys.exit(1)

    players = load_players()
    candidates = []
    for feed_url, source in FEEDS.items():
        try:
            feed = feedparser.parse(requests.get(feed_url, headers=UA, timeout=30).content)
        except Exception as ex:
            log("feed failed:", source, ex)
            continue
        for e in feed.entries:
            title = clean(e.get("title"))
            link = e.get("link", "")
            if not title or not link or key_for(link) in state["seen"]:
                continue
            age = dt.datetime.now(dt.timezone.utc) - entry_time(e)
            if age > dt.timedelta(hours=MAX_STORY_AGE_HOURS):
                continue
            summary = clean(e.get("summary"))
            if BLOCK.search(title):
                continue
            who = next((n for n, p in players if p.search(plain(title))), None)
            if not who:
                continue
            score = 2 * len(LIFESTYLE.findall(title)) + len(LIFESTYLE.findall(summary))
            if score == 0:
                continue
            candidates.append({"title": title, "link": link, "summary": summary,
                               "source": source, "who": who, "score": score,
                               "image": entry_image(e), "age": age})

    # best first: most lifestyle-y, then newest
    candidates.sort(key=lambda c: (-c["score"], c["age"]))
    unique, titles = [], set()
    for c in candidates:  # the same story often appears in two feeds
        t = re.sub(r"[^a-z0-9]", "", plain(c["title"]))[:60]
        if t not in titles:
            titles.add(t)
            unique.append(c)
    candidates = unique
    log(f"{len(candidates)} possible stories")

    posts = 0
    ai_checks = 0
    recent = state.setdefault("recent_players", [])
    queue = state.setdefault("queue", [])
    decisions = state.setdefault("decisions", [])
    gap_start = (now - dt.timedelta(hours=SAME_PLAYER_GAP_HOURS)).isoformat()
    recent[:] = [r for r in recent if r[1] >= gap_start]
    q_start = (now - dt.timedelta(hours=QUEUE_MAX_AGE_HOURS)).isoformat()
    queue[:] = [q for q in queue if q["found"] >= q_start]

    def note(title, verdict, reason=""):
        decisions.append({"time": now.strftime("%d %b %H:%M"), "title": title[:140],
                          "verdict": verdict, "reason": reason[:120]})
        del decisions[:-80]

    def player_free(who):
        return not any(r[0] == who for r in recent)

    def publish(item):
        nonlocal posts, posted_today
        if not send(item["image"], make_caption(item["hook"], item["summary"], item["source"])):
            log("  Telegram refused the post. Is @OffThePitchBot an admin of the channel?")
            return False
        posts += 1
        posted_today += 1
        state["posted_titles"].append(item["title"])
        recent.append([item["who"], now.isoformat()])
        state["daily"][today] = posted_today
        note(item["title"], "POSTED")
        log("  POSTED:", item["title"][:90])
        return True

    def can_post():
        return posts < MAX_POSTS_PER_RUN and posted_today < MAX_POSTS_PER_DAY

    extras = state.setdefault("extras", {})
    # daily specials: birthdays in the morning, "on this day" in the afternoon
    if can_post() and now.hour >= BIRTHDAY_HOUR and extras.get("birthday") != today:
        extras["birthday"] = today
        text = birthday_post(now)
        if text and send_text(text):
            posts += 1; posted_today += 1; state["daily"][today] = posted_today
            note("Birthday post", "POSTED")
    if can_post() and now.hour >= ON_THIS_DAY_HOUR and extras.get("onthisday") != today:
        extras["onthisday"] = today
        text = on_this_day_post(now)
        if text and send_text(text):
            posts += 1; posted_today += 1; state["daily"][today] = posted_today
            note("On this day post", "POSTED")

    # first, stories approved in earlier runs and saved for a quiet slot
    for item in list(queue):
        if not can_post():
            break
        if player_free(item["who"]):
            queue.remove(item)
            publish(item)

    for c in candidates:
        if ai_checks >= MAX_AI_CHECKS_PER_RUN:
            break
        if not can_post() and len(queue) >= MAX_QUEUE:
            break
        if not player_free(c["who"]) and can_post() and len(queue) >= MAX_QUEUE:
            continue
        state["seen"][key_for(c["link"])] = now.isoformat()
        # skip the same story from another site
        known = state["posted_titles"] + [q["title"] for q in queue]
        if any(difflib.SequenceMatcher(None, c["title"].lower(), t.lower()).ratio() > 0.55
               for t in known):
            note(c["title"], "skipped", "same headline as an earlier story")
            continue
        log(f"Checking [{c['source']}] {c['title'][:100]}")
        big_img, body = read_article(c["link"])
        if ai_checks:
            time.sleep(4)
        ai_checks += 1
        ai = ask_ai(c["title"], c["summary"], body, known[-40:])
        if ai is not None:
            if not ai.get("fits"):
                note(c["title"], "rejected", str(ai.get("reason", "")))
                log("  AI says no:", ai.get("reason", ""))
                continue
            hook, summary = ai.get("hook", "").strip(), ai.get("summary", "").strip()
        else:
            if os.environ.get("GROQ_API_KEY", "").strip() or os.environ.get("GEMINI_API_KEY", "").strip():
                # AI is set up but busy right now: try this story again next run
                state["seen"].pop(key_for(c["link"]), None)
                note(c["title"], "kept for next run", "AI busy")
                log("  AI busy; stopping here and keeping the rest for next run")
                break
            if not TITLE_STRONG.search(c["title"]):
                note(c["title"], "skipped", "no AI available and not clearly lifestyle")
                continue
            hook = HOOKS_FALLBACK[int(key_for(c["link"]), 16) % len(HOOKS_FALLBACK)]
            summary = c["summary"] or c["title"]
            if len(summary) > 450:
                summary = summary[:447].rsplit(" ", 1)[0] + "..."
        if not hook or not summary:
            continue
        item = {"title": c["title"], "who": c["who"], "source": c["source"],
                "image": big_img or c["image"], "hook": hook, "summary": summary,
                "found": now.isoformat()}
        if can_post() and player_free(c["who"]):
            if not publish(item):
                state["seen"].pop(key_for(c["link"]), None)  # try again next run
                break
            time.sleep(3)
        elif len(queue) < MAX_QUEUE:
            queue.append(item)
            note(c["title"], "saved for later")
            log("  saved for a later slot")

    # nothing new to post: keep the channel alive with a fan poll
    if posts == 0 and posted_today < MAX_POSTS_PER_DAY:
        polls = extras.setdefault("polls", [])
        polls[:] = [p for p in polls if p[:10] == today]
        last = polls[-1] if polls else ""
        gap_ok = not last or (now - dt.datetime.fromisoformat(last)).total_seconds() >= POLL_GAP_HOURS * 3600
        if len(polls) < MAX_POLLS_PER_DAY and gap_ok:
            p = poll_post(now)
            if p and send_poll(*p):
                polls.append(now.isoformat())
                posts += 1; posted_today += 1; state["daily"][today] = posted_today
                note("Poll: " + p[0], "POSTED")

    lines = [f"{d['time']}  {d['verdict'].upper():16} {d['title']}" + (f"  ({d['reason']})" if d['reason'] else "")
             for d in reversed(decisions)]
    (ROOT / "decisions.txt").write_text("What the bot decided recently (newest first)\n\n"
                                        + "\n".join(lines) + "\n", encoding="utf-8")
    save_state(state)
    log(f"Done. Posted {posts} now, {posted_today} today, {len(queue)} waiting.")


def check_ai():
    """Test the AI keys without posting. Writes the result to ai-check.txt."""
    out = [f"checked at {dt.datetime.now(TZ).isoformat()}"]
    for name in ("TELEGRAM_BOT_TOKEN", "GROQ_API_KEY", "GEMINI_API_KEY"):
        v = os.environ.get(name, "")
        out.append(f"{name}: {'present, ' + str(len(v)) + ' characters' if v else 'MISSING'}"
                   + (", has spaces/new lines around it" if v and v != v.strip() else ""))
    key = os.environ.get("GROQ_API_KEY", "").strip()
    if key:
        for model in GROQ_MODELS:
            try:
                r = requests.post("https://api.groq.com/openai/v1/chat/completions",
                                  headers={"Authorization": f"Bearer {key}"},
                                  json={"model": model, "messages": [
                                      {"role": "user", "content": "Reply with the word OK"}]},
                                  timeout=60)
                out.append(f"groq {model}: HTTP {r.status_code} {r.text[:300]}")
            except Exception as ex:
                out.append(f"groq {model}: error {ex}")
    (ROOT / "ai-check.txt").write_text("\n".join(out) + "\n", encoding="utf-8")
    print("\n".join(out))


if __name__ == "__main__":
    if "--check-ai" in sys.argv:
        check_ai()
        sys.exit(0)
    try:
        main()
    except KeyError as ex:
        log(f"Missing secret: {ex}. Add it in GitHub > Settings > Secrets and variables > Actions.")
        sys.exit(1)
