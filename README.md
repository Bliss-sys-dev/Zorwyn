<div align="center">

<img src="assets/emojis/Zorwyn.png" width="120" alt="Zorwyn logo" />

# Zorwyn

**Your server's all-in-one Discord sidekick.**

Moderation · Security · AutoMod · Music · Leveling · Tickets · Giveaways · AI

[![Invite Zorwyn](https://img.shields.io/badge/Invite-Zorwyn-5865F2?style=for-the-badge&logo=discord&logoColor=white)](https://discord.com/oauth2/authorize?client_id=1579597705838207282&permissions=8&integration_type=0&scope=bot+applications.commands)
[![Support](https://img.shields.io/badge/Support-GitHub%20Issues-181717?style=for-the-badge&logo=github&logoColor=white)](https://github.com/Bliss-sys-dev/Zorwyn/issues)
[![Status](https://img.shields.io/badge/Status-Live-2ea043?style=for-the-badge&logo=render&logoColor=white)](https://zorwyn.onrender.com/)

[![Python](https://img.shields.io/badge/Python-3.12+-3776AB?style=flat-square&logo=python&logoColor=white)](https://www.python.org/)
[![discord.py](https://img.shields.io/badge/discord.py-2.7-5865F2?style=flat-square&logo=discord&logoColor=white)](https://discordpy.readthedocs.io/)
[![Lavalink](https://img.shields.io/badge/Lavalink-v4-FF6B6B?style=flat-square)](https://lavalink.dev/)
[![Last commit](https://img.shields.io/github/last-commit/Bliss-sys-dev/Zorwyn?style=flat-square)](https://github.com/Bliss-sys-dev/Zorwyn/commits/main)
[![Repo size](https://img.shields.io/github/repo-size/Bliss-sys-dev/Zorwyn?style=flat-square)](https://github.com/Bliss-sys-dev/Zorwyn)

</div>

---

## Features

| Area | What Zorwyn does |
| --- | --- |
| **Moderation** | Ban, softban, fakeban, kick, timeout, nickname, unban-all, lock/hide/slowmode, channel nuke, snipe, warnings, purge filters, chat/VC/react bans |
| **Security** | Anti-nuke filters, thresholds, punishments, whitelist, panic mode, raid shield, auto-restore, permission audit, incident history, honeypot channels |
| **AutoMod** | 10 native Discord AutoMod rules, per-rule punishment and mute time, keyword blacklist, channel/role whitelist, logging, automatic repair |
| **Welcome & Goodbye** | Generated welcome cards, presets, buttons, variables, rejoin messages, DM welcomes, per-server look and feel |
| **Leveling** | Text + voice XP, rank cards, level rewards, prestige, seasons, streaks, XP events, multipliers, blacklists, leaderboards |
| **Music** | Lavalink v4 playback, queue controls, loop/shuffle/seek, filters, synced lyrics, 24/7 mode, control panel, Discord Activity remote |
| **Voice** | VoiceMaster-style temporary channels, join-to-create, claim/name/limit/permit/transfer/kick/ban, voice moderation |
| **Tickets** | Ticket panels, categories, claiming, escalation, transcripts, close/reopen/delete, staff application flow |
| **Community** | Suggestions with voting and thresholds, polls, giveaways, feedback, staff applications |
| **Automation** | Auto-responder (exact/contains/starts-with), auto-react, auto-role, reaction roles |
| **Logging** | Message, member, moderation and server event logs, per-event channels, webhook logs, moderator activity |
| **Invites & Activity** | Invite tracking, rewards, inviter leaderboards, fake-invite detection, message tracking, live leaderboards |
| **AI** | Chat, ask, explain, summarize, analyse images, generate code, facts, mood analysis, personalities, channel chatbot |
| **Utility** | Help menu, user/server/role/channel info, AFK, avatars/banners, embeds, containers, tags, timers, reminders, todo, calculator, emoji steal |
| **Fun & Social** | Roleplay GIF actions, anime images, Last.fm now-playing, polls, and more |

> **Prefixes:** `&` is the default. `Z` and `z` also work everywhere, and each server can set its own prefix with `&setprefix`. Mentioning the bot shows the current prefix.

---

## Quick start

### 1. Clone the repository

```bash
git clone https://github.com/Bliss-sys-dev/Zorwyn.git
cd Zorwyn
```

### 2. Create a virtual environment

```bash
python -m venv .venv
```

Activate it:

```bash
# Windows
.venv\Scripts\activate

# Linux / macOS
source .venv/bin/activate
```

### 3. Install dependencies

```bash
pip install -r requirements.txt
```

### 4. Configure the bot

```bash
# Windows
copy .env.example .env

# Linux / macOS
cp .env.example .env
```

Open `.env` and fill in at least `DISCORD_TOKEN`, `CLIENT_ID`, and `DEVELOPER_ID`. Music and AI features need their own keys (see [Configuration](#configuration)).

In the [Discord Developer Portal](https://discord.com/developers/applications), enable:

- **Presence Intent**
- **Server Members Intent**
- **Message Content Intent**

### 5. Start the bot

```bash
python main.py
```

Zorwyn starts the Discord bot and the small web status server together.

- Status page: `http://localhost:PORT/`
- JSON status: `http://localhost:PORT/api/status`
- Health check: `http://localhost:PORT/health`
- Music Activity page: `http://localhost:PORT/music`

---

## Configuration

All settings live in `.env` (see [`.env.example`](.env.example)).

| Variable | Required | Description |
| --- | --- | --- |
| `DISCORD_TOKEN` | **Yes** | Bot token from the Discord Developer Portal |
| `CLIENT_ID` | **Yes** | Discord application ID |
| `CLIENT_SECRET` | Music Activity | OAuth2 client secret (`DISCORD_CLIENT_SECRET` also works) |
| `DEVELOPER_ID` | **Yes** | Primary owner/developer Discord user ID |
| `TEAM_IDS` | No | Comma-separated team member IDs shown in stats |
| `BOT_NAME` | No | Display name, defaults to `Zorwyn` |
| `BOT_PREFIX` | No | Default prefix, defaults to `&` |
| `BOT_STATUS_TYPE` | No | `streaming` or `listening` |
| `STREAM_URL` | Streaming status | Twitch/YouTube URL used for the streaming status |
| `SUPPORT_SERVER` | No | Support server invite used in help and join messages |
| `INVITE_URL` | No | Override the bot invite link (defaults to the official link) |
| `LAVALINK_URI` | Music | Full Lavalink node URI, e.g. `http://127.0.0.1:2333` |
| `LAVALINK_HOST` | Music | Lavalink hostname (overrides `LAVALINK_URI`) |
| `LAVALINK_PORT` | Music | Lavalink port |
| `LAVALINK_PASSWORD` | Music | Lavalink password |
| `LAVALINK_SECURE` | Music | `true` when the node uses HTTPS |
| `LAVALINK_NODES` | Music | Multiple nodes: `uri\|password,uri\|password` |
| `MUSIC_DEFAULT_SOURCE` | No | Default search source, e.g. `ytsearch` |
| `MUSIC_DEFAULT_VOLUME` | No | Default volume, `0`–`100` |
| `MUSIC_MAX_PLAYLIST` | No | Maximum playlist size |
| `LYRICS_SOURCE` | No | `auto`, `lavalink`, or `lrclib` |
| `GROQ_API_KEY` | AI | Groq API key (free and fast) |
| `GOOGLE_API_KEY` / `GEMINI_API_KEY` | AI | Google Gemini API key, also used for image analysis |
| `GROQ_MODEL` / `GEMINI_MODEL` | No | Override the default AI models |
| `PEXELS_API_KEY` | Image commands | Photos for `boy` / `couple`; anime images are used without it |
| `PUBLIC_URL` | No | Public dashboard/website URL |
| `PORT` | No | Web server port; Render sets this automatically |
| `ACTIVITY_PORT` | No | Fallback web server port when `PORT` is not set |
| `WEBSITE` | No | Website shown in bot info |
| `STATUS_PAGE` | No | Status page URL |
| `HOME_GUILD_ID` | No | Server whose partners are shown on `stats > Partners` |
| `LOG_LEVEL` | No | `INFO` by default; `DEBUG` shows extra diagnostics |
| `WEBHOOK_GUILD_JOIN` | No | Webhook URL for guild-join alerts |
| `WEBHOOK_GUILD_LEAVE` | No | Webhook URL for guild-leave alerts |
| `WEBHOOK_ERRORS` | No | Webhook URL for error reports |
| `WEBHOOK_READY` | No | Webhook URL for ready/restart alerts |

> Storage uses local SQLite (`db/`) and JSON (`data/`). `emojis.uploaded.json` is a runtime cache and is not committed.

---

## Command reference

Zorwyn uses message commands with a prefix and also registers hybrid/slash commands where supported.

- Default prefix: `&`
- Global aliases: `Z` and `z` (for example `Zhelp`, `zplay`)
- Per-server prefix: `&setprefix <new>` and `&resetprefix`
- Mention the bot to see the current prefix
- Slash commands: open Discord's `/` menu (for example `/poll`)

Command arguments use spaces, e.g. `&automod whitelist channel #general`.

The tables below list **all 664 commands and subcommands**, grouped by feature. Aliases are shown without a prefix; for a subcommand, append the alias to its parent command.

### 🛠️ Core, Info & Settings

> Prefix management, help, bot/server stats, user and channel info, bot settings, global owner controls and the status panel.

<details><summary><b>67 commands</b></summary>

| Command | Aliases | Description |
| --- | --- | --- |
| `&afk` | `away` | Set yourself as away (global or server) or clear AFK. |
| `&avatar` | `av`, `pfp` | Show a user's avatar. |
| `&banner` | `userbanner`, `ub` | Show a user's banner. |
| `&boostcount` | `boosts`, `bc` | Show the server boost count. |
| `&botnick` | `setnick`, `botnickname` | Change the bot's nickname. Usage: botnick &lt;name&gt; \| reset |
| `&botreset` | `resetbot`, `resetserversettings` | Reset ALL server settings for this server to their defaults. |
| `&botupdate` | `bupdate` | Post bot update announcements. |
| `&botupdate channel` | `setchannel` | Set the update announcement channel. |
| `&botupdate post` | — | Post an update announcement now. |
| `&channelinfo` | `ci`, `cinfo`, `chinfo` | Show information about a channel. |
| `&commands` | `cmd` | Enable or disable commands server-wide. |
| `&commands disable` | — | Disable a command or category in this server. |
| `&commands enable` | — | Re-enable a previously disabled command or category. |
| `&embedcolor` | `accentcolor`, `setcolor`, `setembedcolor` | Set the accent color for bot containers. Usage: embedcolor #FF5733 \| reset |
| `&globalcontrol` | `gc`, `globalcmd` | Owner-only global bot controls. |
| `&globalcontrol disable` | — | Globally disable a command or module. |
| `&globalcontrol disabled` | — | List globally disabled commands and modules. |
| `&globalcontrol emergency` | — | Toggle global emergency mode. |
| `&globalcontrol enable` | — | Globally enable a command or module. |
| `&globalcontrol features` | — | List and toggle global feature switches. |
| `&globalcontrol history` | — | Show recent global control changes. |
| `&globalcontrol modules` | — | List loaded modules and their status. |
| `&globalcontrol restoreall` | — | Restore all globally disabled commands and modules. |
| `&globalcontrol status` | — | Show global control status. |
| `&help` | `h`, `menu` | Shows the help menu. |
| `&ignore` | — | Ignore bot commands in a channel. |
| `&ignorelist` | `ignoredchannels`, `ignlist` | List channels where commands are ignored. |
| `&invite` | `inv`, `botinvite` | Get the bot invite link. |
| `&joinedat` | `joined`, `joindate` | Show when a member joined the server. |
| `&language` | `setlang`, `setlanguage` | Set the bot language for this server (en / hi). |
| `&membercount` | `mc`, `members` | Show the server member count. |
| `&modlogs` | `setmodlogs`, `modlog` | View or set the default log channel (same as the logging cog's `log setup`). |
| `&partner` | — | Manage partner servers shown on the stats page. |
| `&partner remove` | `rm`, `delete` | Remove a partner server. |
| `&partner setinvite` | `invite` | Set a partner server's invite. |
| `&partner setname` | `name` | Set a partner server's display name. |
| `&partnerbot` | `pbot`, `partnerbots` | Manage partner bots shown on the stats page. |
| `&partnerbot remove` | `rm`, `delete` | Remove a partner bot. |
| `&partnerbot setinvite` | `invite` | Set a partner bot's invite. |
| `&partnerbot setname` | `name` | Set a partner bot's display name. |
| `&ping` | `latency`, `ms` | Check bot's latency. |
| `&pong` | — | Pong! |
| `&prefix` | — | Show the current server prefix. |
| `&resetprefix` | — | Reset the server prefix to the default. |
| `&roleinfo` | `ri`, `rinfo` | Show detailed information about a role. |
| `&serverbanner` | `sbanner`, `guildbanner` | Show the server banner. |
| `&servericon` | `sicon`, `icon`, `guildicon` | Show the server icon. |
| `&serverinfo` | `si`, `guildinfo`, `server` | Show detailed information about the server. |
| `&setprefix` | — | Change the server prefix (maximum 5 characters). |
| `&settings` | `botsettings`, `serversettings` | Show all current server settings in one panel. |
| `&setup` | `autosetup`, `quicksetup` | Create all log channels and turn on Antinuke + AutoMod in one go. |
| `&stats` | `botstats`, `botinfo`, `bi` | View comprehensive bot statistics. |
| `&statspanel` | — | Manage the live server stats panel. |
| `&statspanel banner` | `image` | Set the stats panel banner image. |
| `&statspanel refresh` | `update` | Refresh the stats panel now. |
| `&statspanel remove` | `delete`, `reset` | Remove the stats panel. |
| `&statspanel setup` | — | Set up the stats panel. |
| `&system` | `sys` | View system resource usage. |
| `&team` | — | Manage the team list shown on the stats page. |
| `&team developer` | `dev` | Add or remove a developer on the team list. |
| `&team owner` | — | Add or remove an owner on the team list. |
| `&team remove` | `rm`, `delete` | Remove a team member. |
| `&team staff` | — | Add or remove a staff member on the team list. |
| `&unignore` | — | Stop ignoring commands in a channel. |
| `&uptime` | `up` | Check how long bot has been running. |
| `&userinfo` | `ui`, `whois`, `who` | Show detailed information about a user. |
| `&users` | `totalusers`, `botusers` | Show the total user count across servers. |

</details>

### 🛡️ Moderation & Purge

> Ban, softban, kick, timeout, nickname, channel lock/hide/slowmode, nuke, snipe, warnings, bans and filtered purges.

<details><summary><b>75 commands</b></summary>

| Command | Aliases | Description |
| --- | --- | --- |
| `&ban` | `banmember` | Ban a member from the server. |
| `&banlog` | — | Show or configure the ban log. |
| `&banlog channel` | — | Set the ban log channel. |
| `&channel` | `ch` | Channel management: create, clone, rename, transfer and delete. |
| `&channel clone` | — | Clone a channel. |
| `&channel create` | — | Create a new text channel. |
| `&channel delete` | — | Delete a channel. |
| `&channel rename` | — | Rename current channel. |
| `&channel transfer` | — | Move channel to a category. |
| `&chatban` | — | Ban a member from text channels. |
| `&chatunban` | — | Remove a text channel ban. |
| `&clear` | `purge`, `clean` | Clear a number of messages. |
| `&clearall` | `purgeall` | Clear all messages (up to 1000). |
| `&clearbots` | `purgebots` | Clear bot messages. |
| `&clearcontain` | — | Clear messages containing specific text. |
| `&clearembed` | `clearembeds` | Clear messages with embeds. |
| `&clearemoji` | — | Clear messages with custom emojis. |
| `&clearfiles` | — | Clear messages with file attachments. |
| `&clearimages` | — | Clear messages with images. |
| `&clearmentions` | — | Clear messages with mentions. |
| `&clearreactions` | — | Remove all reactions from messages. |
| `&clearuser` | `purgeuser` | Clear messages from a specific user. |
| `&clearwarns` | — | Clear all warnings for a member. |
| `&delwarn` | — | Delete one warning by its ID. |
| `&fakeban` | — | Fake ban a member. |
| `&hide` | — | Hide a channel from members. |
| `&hideall` | — | Hide all text channels. |
| `&kick` | `kickmember` | Kick a member from the server. |
| `&list` | `ls` | List members, roles, channels and other server data. |
| `&list activedeveloper` | `activedev`, `adev` | Lists members with Active Developer badge. |
| `&list admins` | `admin` | Lists all admins. |
| `&list bans` | — | Lists all banned users. |
| `&list boosters` | — | Lists all server boosters. |
| `&list bots` | — | Lists all bots. |
| `&list bughunters` | `bughunter` | Lists members with Bug Hunter badge. |
| `&list channels` | — | Lists all text channels. |
| `&list createdat` | `accountage` | Lists members by their account creation date. |
| `&list early` | `earlysupporter` | Lists members with the early supporter badge. |
| `&list emojis` | — | Lists server emojis. |
| `&list hasperms` | `hasperm` | Lists members with a specific permission. |
| `&list hypesquad` | — | Lists members in hypesquad houses. |
| `&list inrole` | — | Lists members with a specific role. |
| `&list invoice` | `invc`, `invchannel` | Lists members in a voice channel. |
| `&list joinedat` | `joindate` | Lists members by their join date. |
| `&list mods` | `mod` | Lists all moderators. |
| `&list pending` | — | Lists members pending membership screening. |
| `&list roles` | — | Lists all roles with ID and member count. |
| `&list timeouts` | — | Lists all timed out members. |
| `&list users` | — | Lists all human members. |
| `&lock` | — | Lock a channel. |
| `&lockall` | — | Lock all text channels. |
| `&mute` | `timeout` | Timeout/mute a member. |
| `&nick` | `setnickname` | Change a member's nickname. |
| `&nuke` | — | Clone and delete a channel. |
| `&reactban` | — | Ban a member from adding reactions. |
| `&reactunban` | — | Remove a reaction ban. |
| `&slowmode` | `slow` | Set slowmode for a channel. |
| `&snipe` | — | Snipe the last deleted message. |
| `&softban` | — | Ban and unban to delete messages. |
| `&unban` | — | Unban a user by their ID. |
| `&unbanall` | — | Unban all banned users. |
| `&unhide` | — | Unhide a channel. |
| `&unhideall` | — | Unhide all text channels. |
| `&unlock` | — | Unlock a channel. |
| `&unlockall` | — | Unlock all text channels. |
| `&unmute` | `untimeout` | Remove timeout from a member. |
| `&unslowmode` | `unslow` | Remove slowmode from a channel. |
| `&vcban` | — | Ban a member from voice channels. |
| `&vcunban` | — | Remove a voice channel ban. |
| `&warn` | — | Warn a member. |
| `&warnings` | `warns` | Show a member's warnings. |
| `&warnpunish` | — | Configure automatic punishments for warning counts. |
| `&warnpunish list` | — | List warning punishments. |
| `&warnpunish remove` | — | Remove a warning punishment. |
| `&warnpunish set` | — | Set a punishment for a warning threshold. |

</details>

### 🎭 Roles & Self-Roles

> Create, edit and mass-assign roles, temporary roles, role limits, autoroles, reaction roles and bulk role changes.

<details><summary><b>55 commands</b></summary>

| Command | Aliases | Description |
| --- | --- | --- |
| `&autorole` | `autoroles` | Manage roles given to new members. |
| `&autorole bots` | — | Configure autoroles for bots. |
| `&autorole bots add` | — | Add bot autorole. |
| `&autorole bots list` | `show` | List bot autoroles. |
| `&autorole bots remove` | — | Remove bot autorole. |
| `&autorole humans` | — | Configure autoroles for humans. |
| `&autorole humans add` | — | Add human autorole. |
| `&autorole humans list` | `show` | List human autoroles. |
| `&autorole humans remove` | — | Remove human autorole. |
| `&bulkrole` | `bulkroles`, `broles`, `roleall` | Add or remove a role for many members at once. |
| `&bulkrole add` | `give`, `assign` | Give up to 5 roles to humans, bots, everyone or selected members. |
| `&bulkrole cancel` | `stop` | Stop the running bulk operation. |
| `&bulkrole log` | `detail` | Full details of one bulk operation. |
| `&bulkrole logchannel` | `logs-channel` | Set the channel where bulk operations are logged. |
| `&bulkrole logs` | `history` | Recent bulk role operations. |
| `&bulkrole remove` | `rm`, `take` | Take up to 5 roles from humans, bots, everyone or selected members. |
| `&bulkrole status` | `progress` | Progress of the running bulk operation. |
| `&reactionrole` | `rr` | Manage reaction roles. |
| `&reactionrole add` | — | Bind emoji to role on a message. |
| `&reactionrole clear` | — | Clear all reaction roles on a message. |
| `&reactionrole list` | `show` | List all reaction roles. |
| `&reactionrole remove` | `rm` | Remove a reaction role binding. |
| `&role` | `r` | Role management overview. |
| `&role add` | — | Add roles (alias of assign). |
| `&role all` | — | Give the role to all members. |
| `&role assign` | `give` | Add one or more roles to a member. |
| `&role autorole` | `autoroles` | Autorole management. |
| `&role autorole add` | — | Add an autorole rule. |
| `&role autorole list` | `show` | List autorole rules. |
| `&role autorole remove` | `delete`, `rm` | Remove an autorole rule. |
| `&role autorole reset` | — | Clear every autorole rule. |
| `&role bots` | — | Give the role to all bot members. |
| `&role colour` | `color` | Changes the color of a role. |
| `&role create` | — | Create one or more comma-separated roles. |
| `&role delete` | — | Delete comma-separated roles, or `all` manageable roles. |
| `&role edit` | — | Open an interactive editor for name, colour, hoist, mentionable and delete. |
| `&role history` | — | Show recent role changes for a member. |
| `&role humans` | — | Give the role to all human members. |
| `&role icon` | — | Show a role icon, or set one from an emoji/URL (`remove` to clear). |
| `&role info` | — | Show detailed information about a role. |
| `&role limit` | — | Set (or view) the maximum number of members a role may have. 0 clears. |
| `&role lock` | — | Lock or unlock a role so this bot won't assign/remove it. |
| `&role mass` | — | Add/remove one role for all, humans or bots. |
| `&role mass cancel` | `stop` | Stop the running mass operation. |
| `&role remove` | `rm` | Remove one or more roles from a member. |
| `&role rename` | — | Renames a role. |
| `&role temp` | `temporary` | Temporary role management. |
| `&role temp assign` | `add` | Give a role for a limited time. |
| `&role temp extend` | — | Extend a temporary role. |
| `&role temp list` | `show` | List active temporary roles. |
| `&role temp remove` | `rm`, `delete` | Remove a temporary role early. |
| `&rrole` | — | Remove role from all members. |
| `&rroleall` | — | Remove role from absolutely everyone. |
| `&rrolebots` | `rrolebot` | Remove role from all bots. |
| `&rrolehumans` | `rrolehuman` | Remove role from all humans. |

</details>

### 🔐 Security & Anti-Nuke

> Anti-nuke filters, thresholds, punishments, whitelists, panic mode, raid shield, auto-restore, permission audits, honeypot channels and backups.

<details><summary><b>37 commands</b></summary>

| Command | Aliases | Description |
| --- | --- | --- |
| `&antinuke` | `security`, `anti`, `an`, `sec` | Show the main antinuke panel. |
| `&antinuke autopanic` | — | Auto-lock the server when several incidents hit within a minute. |
| `&antinuke config` | `settings`, `customize`, `control`, `cc` | Open the Control Center (optionally jump to one filter). |
| `&antinuke disable` | — | Disable antinuke on the server. |
| `&antinuke enable` | — | Enable antinuke protection on the server. |
| `&antinuke filters` | `filter` | Open the filter toggle panel. |
| `&antinuke help` | `commands`, `cmds` | Show this help panel. |
| `&antinuke incidents` | `history`, `recent`, `incident` | Show the 10 most recent antinuke incidents. |
| `&antinuke limit` | `threshold` | Set how many actions are allowed inside a time window. |
| `&antinuke logs` | `log` | Set the antinuke logs channel. |
| `&antinuke panic` | `lockdown`, `lock` | Lock every channel for @everyone (`on`), or lift it (`off`). |
| `&antinuke preset` | `profile`, `mode` | Apply a ready-made protection profile: strict, balanced or chill. |
| `&antinuke punish` | `punishment`, `action` | Set the punishment for one filter, or `all` of them. |
| `&antinuke raid` | `raidshield`, `shield` | Raid shield: stop join floods and brand-new accounts. |
| `&antinuke restore` | `autorestore` | Toggle automatic rebuilding of channels/roles deleted by a flagged user. |
| `&antinuke scan` | `audit`, `check`, `health` | Read-only permission audit with fixes. |
| `&antinuke status` | `report`, `dashboard`, `overview`, `score` | Security score, active protections, recent incidents. |
| `&antinuke unwl` | `unwhitelist` | Remove a user from the whitelist. |
| `&antinuke wizard` | — | Auto-apply recommended antinuke settings. |
| `&antinuke wl` | `whitelist` | Open whitelist panel for a user. |
| `&antinuke wlist` | `whitelisted` | View all whitelisted users. |
| `&antinuke wlreset` | — | Clear the entire whitelist. |
| `&backup` | — | Back up every database right now. |
| `&extraowner` | `owner`, `eo` | Show extra owner help menu. |
| `&health` | `botstatus` | Bot health: latency, memory, failed cogs, database sizes. |
| `&honeypot` | — | Show honeypot protection status. |
| `&honeypot action` | — | Choose kick or ban for detected users. |
| `&honeypot addchannel` | — | Add another decoy channel. |
| `&honeypot config` | — | View honeypot settings. |
| `&honeypot disable` | — | Disable honeypot monitoring. |
| `&honeypot experiments` | — | Toggle experimental honeypot features. |
| `&honeypot removechannel` | — | Remove a decoy channel. |
| `&honeypot resetstats` | — | Reset honeypot statistics. |
| `&honeypot setlog` | — | Set the moderation log channel. |
| `&honeypot setup` | — | Create and enable the decoy channel; kick is the default action. |
| `&honeypot stats` | — | Show honeypot detection statistics. |
| `&honeypot whitelist` | — | Toggle a member or role on the whitelist. |

</details>

### 🤖 AutoMod

> Ten native Discord AutoMod rules covering blocked words, invites, scams, NSFW links, Zalgo, emoji floods, spam, profanity, mass mentions and profiles.

<details><summary><b>19 commands</b></summary>

| Command | Aliases | Description |
| --- | --- | --- |
| `&automod` | `am`, `amod` | Show the AutoMod main panel. |
| `&automod blacklist` | `bl`, `words` | Manage the blocked-word list. |
| `&automod blacklist add` | — | Add a blocked word. |
| `&automod blacklist list` | `show`, `view` | View blocked words. |
| `&automod blacklist remove` | `del`, `rm` | Remove a blocked word. |
| `&automod disable` | — | Turn all AutoMod rules off (keeps config). |
| `&automod enable` | — | Create &amp; enable all 10 native AutoMod rules. |
| `&automod help` | `commands`, `cmds` | Show this help panel. |
| `&automod logging` | `log`, `logs` | Set or reset the AutoMod log channel. |
| `&automod manage` | `filters`, `toggle` | Toggle individual rules on/off. |
| `&automod reset` | — | Delete all rules and reset configuration. |
| `&automod rules` | — | Show what each of the 10 rules does. |
| `&automod settings` | `config`, `panel` | View/edit punishment &amp; mute time per rule. |
| `&automod sync` | `repair`, `fix` | Repair, re-create and re-sync the 10 rules. |
| `&automod whitelist` | `wl`, `ignore` | Whitelist channels and roles from AutoMod. |
| `&automod whitelist channel` | — | Whitelist a channel. |
| `&automod whitelist reset` | `clear` | Clear the whitelist. |
| `&automod whitelist role` | — | Whitelist a role. |
| `&automod whitelist show` | `list`, `view` | View whitelisted channels &amp; roles. |

</details>

### 👋 Welcome, Goodbye & Invites

> Welcome cards, farewells, rejoin messages, join DMs, invite tracking, invite rewards, message activity and live leaderboards.

<details><summary><b>105 commands</b></summary>

| Command | Aliases | Description |
| --- | --- | --- |
| `&addinvites` | `addinv`, `giveinvites` | Give bonus invites to a user. |
| `&addmessages` | `addmsg` | Add messages to a user's count. |
| `&blacklistchannel` | `blch` | Blacklist channel from tracking. |
| `&blacklistedchannels` | `blch_list` | List blacklisted channels. |
| `&goodbye` | `bye` | Goodbye message system overview. |
| `&goodbye button` | `buttons`, `btn` | Add or remove link buttons under the message. |
| `&goodbye button add` | — | Add a link button to the goodbye message. |
| `&goodbye button clear` | — | Remove all goodbye buttons. |
| `&goodbye button list` | — | List goodbye buttons. |
| `&goodbye button remove` | `delete` | Remove a goodbye button. |
| `&goodbye channel` | — | Set goodbye channel. |
| `&goodbye color` | `colour` | Container accent color (hex). |
| `&goodbye config` | `settings`, `show` | Show current configuration. |
| `&goodbye content` | — | Plain text shown above the container. |
| `&goodbye deleteafter` | `da` | Auto-delete goodbye after N seconds. |
| `&goodbye description` | `desc` | Container description body. |
| `&goodbye disable` | `off` | Disable goodbye messages. |
| `&goodbye enable` | `on` | Enable goodbye messages. |
| `&goodbye image` | `img` | Container main image URL. |
| `&goodbye message` | `msg` | Simple-mode message text. |
| `&goodbye preset` | — | Apply a ready-made look. Shows an Undo button afterwards. |
| `&goodbye presets` | — | List ready-made goodbye looks. |
| `&goodbye preview` | — | See the goodbye yourself, nothing is posted. |
| `&goodbye reset` | — | Reset goodbye settings. |
| `&goodbye setup` | `panel` | Interactive goodbye panel: presets with undo, editors, preview, test. |
| `&goodbye test` | — | Send a test goodbye message. |
| `&goodbye thumbnail` | `thumb` | Container thumbnail image URL. |
| `&goodbye title` | — | Container title. |
| `&goodbye type` | — | Set type: simple or container. |
| `&goodbye variables` | `vars` | List supported template variables. |
| `&greet` | `welcome` | Welcome message system overview. |
| `&greet button` | `buttons`, `btn` | Manage link buttons on the welcome message. |
| `&greet button add` | — | Example: greet button add #rules Read the rules |
| `&greet button clear` | — | Remove all welcome buttons. |
| `&greet button list` | — | List welcome buttons. |
| `&greet button remove` | `delete` | Remove a welcome button. |
| `&greet card` | — | Turn the generated "you're the 193rd member" banner on or off. |
| `&greet cardbg` | `cardbackground` | Use your own image as the welcome card background. Attach an image to the command. |
| `&greet channel` | — | Set welcome channel. |
| `&greet color` | `colour` | Container accent color (hex). |
| `&greet config` | `settings`, `show` | Show current configuration. |
| `&greet content` | — | Plain text shown above the container. |
| `&greet deleteafter` | `da` | Auto-delete welcome after N seconds. |
| `&greet description` | `desc` | Container description body. |
| `&greet disable` | `off` | Disable welcome messages. |
| `&greet enable` | `on` | Enable welcome messages. |
| `&greet image` | `img` | Container main image URL. |
| `&greet message` | `msg` | Simple-mode message text. |
| `&greet preset` | — | Apply a ready-made look. Overwrites title, description, color and card. |
| `&greet presets` | — | List the ready-made looks. |
| `&greet preview` | — | Show the welcome to you only, nothing is posted in the welcome channel. |
| `&greet rejoin` | — | Send a "welcome back" message when a member who left joins again. |
| `&greet rejoinmsg` | `rejoinmessage` | Text for returning members. `none` restores the default. |
| `&greet reset` | — | Reset welcome settings. |
| `&greet setup` | `panel` | Interactive welcome panel: presets, editors, preview. |
| `&greet test` | — | Send a test welcome message. |
| `&greet testback` | — | Preview the welcome back message. |
| `&greet thumbnail` | `thumb` | Container thumbnail image URL. |
| `&greet title` | — | Container title. |
| `&greet type` | — | Set greet type: simple or container. |
| `&greet variables` | `vars` | List supported template variables. |
| `&invitecodes` | `invitelinks`, `mycodes` | Active invite links of a user and how often each was used. |
| `&invited` | `invitedlist`, `myinvited` | List of the people a user invited. |
| `&inviteleaderboard` | `invitetop`, `invlb`, `topinviters`, `ilb` | Top inviters of this server. |
| `&invitelogs` | `invlogs`, `invitehistory` | Recent join/leave history (whole server, or one user). |
| `&inviter` | `whoinvited`, `invitedby` | Who invited a user. |
| `&inviterewards` | `invitereward`, `invreward`, `invrewards`, `invrw` | Give a role automatically when someone reaches N invites. |
| `&inviterewards add` | `set` | Give a role at N invites. |
| `&inviterewards list` | — | List invite rewards. |
| `&inviterewards remove` | `delete` | Remove an invite reward. |
| `&invites` | `in`, `invs`, `invitecount` | Invite stats of a user: total, joins, left, fake, bonus. |
| `&invitestats` | `invstats`, `invitesinfo` | Server-wide invite numbers. |
| `&invitetracker` | `invtracker`, `invitetrack`, `invsetup` | Open the Invite Tracker setup panel. |
| `&invitetracker config` | `settings`, `status` | Show current settings. |
| `&invitetracker disable` | `off` | Turn invite tracking off. |
| `&invitetracker enable` | `on` | Turn invite tracking on. |
| `&invitetracker help` | `commands` | Show invite tracker help. |
| `&invitetracker logchannel` | `channel`, `log` | Set the invite log channel. |
| `&invitetracker minage` | `fakeage` | Account age (days) below which joins count as fake. |
| `&invitetracker reset` | — | Reset invite tracker settings. |
| `&invitetracker setup` | — | Quick setup: enable and pick a log channel. |
| `&invitetracker variables` | `vars`, `variable` | List invite message variables. |
| `&invitetracker welcomemsg` | `welcome`, `joinmsg` | Set the join message shown with inviter. |
| `&joindm` | `jdm`, `welcomedm` | Show the join DM help. |
| `&joindm message` | `msg`, `text` | Set the text of the join DM. |
| `&joindm off` | `disable` | Turn the join DM off. |
| `&joindm on` | `enable` | Send a private welcome DM to every new member. |
| `&joindm reset` | — | Reset the join DM to defaults. |
| `&joindm test` | `preview` | Send the join DM to yourself. |
| `&joindm title` | `heading` | Set the heading of the join DM. |
| `&joindm view` | `status`, `config` | Show the join DM settings. |
| `&liveleaderboard` | `llb` | Manage live leaderboards. |
| `&liveleaderboard list` | — | List live leaderboards. |
| `&liveleaderboard refresh` | — | Refresh a live leaderboard. |
| `&liveleaderboard remove` | — | Remove a live leaderboard. |
| `&liveleaderboard setup` | — | Set up a live leaderboard. |
| `&liveleaderboard type` | — | Choose the live leaderboard type. |
| `&messages` | `msg`, `msgs`, `m` | Show message count for a user. |
| `&removeinvites` | `removeinv`, `takeinvites` | Remove bonus invites from a user. |
| `&removemessages` | `rmmsg` | Remove messages from a user's count. |
| `&resetallinvites` | `resetallinv`, `clearallinvites` | Reset invite data of everyone in this server. |
| `&resetinvites` | `resetinv`, `clearinvites` | Reset the invite data of one user. |
| `&resetmessages` | `clearmsg` | Reset messages for user or all. |
| `&tracker` | — | Show server tracking overview. |
| `&unblacklistchannel` | `ublch` | Remove channel from blacklist. |

</details>

### 📈 Leveling & Activity

> Text and voice XP, rank cards, level rewards, prestige, seasons, streaks, XP events, multipliers, blacklists and activity stats.

<details><summary><b>53 commands</b></summary>

| Command | Aliases | Description |
| --- | --- | --- |
| `&leaderboard` | `lb`, `top` | Top members: all-time (default), weekly, monthly, season, voice, messages, plus a page number. |
| `&leveling` | `levels`, `xpset` | Leveling settings overview. |
| `&leveling announce` | — | Choose where level-ups are announced. |
| `&leveling blacklist` | `ignore` | Manage XP-blacklisted channels and roles. |
| `&leveling blacklist add` | — | Stop a member, role or channel earning XP. |
| `&leveling blacklist list` | — | List XP-blacklisted channels and roles. |
| `&leveling blacklist remove` | — | Remove a channel or role from the XP blacklist. |
| `&leveling cooldown` | — | Set the message XP cooldown. |
| `&leveling disable` | `off` | Turn leveling off. XP is paused; existing levels are kept. |
| `&leveling enable` | `on` | Turn leveling on (message and voice XP). |
| `&leveling event` | `events` | Manage XP events. |
| `&leveling event list` | — | List XP events. |
| `&leveling event start` | — | Start a timed XP boost, e.g. 2 2h Weekend. |
| `&leveling event stop` | `end` | Stop a running XP event. |
| `&leveling give` | `addxp` | Give XP to a member. |
| `&leveling message` | — | Set the level-up message. |
| `&leveling multiplier` | `multi` | Manage XP multipliers. |
| `&leveling multiplier list` | — | List XP multipliers. |
| `&leveling multiplier remove` | — | Remove an XP multiplier. |
| `&leveling multiplier server` | — | Set a server-wide XP multiplier. |
| `&leveling multiplier set` | — | Set an XP multiplier for a role or channel. |
| `&leveling prestige` | — | Configure prestige: max, level, bonus, roles. |
| `&leveling prestige bonus` | — | Set the XP bonus per prestige. |
| `&leveling prestige level` | — | Configure prestige level requirements. |
| `&leveling prestige max` | — | Set the maximum prestige level. |
| `&leveling prestige role` | — | Set the role granted at a prestige level. |
| `&leveling prestige unrole` | — | Remove a prestige role reward. |
| `&leveling range` | — | Set the XP range per message. |
| `&leveling reset` | — | Reset a member's XP. |
| `&leveling resetall` | — | Reset everyone's XP. |
| `&leveling reward` | `rewards` | Manage level role rewards. |
| `&leveling reward add` | — | Give a role at a level. |
| `&leveling reward list` | — | List level role rewards. |
| `&leveling reward remove` | — | Remove a level reward. |
| `&leveling season` | — | Configure leveling seasons. |
| `&leveling season end` | `stop` | End the season and announce the winners. |
| `&leveling season start` | — | Start a season (optional length and name). |
| `&leveling setlevel` | — | Set a member's level. |
| `&leveling stack` | — | Keep earlier reward roles or only the highest. |
| `&leveling take` | `removexp` | Take XP from a member. |
| `&leveling testcard` | `testlevelup` | Sends the level-up card for a member (default: you) so you can check banner/decoration. |
| `&leveling toggle` | — | Turn leveling on or off. |
| `&leveling voice` | — | Turn voice XP on or off. |
| `&leveling voicerate` | — | Set voice XP per minute. |
| `&prestige` | — | Reset to level 0 for a permanent XP bonus and a prestige badge. |
| `&rank` | `level`, `lvl`, `xp` | Show your rank card. |
| `&rewards` | `levelrewards` | List the level role rewards. |
| `&season` | — | The current season and its top members. |
| `&season history` | — | Show past leveling season results. |
| `&serverstats` | `sstats`, `guildstats` | Show server activity statistics. |
| `&streak` | `dailyxp` | Claim your daily streak bonus. |
| `&userstats` | `ustats`, `memberstats` | Show a member's activity statistics. |
| `&xpevent` | `xpevents`, `boost` | Show running XP events. |

</details>

### 🎵 Music

> Lavalink v4 playback, queue management, loop/shuffle/seek, volume, 24/7 mode, filters, synced lyrics, the music panel and Discord Activity remote.

<details><summary><b>34 commands</b></summary>

| Command | Aliases | Description |
| --- | --- | --- |
| `&247` | `24/7`, `stay` | Stay in your voice channel 24/7 (toggle). Needs Manage Server. |
| `&8d` | — | Apply the 8D audio filter. |
| `&autoplay` | `ap` | autoplay [on\|off] - keep playing recommended songs when the queue ends. |
| `&bassboost` | `bass` | Apply the bass boost filter. |
| `&clearqueue` | `qclear`, `cq` | Clear the queue (keeps the current song). |
| `&distortion` | — | Apply the distortion filter. |
| `&filter` | `fx` | Apply an audio filter. |
| `&filter reset` | `off`, `clear` | Clear all audio filters. |
| `&filters` | — | List available audio filters. |
| `&join` | `connect`, `summon` | Make the bot join your voice channel. |
| `&leave` | `disconnect`, `dc` | Leave the voice channel and clear the queue. |
| `&livelyrics` | `ll`, `synclyrics`, `karaoke` | Synced lyrics that follow the song. Run again to turn off. |
| `&loop` | `repeat` | Loop: off, track or queue (no argument cycles). |
| `&lyrics` | `ly` | Show the lyrics of the current song, or search by name. |
| `&music` | `mp`, `studio` | Open the music panel: search songs and control playback with buttons. |
| `&musicactivity` | — | How to open the music Activity. |
| `&musicstats` | `mstats`, `mstat` | Music stats for this server plus the Lavalink node. |
| `&nightcore` | — | Apply the nightcore filter. |
| `&nowplaying` | `now`, `playing`, `current` | Show the current song. |
| `&pause` | — | Pause playback. |
| `&play` | `p` | Play a song (name or link) or add it to the queue. |
| `&queue` | `q` | Show the queue. |
| `&removesong` | `rmsong`, `qremove` | Remove a song from the queue by position. |
| `&resume` | `unpause` | Resume playback. |
| `&seek` | — | Jump to a time in the current song, e.g. 90 or 1:30. |
| `&shuffle` | `mix` | Shuffle the queue. |
| `&skip` | `s`, `next` | Skip the current song. |
| `&skipto` | `jump` | Skip to a position in the queue. |
| `&slowed` | — | Apply the slowed filter. |
| `&stop` | — | Stop playback and clear the queue. |
| `&tremolo` | — | Apply the tremolo filter. |
| `&vaporwave` | — | Apply the vaporwave filter. |
| `&vibrato` | — | Apply the vibrato filter. |
| `&volume` | `vol` | Set the volume (0-100). |

</details>

### 🔊 Voice

> VoiceMaster-style temporary channels, join-to-create, channel ownership, limits, permits, transfers and voice moderation.

<details><summary><b>41 commands</b></summary>

| Command | Aliases | Description |
| --- | --- | --- |
| `&j2c` | `jointocreate` | Join-to-create voice channel settings. |
| `&j2c ban` | — | Ban a member from your temporary channel. |
| `&j2c buttons` | — | Toggle the temporary channel control buttons. |
| `&j2c claim` | — | Claim a channel whose owner left. |
| `&j2c config` | — | Show the join-to-create setup. |
| `&j2c deafen` | — | Deafen everyone in your temporary channel. |
| `&j2c hide` | — | Hide your temporary channel. |
| `&j2c kick` | — | Kick a member from your temporary channel. |
| `&j2c limit` | — | Set a user limit on your temporary channel. |
| `&j2c lock` | — | Lock your temporary channel. |
| `&j2c mute` | — | Mute everyone in your temporary channel. |
| `&j2c name` | `rename` | Rename your temporary channel. |
| `&j2c panel` | — | Post the button control panel. |
| `&j2c permit` | — | Allow a member to join your temporary channel. |
| `&j2c reset` | — | Turn join-to-create off. |
| `&j2c setup` | — | Create a join-to-create hub channel. |
| `&j2c template` | — | Set the name template, e.g. {user}'s VC. |
| `&j2c transfer` | — | Give your temporary channel to someone else. |
| `&j2c undeafen` | — | Undeafen everyone in your temporary channel. |
| `&j2c unhide` | — | Show your temporary channel again. |
| `&j2c unlock` | — | Unlock your temporary channel. |
| `&j2c unmute` | — | Unmute everyone in your temporary channel. |
| `&voice` | `vc` | Voice moderation: mute, deafen, move, kick, pull and lock. |
| `&voice deafen` | — | Server deafen a member. |
| `&voice deafenall` | — | Deafen everyone in your voice channel. |
| `&voice kick` | `disconnect` | Disconnect a member from voice. |
| `&voice kickall` | — | Disconnect everyone in your voice channel. |
| `&voice lock` | — | Stop new members joining your channel. |
| `&voice move` | — | Move a member to another voice channel. |
| `&voice moveall` | — | Move everyone in your channel elsewhere. |
| `&voice mute` | — | Server mute a member in voice. |
| `&voice muteall` | — | Mute everyone in your voice channel. |
| `&voice private` | — | Hide your voice channel. |
| `&voice pull` | — | Pull a member into your voice channel. |
| `&voice pullall` | — | Pull everyone from a channel into yours. |
| `&voice undeafen` | — | Remove a voice deafen. |
| `&voice undeafenall` | — | Undeafen everyone in your voice channel. |
| `&voice unlock` | — | Let members join your channel again. |
| `&voice unmute` | — | Remove a voice mute. |
| `&voice unmuteall` | — | Unmute everyone in your voice channel. |
| `&voice unprivate` | — | Show your voice channel again. |

</details>

### 🎫 Tickets

> Ticket panels, categories, claiming, escalation, transcripts, close/reopen/delete and staff-side ticket commands.

<details><summary><b>15 commands</b></summary>

| Command | Aliases | Description |
| --- | --- | --- |
| `&new` | — | Show how to open a ticket. |
| `&tadd` | `ticketadd` | Add a user to a ticket. |
| `&tclose` | `closeticket` | Close a ticket. |
| `&tdelete` | `deleteticket` | Delete a ticket channel. |
| `&ticket` | — | Post a ticket panel or open a ticket. |
| `&ticket claim` | — | Claim the current ticket. |
| `&ticket close` | — | Close the current ticket with confirmation. |
| `&ticket delete` | — | Delete the current ticket channel. |
| `&ticket escalate` | — | Escalate the ticket to a role or team. |
| `&ticket reopen` | — | Reopen a closed ticket. |
| `&ticket transcript` | — | Save a transcript of the current ticket. |
| `&ticket unclaim` | — | Release your claim on the current ticket. |
| `&ticket user` | — | Show or add a user to the current ticket. |
| `&ticketsync` | `tsync` | Sync ticket panel permissions and categories. |
| `&tremove` | `ticketremove` | Remove a user from a ticket. |

</details>

### ⚙️ Automation

> Auto-responders with exact/contains/starts-with triggers, auto-react triggers and channel auto-react.

<details><summary><b>14 commands</b></summary>

| Command | Aliases | Description |
| --- | --- | --- |
| `&autoreact` | `arc` | Manage auto-react triggers. |
| `&autoreact add` | — | Add trigger-based autoreact. |
| `&autoreact channel` | `ch` | Auto-react in entire channel. |
| `&autoreact clear` | — | Clear all autoreacts. |
| `&autoreact list` | `show` | List all autoreacts. |
| `&autoreact remove` | `rm` | Remove trigger autoreact. |
| `&autoreact removechannel` | `rmch` | Remove channel autoreact. |
| `&autoresponder` | `ar`, `autoresponse` | Manage auto-responders. |
| `&autoresponder add` | — | Add autoresponse (exact match). |
| `&autoresponder addcontains` | — | Trigger if message contains text. |
| `&autoresponder addstart` | — | Trigger if message starts with text. |
| `&autoresponder clear` | — | Clear all autoresponses. |
| `&autoresponder list` | `show` | List autoresponses. |
| `&autoresponder remove` | `rm`, `delete` | Remove an autoresponse. |

</details>

### 📝 Logging

> Per-event server logs, moderation logs, message/member events, webhook logging and moderator activity statistics.

<details><summary><b>9 commands</b></summary>

| Command | Aliases | Description |
| --- | --- | --- |
| `&logging` | `log` | Configure server event logging. |
| `&logging config` | `show` | Show current logging config. |
| `&logging disable` | — | Disable a log event type. |
| `&logging enable` | — | Enable a log event type. |
| `&logging reset` | — | Reset all logging settings. |
| `&logging set` | — | Override per-type log channel. |
| `&logging setup` | — | Set default log channel for all events. |
| `&logging types` | — | List all available event types. |
| `&modstats` | `modactivity`, `staffstats` | Moderator activity: `modstats` = top moderators (30 days), `modstats @mod` = one moderator. |

</details>

### 🎉 Community

> Suggestions with voting and thresholds, polls, giveaways, feedback and staff applications.

<details><summary><b>37 commands</b></summary>

| Command | Aliases | Description |
| --- | --- | --- |
| `/poll` | — | Create a poll with button voting (slash command). |
| `&endpoll` | `closepoll`, `pollend` | End an active poll. |
| `&feedback` | — | Feedback system overview. |
| `&feedback channel` | — | Set the feedback channel. |
| `&feedback config` | — | Show feedback configuration. |
| `&feedback disable` | — | Disable feedback. |
| `&feedback send` | — | Send feedback to the developers. |
| `&gdelete` | — | Delete a giveaway without picking winners. |
| `&gend` | — | End a giveaway early by message ID. |
| `&giveaway` | `g` | Show giveaway help menu. |
| `&glist` | — | List all active giveaways in this server. |
| `&greroll` | — | Reroll winners for an ended giveaway. |
| `&gresult` | `gsettings`, `giveawayresult` | Choose where giveaway results are posted (same channel / fixed channel / DM). |
| `&gstart` | — | Start a giveaway. `&lt;duration&gt; &lt;winners&gt; &lt;prize&gt;` |
| `&moderate` | — | Approve, deny or consider a suggestion. |
| `&poll` | `createpoll`, `quickpoll` | Create a poll with button voting. |
| `&pollresult` | `pollsettings`, `pollresults` | Choose where poll results are posted (same channel / fixed channel / DM). |
| `&polls` | `activepolls`, `pollist` | List active polls. |
| `&removesuggestions` | — | Remove the suggestion channel. |
| `&setlogs` | — | Set the channel for popular suggestions. |
| `&setsuggestions` | — | Set the suggestion channel. |
| `&staff` | — | Staff application system overview. |
| `&staff accept` | — | Accept a staff application. |
| `&staff apply` | — | Open a staff application. |
| `&staff channel` | — | Set the application review channel. |
| `&staff deny` | — | Deny a staff application. |
| `&staff disable` | — | Disable staff applications. |
| `&staff list` | — | List pending staff applications. |
| `&staff question` | — | Manage application questions. |
| `&staff question add` | — | Add an application question. |
| `&staff question remove` | — | Remove an application question. |
| `&staff questions` | — | List application questions. |
| `&staff role` | — | Set the role granted on acceptance. |
| `&staff setup` | — | Set up staff applications. |
| `&suggest` | — | Submit a suggestion. |
| `&threadconfig` | — | Configure suggestion discussion threads. |
| `&votethreshold` | — | Set the upvote threshold for forwarding suggestions. |

</details>

### 🤖 AI, Fun & Social

> AI chat, ask, explain, summarize, image analysis, code generation, personalities, roleplay GIF actions, image fun and Last.fm.

<details><summary><b>51 commands</b></summary>

| Command | Aliases | Description |
| --- | --- | --- |
| `&ai` | — | AI chatbot and utility commands |
| `&ai activate` | — | Enable AI chat in a channel. Usage: ai activate [#channel] [all\|mention] |
| `&ai analyse` | `analyze` | Analyse an image (attach one, give a URL, or reply to a message) or text. |
| `&ai ask` | — | Ask AI a question |
| `&ai channels` | — | List channels where AI chat is enabled. |
| `&ai code` | — | Generate code using AI |
| `&ai conversation-clear` | — | Clear user's conversation history |
| `&ai conversation-stats` | — | View conversation statistics for the user |
| `&ai database-clear` | — | Clear user's own AI conversation data and personality |
| `&ai deactivate` | — | Disable AI chat. Usage: ai deactivate [#channel] \| ai deactivate all |
| `&ai explain` | — | Explain topics using AI |
| `&ai fact` | — | Get a random fact or fact on a specific topic |
| `&ai mood-analyzer` | — | Analyze mood and sentiment of text |
| `&ai personality` | — | Set your personal AI personality |
| `&ai roleplay-disable` | — | Disable roleplay mode |
| `&ai roleplay-enable` | — | Enable roleplay mode |
| `&ai summarize` | — | Summarize text using AI |
| `&ai tone` | — | Pick between a friendly human tone and a professional assistant tone. |
| `&anime` | — | Send a random anime image. |
| `&bite` | — | Bite someone with a GIF. |
| `&blush` | — | Blush with a GIF. |
| `&boy` | — | Send a random boy image. |
| `&couple` | — | Send a random couple image. |
| `&cry` | — | Cry with a GIF. |
| `&cuddle` | — | Cuddle someone with a GIF. |
| `&dance` | — | Dance with a GIF. |
| `&girl` | — | Send a random girl image. |
| `&highfive` | — | High-five someone with a GIF. |
| `&hug` | — | Hug someone with a GIF. |
| `&kiss` | — | Kiss someone with a GIF. |
| `&lastfm` | `lfm` | Last.fm account and music statistics. |
| `&lastfm nowplaying` | `np` | Show what you are listening to. |
| `&lastfm profile` | — | Show a Last.fm profile. |
| `&lastfm recent` | — | Show recent scrobbles. |
| `&lastfm remove` | `unlink` | Unlink your Last.fm account. |
| `&lastfm set` | — | Link your Last.fm username. |
| `&lastfm topalbums` | — | Show top albums. |
| `&lastfm topartists` | — | Show top artists. |
| `&lastfm toptracks` | — | Show top tracks. |
| `&laugh` | — | Laugh with a GIF. |
| `&pat` | — | Pat someone with a GIF. |
| `&poke` | — | Poke someone with a GIF. |
| `&punch` | — | Punch someone with a GIF. |
| `&roleplay` | `rp` | List the roleplay GIF actions. |
| `&slap` | — | Slap someone with a GIF. |
| `&smile` | — | Smile with a GIF. |
| `&stare` | — | Stare with a GIF. |
| `&tickle` | — | Tickle someone with a GIF. |
| `&wave` | — | Wave at someone with a GIF. |
| `&wink` | — | Wink with a GIF. |
| `&yeet` | — | Yeet someone with a GIF. |

</details>

### 🧰 Utility & Tools

> Calculator, reminders, todo lists, tags, embeds, container builder, timers, emoji steal, vanity roles, autopost and quality-of-life commands.

<details><summary><b>52 commands</b></summary>

| Command | Aliases | Description |
| --- | --- | --- |
| `&autopost` | — | Manage scheduled autoposts. |
| `&autopost add` | — | Add a scheduled autopost. |
| `&autopost interval` | — | Set the autopost interval. |
| `&autopost list` | — | List autoposts. |
| `&autopost pause` | — | Pause an autopost. |
| `&autopost remove` | — | Remove an autopost. |
| `&autopost resume` | — | Resume an autopost. |
| `&autopost test` | — | Send a test autopost. |
| `&calc` | `calculate`, `math` | Evaluate a maths expression. |
| `&choose` | `pick` | Pick one option at random: choose pizza \| burger \| sushi |
| `&containerbuilder` | `cbuilder`, `buildcontainer`, `containers` | Open the premium container builder. |
| `&easytag` | `et` | Manage easy tags. |
| `&easytag list` | — | List easy tags. |
| `&easytag mentions` | — | Toggle mention filtering for easy tags. |
| `&easytag remove` | `delete`, `off` | Remove an easy tag. |
| `&easytag reset` | — | Reset easy tag settings. |
| `&easytag role` | — | Set the role that can manage easy tags. |
| `&easytag setup` | `set`, `add` | Set up easy tags. |
| `&editsnipe` | `esnipe` | Show the last edited message in this channel. |
| `&embed` | — | Create and manage personalized embeds. |
| `&embed create` | — | Open the embed builder modal. |
| `&farewell` | — | Farewell message settings. |
| `&farewell config` | — | Show farewell configuration. |
| `&farewell disable` | `reset` | Turn farewell messages off. |
| `&farewell message` | — | Set the farewell message. |
| `&farewell setup` | — | Post a message when members leave. |
| `&farewell test` | — | Send a test farewell message. |
| `&flip` | `coinflip`, `coin` | Flip a coin. |
| `&remind` | `remindme`, `reminder` | Remind yourself later, e.g. remind 2h30m take a break. |
| `&remindcancel` | `unremind`, `delremind` | Cancel one of your reminders by its id. |
| `&reminders` | `remindlist`, `myreminders` | Show your pending reminders. |
| `&roll` | `dice` | Roll dice, e.g. roll 2d20 (max 20 dice, 1000 sides). |
| `&snowflake` | `idinfo`, `created` | When was a Discord ID (user, server, channel, message...) created? |
| `&steal` | `addemoji` | Copy custom emojis into this server (give them, or reply to a message that has some). |
| `&tag` | — | Show or use a tag. |
| `&tagcheck` | `tc` | Manage tag moderation. |
| `&tagcheck list` | — | List tag moderation rules. |
| `&tagcheck mentions` | — | Toggle mention filtering for tags. |
| `&tagcheck remove` | `delete`, `off` | Remove a tag moderation rule. |
| `&tagcheck role` | — | Set the role exempt from tag moderation. |
| `&tagcheck setup` | `set`, `add` | Set up tag moderation. |
| `&timer` | `tstart` | Start a countdown timer. |
| `&timestamp` | `ts`, `time` | Discord timestamps for a time from now, e.g. timestamp 2h30m (or -1d for the past). |
| `&todo` | — | Personal todo list. |
| `&todo add` | — | Add an item to your to-do list. |
| `&todo clear` | — | Clear your to-do list. |
| `&todo list` | — | Show your to-do list. |
| `&todo remove` | `done`, `delete` | Remove a to-do item. |
| `&vanityroles` | `vanity` | Vanity role settings. |
| `&vanityroles config` | — | Show the vanity role setup. |
| `&vanityroles reset` | — | Turn vanity roles off. |
| `&vanityroles setup` | — | Give a role for a vanity in a member's status. |

</details>

---

## Deployment on Render

The repository includes a [`render.yaml`](render.yaml) blueprint that creates a **web service** and keeps the bot online.

1. Fork or push this repository to GitHub.
2. In Render, choose **New → Blueprint** and select this repository.
3. Render reads `render.yaml` and provisions the service automatically.
4. Add the secret environment variables in the Render dashboard:
   - `DISCORD_TOKEN`
   - `CLIENT_ID`
   - `CLIENT_SECRET`
   - `DEVELOPER_ID`
   - `LAVALINK_PASSWORD`
   - `GROQ_API_KEY`
   - `GOOGLE_API_KEY` or `GEMINI_API_KEY`
5. Deploy.

The web server binds to Render's `PORT` automatically and `/` is the health check.

- `/` — live terminal-style status page
- `/api/status` — JSON bot statistics
- `/health` — plain `ok` health check
- `/music` — music Activity page

> **Free plan note:** Render free web services sleep after inactivity, which disconnects the bot. Use an external pinger or an always-on instance for 24/7 uptime.

---

## Project structure

```text
.
├── main.py                 # Bot entry point, cog loading, prefix handling, status rotation
├── cogs/                   # Feature modules (moderation, music, tickets, AI, ...)
├── utils/                  # Shared helpers: config, UI, storage, logging, help
├── vision/                 # Emoji registry and partial-emoji helpers
├── scripts/                # Emoji tools, audits and maintenance scripts
├── assets/                 # Emoji art, fonts and the Zorwyn logo
├── emojis.json             # Emoji definitions and fallbacks
├── render.yaml             # Render web service blueprint
├── requirements.txt
├── .env.example            # Environment template
└── README.md
```

---

## Emoji registry

Custom emojis are defined in `emojis.json` and uploaded to the bot application on startup. `emojis.uploaded.json` is a runtime cache of uploaded emoji IDs and is not committed.

The Zorwyn logo is registered as `HX_ZORWYN` and points to `assets/emojis/Zorwyn.png`.

Useful scripts:

```bash
python scripts/verify_emojis.py
python scripts/upload_application_emojis.py
```

---

## Status API

The status page at `/` shows uptime, server/user counts, gateway ping, loaded commands and modules. It refreshes from `/api/status` every 10 seconds.

Example:

```bash
curl https://your-service.onrender.com/api/status
```

```json
{
  "ready": true,
  "name": "Zorwyn",
  "uptime": 93784,
  "guilds": 12,
  "users": 15400,
  "latency": 42,
  "commands": 228,
  "cogs": 66,
  "python": "3.12.7",
  "discordpy": "2.7.0",
  "prefix": "&",
  "shards": 1
}
```

---

## Support

- **Invite:** [Add Zorwyn to your server](https://discord.com/oauth2/authorize?client_id=1579597705838207282&permissions=8&integration_type=0&scope=bot+applications.commands)
- **Issues:** [github.com/Bliss-sys-dev/Zorwyn/issues](https://github.com/Bliss-sys-dev/Zorwyn/issues)
- **Repository:** [github.com/Bliss-sys-dev/Zorwyn](https://github.com/Bliss-sys-dev/Zorwyn)

<div align="center">

**Made with ❤️ for Discord communities.**

</div>
