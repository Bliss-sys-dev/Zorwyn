# Zorwyn

Zorwyn is a feature-rich Discord bot built with `discord.py`, Components V2, and Lavalink. It combines moderation, server security, automod, music, leveling, tickets, logging, community tools, automation, and AI into one bot.

![Zorwyn](assets/emojis/Zorwyn.png)

---

## Features

| Category | What it does |
| --- | --- |
| **Moderation** | Ban, kick, timeout, purge, warnings, role management, channel and role info, case history |
| **Security** | Anti-nuke protection with per-module thresholds, honeypot channels, whitelist and punishment controls |
| **AutoMod** | Spam, invite, link, mention, caps, and word filters, plus safety tools |
| **Greetings** | Welcome and farewell cards, join DMs, and a server-facing join message |
| **Leveling** | Text and voice XP, rank cards, level rewards, and an activity tracker |
| **Music** | Lavalink playback, queue controls, synced lyrics, filters, a control panel, and a Discord Activity remote |
| **Voice** | VoiceMaster-style temporary channels and voice moderation |
| **Tickets** | Ticket panels, categories, transcripts, claiming, and staff controls |
| **Automation** | Auto-responder, auto-react, auto-role, and reaction roles |
| **Logging** | Message, member, moderation, and server event logs, including webhook logging |
| **Community** | Suggestions, polls, giveaways, feedback, and staff applications |
| **Tracking** | Invite tracking, member activity, and live leaderboards |
| **Utility** | Embeds, containers, timers, tags, server stats panels, updates, and self-roles |
| **AI** | Chat, explain, summarize, and image analysis through Gemini or Groq |
| **Info** | User, server, role, and channel information, plus a full help menu |

---

## Tech stack

- Python 3.11+ (3.12 recommended)
- `discord.py` 2.7 with Components V2
- `wavelink` 3.x and a Lavalink v4 node
- `aiohttp` for the music Activity web server
- `aiosqlite` for local storage
- `Pillow` for generated cards and images
- `python-dotenv` for configuration

---

## Requirements

1. **Python 3.11 or newer**
2. **A Discord application and bot token**
   - Enable **Presence**, **Server Members**, and **Message Content** intents in the Discord Developer Portal.
3. **A Lavalink v4 node** for music
   - Public nodes work, or run your own.
4. **At least one AI key** if you want AI commands:
   - `GEMINI_API_KEY` or `GOOGLE_API_KEY`
   - and/or `GROQ_API_KEY`

---

## Quick start

```bash
git clone git@gitlab.com:raisulislamsixnine/zorwyn.git
cd zorwyn
python -m venv .venv
```

Activate the virtual environment:

```bash
# Windows
.venv\Scripts\activate

# Linux / macOS
source .venv/bin/activate
```

Install dependencies and configure:

```bash
pip install -r requirements.txt
cp .env.example .env      # Windows: copy .env.example .env
```

Edit `.env` with your token and settings, then start the bot:

```bash
python main.py
```

Default prefix is `&`. Use `&help` or the slash command menu to explore commands.

---

## Environment variables

| Key | Required | Description |
| --- | --- | --- |
| `DISCORD_TOKEN` | Yes | Bot token from the Discord Developer Portal |
| `CLIENT_ID` | Yes | Application ID |
| `CLIENT_SECRET` | For Music Activity | OAuth2 client secret (`DISCORD_CLIENT_SECRET` also works) |
| `DEVELOPER_ID` | Yes | Primary owner/developer Discord user ID |
| `TEAM_IDS` | No | Comma-separated team member IDs shown in stats |
| `BOT_NAME` | No | Display name, defaults to `Zorwyn` |
| `BOT_PREFIX` | No | Command prefix, defaults to `&` |
| `BOT_STATUS_TYPE` | No | `streaming` or `listening` |
| `STREAM_URL` | For streaming status | Twitch or YouTube URL used for the streaming status |
| `SUPPORT_SERVER` | No | Support server invite used in help and join messages |
| `LAVALINK_HOST` | Music | Lavalink node hostname |
| `LAVALINK_PORT` | Music | Lavalink node port |
| `LAVALINK_PASSWORD` | Music | Lavalink node password |
| `LAVALINK_SECURE` | Music | `true` when the node uses HTTPS |
| `LAVALINK_URI` | Music | Alternative full node URI |
| `LAVALINK_NODES` | Music | Multiple nodes as `uri\|password,uri\|password` |
| `GEMINI_API_KEY` | AI | Google Gemini API key |
| `GROQ_API_KEY` | AI | Groq API key |
| `DATABASE_URL` | No | Reserved for Postgres/Supabase integration |
| `ACTIVITY_PORT` | No | Music Activity web server port; `PORT` is used automatically when set |
| `PUBLIC_URL` | No | Public dashboard URL |
| `WEBSITE` | No | Website shown in bot info |
| `STATUS_PAGE` | No | Status page URL |

> `DATABASE_URL` is stored for future use. The current build uses local SQLite and JSON storage.

---

## Deploying on Render

The repository includes a [`render.yaml`](render.yaml) blueprint that creates a **web service**.

1. In Render, create a new **Blueprint** from this GitLab repository.
2. Render reads `render.yaml` and provisions the service.
3. Add the secret environment variables in the Render dashboard:
   - `DISCORD_TOKEN`
   - `CLIENT_ID`
   - `CLIENT_SECRET`
   - `DEVELOPER_ID`
   - `LAVALINK_PASSWORD`
   - `GEMINI_API_KEY`
   - `DATABASE_URL`
4. Deploy.

The activity server binds to Render's `PORT` automatically, and `/` is used as the health check.

> **Free plan note:** Render free web services sleep after a period of inactivity, which disconnects the bot. Keep the service awake with an external pinger, or use an always-on instance.

---

## Project structure

```text
.
├── main.py                 # Bot entry point, cog loading, status rotation
├── cogs/                   # Feature modules (moderation, music, tickets, ...)
├── utils/                  # Shared helpers: config, UI, storage, logging
├── vision/                 # Emoji registry and partial emoji helpers
├── scripts/                # Emoji tools, audits, and maintenance scripts
├── assets/                 # Emoji art, fonts, and the Zorwyn logo
├── emojis.json             # Emoji definitions and fallbacks
├── render.yaml             # Render web service blueprint
├── requirements.txt
└── .env.example            # Environment template
```

---

## Emoji registry

Custom emojis are defined in `emojis.json` and uploaded to the bot application on startup. `emojis.uploaded.json` is a runtime cache of uploaded emoji IDs and is not committed.

The Zorwyn logo is registered as `HX_ZORWYN` and points to `assets/emojis/Zorwyn.png`. It is protected from being regenerated by `scripts/build_zorwyn_emojis.py`.

Useful scripts:

```bash
python scripts/verify_emojis.py
python scripts/upload_application_emojis.py
```

---

## Support

Open an issue on the GitLab repository:

<https://gitlab.com/raisulislamsixnine/zorwyn/-/issues>
