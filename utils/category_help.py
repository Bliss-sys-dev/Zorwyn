import logging as _logging
import discord
from discord import ui
from utils import emojis as E
from vision.emojis import E as _EMGR, partial as _EMOJI_PARTIAL

# Discord rejects non-emoji unicode in component emoji fields, so the nav
# buttons use real unicode emoji whenever the custom emoji is not ready yet.
_NAV_FALLBACK = {
    "FIRST":  "⏮️",
    "PREV":   "◀️",
    "DELETE": "🗑️",
    "NEXT":   "▶️",
    "LAST":   "⏭️",
}


def _nav_partial(key: str) -> discord.PartialEmoji:
    emoji = _EMOJI_PARTIAL(key)
    if emoji.id is None:
        # Cogs load before the startup emoji sync finishes. Re-read the uploaded
        # cache here so the real custom emoji is used as soon as it is available.
        try:
            _EMGR.reload()
        except Exception:
            pass
        emoji = _EMOJI_PARTIAL(key)
    if emoji.id is not None:
        return emoji
    # Last-resort safety net: Discord rejects non-emoji unicode here, so never
    # send the raw "|◀"/"▶|" fallbacks even if the custom emoji is missing.
    return discord.PartialEmoji(name=_NAV_FALLBACK[key])

BLACK          = discord.Colour(0x000000)
ITEMS_PER_PAGE = 7


CATEGORIES = {
    "honeypot": {
        "title": "honeypot",
        "aliases": ["hp"],
        "commands": [
            ("honeypot", "Show honeypot protection status."),
            ("honeypot setup", "Create and enable the decoy channel; kick is the default action."),
            ("honeypot disable", "Disable honeypot monitoring."),
            ("honeypot action", "Choose kick or ban for detected users."),
            ("honeypot setlog", "Set the moderation log channel."),
            ("honeypot whitelist", "Toggle a member or role on the whitelist."),
            ("honeypot config", "View honeypot settings."),
        ],
    },
    "moderation": {
        "title"   : "moderation",
        "aliases" : ["mod"],
        "commands": [
            ("ban",         "Ban a member from the server."),
            ("tempban",     "Temporarily ban a member for a duration."),
            ("fakeban",     "Fake ban a member."),
            ("softban",     "Ban and unban to delete messages."),
            ("kick",        "Kick a member from the server."),
            ("mute",        "Timeout/mute a member."),
            ("unmute",      "Remove timeout from a member."),
            ("unban",       "Unban a user by their ID."),
            ("temprole",    "Temporarily give a role to a member."),
            ("rolegive",    "Give a role to a member."),
            ("roleremove",  "Remove a role from a member."),
            ("nick",        "Change or reset a member's nickname."),
            ("nuke",        "Clone and delete a channel."),
            ("unbanall",    "Unban all banned users."),
            ("lock",        "Lock a channel."),
            ("unlock",      "Unlock a channel."),
            ("lockall",     "Lock all text channels."),
            ("unlockall",   "Unlock all text channels."),
            ("hide",        "Hide a channel from members."),
            ("unhide",      "Unhide a channel."),
            ("hideall",     "Hide all text channels."),
            ("unhideall",   "Unhide all text channels."),
            ("slowmode",    "Set slowmode for a channel."),
            ("unslowmode",  "Remove slowmode from a channel."),
            ("snipe",       "Snipe the last deleted message."),
        ],
    },

    "automod": {
        "title"   : "automod",
        "aliases" : ["automodhelp", "amhelp", "spamhelp", "modhelp", "filterhelp"],
        "commands": [
            ("automod",                 "Show the AutoMod main panel."),
            ("automod enable",          "Create & enable all 10 native AutoMod rules."),
            ("automod disable",         "Turn all AutoMod rules off (keeps config)."),
            ("automod manage",          "Toggle individual rules on/off."),
            ("automod settings",        "View/edit punishment & mute time per rule."),
            ("automod rules",           "Show what each of the 10 rules does."),
            ("automod reset",           "Delete all rules and reset configuration."),
            ("automod sync",            "Repair, re-create and re-sync the 10 rules."),
            ("automod logging",         "Set or reset the AutoMod log channel."),
            ("automod help",            "Show this help panel."),

            ("automod wl channel",      "Whitelist a channel."),
            ("automod wl role",         "Whitelist a role."),
            ("automod wl show",         "View whitelisted channels & roles."),
            ("automod wl reset",        "Clear the whitelist."),

            ("automod bl add",          "Add a blocked word."),
            ("automod bl remove",       "Remove a blocked word."),
            ("automod bl list",         "View blocked words."),
        ],
    },
    "list": {
        "title"   : "list",
        "aliases" : ["ls"],
        "commands": [
            ("list hypesquad",      "Lists members in hypesquad houses."),
            ("list pending",        "Lists members pending membership screening."),
            ("list channels",       "Lists all text channels."),
            ("list timeouts",       "Lists all timed out members."),
            ("list hasperms",       "Lists members with a specific permission."),
            ("list bans",           "Lists all banned users."),
            ("list users",          "Lists all human members."),
            ("list boosters",       "Lists all server boosters."),
            ("list emojis",         "Lists server emojis."),
            ("list bots",           "Lists all bots."),
            ("list admins",         "Lists all admins."),
            ("list mods",           "Lists all moderators."),
            ("list roles",          "Lists all roles with ID and member count."),
            ("list invoice",        "Lists members in a voice channel."),
            ("list activedeveloper","Lists members with Active Developer badge."),
            ("list joinedat",       "Lists members by their join date."),
            ("list early",          "Lists members with the early supporter badge."),
            ("list inrole",         "Lists members with a specific role."),
            ("list createdat",      "Lists members by their account creation date."),
            ("list bughunters",     "Lists members with Bug Hunter badge."),
        ],
    },
    "channel": {
        "title"   : "channel",
        "aliases" : ["ch"],
        "commands": [
            ("channel create",   "Create a new text channel."),
            ("channel delete",   "Delete a channel."),
            ("channel rename",   "Rename current channel."),
            ("channel clone",    "Clone a channel."),
            ("channel transfer", "Move channel to a category."),
        ],
    },
    "role": {
        "title"   : "role",
        "aliases" : ["r"],
        "commands": [
            ("role <member> <roles>", "Give one or more roles (comma-separated)."),
            ("role assign",  "Give one or more roles to a member."),
            ("role remove",  "Take one or more roles from a member."),
            ("role create",  "Create one or more comma-separated roles."),
            ("role delete",  "Delete roles, or `all` manageable roles."),
            ("role edit",    "Open the interactive role editor."),
            ("role info",    "Show detailed information about a role."),
            ("role icon",    "View or set a role icon."),
            ("role history", "Show a member's recent role changes."),
            ("role limit",   "Cap how many members a role may have."),
            ("role lock",    "Lock a role so the bot won't touch it."),
            ("role autorole add",    "Add an autorole rule."),
            ("role autorole list",   "List autorole rules."),
            ("role autorole remove", "Remove an autorole rule."),
            ("role autorole reset",  "Clear every autorole rule."),
            ("role mass",    "Add/remove a role for everyone, humans or bots."),
            ("role mass cancel", "Stop the running mass operation."),
            ("role temp assign", "Give a role for a limited time."),
            ("role temp extend", "Extend a temporary role."),
            ("role temp list",   "List active temporary roles."),
            ("role temp remove", "Remove a temporary role early."),
            ("role rename",  "Renames a role."),
            ("role colour",  "Changes the color of a role."),
            ("role all",     "Give the role to all members."),
            ("role humans",  "Give the role to all human members."),
            ("role bots",    "Give the role to all bot members."),
            ("rrole",        "Remove role from all members."),
            ("rrolehumans",  "Remove role from all humans."),
            ("rrolebots",    "Remove role from all bots."),
            ("rroleall",     "Remove role from absolutely everyone."),
            ("bulkrole add",      "Give up to 5 roles to humans, bots, everyone or selected members."),
            ("bulkrole remove",   "Take up to 5 roles from humans, bots, everyone or selected members."),
            ("bulkrole status",   "Progress of the running bulk operation."),
            ("bulkrole cancel",   "Stop the running bulk operation."),
            ("bulkrole logs",     "Recent bulk role operations."),
            ("bulkrole log",      "Full details of one bulk operation."),
            ("bulkrole logchannel","Set the channel where bulk operations are logged."),
        ],
    },
    "purge": {
        "title"   : "purge",
        "aliases" : ["clear", "clean"],
        "commands": [
            ("clear",          "Clear a number of messages."),
            ("clearall",       "Clear all messages (up to 1000)."),
            ("clearuser",      "Clear messages from a specific user."),
            ("clearbots",      "Clear bot messages."),
            ("clearembed",     "Clear messages with embeds."),
            ("clearmentions",  "Clear messages with mentions."),
            ("clearreactions", "Remove all reactions from messages."),
            ("clearfiles",     "Clear messages with file attachments."),
            ("clearimages",    "Clear messages with images."),
            ("clearemoji",     "Clear messages with custom emojis."),
            ("clearcontain",   "Clear messages containing specific text."),
        ],
    },
    "general": {
        "title"   : "general",
        "aliases" : ["info", "bot"],
        "commands": [
            ("ping",      "Check bot's latency."),
            ("pong",      "Pong!"),
            ("stats",     "View comprehensive bot statistics."),
            ("uptime",    "Check how long bot has been running."),
            ("system",    "View system resource usage."),
        ],
    },


    "embed": {
        "title"   : "embed",
        "aliases" : ["embeds"],
        "commands": [
            ("embed",          "Embed builder root command."),
            ("embed create",   "Open the embed builder modal."),
        ],
    },

    "goodbye": {
        "title"   : "goodbye",
        "aliases" : ["bye", "goodbyes"],
        "commands": [
            ("goodbye setup",        "Interactive goodbye panel: presets with undo, editors, preview, test."),
            ("goodbye preset",       "Apply a ready-made look (classic, soft, sunset...). Has an Undo button."),
            ("goodbye preview",      "See the goodbye yourself, nothing is posted."),
            ("goodbye channel",      "Set goodbye channel."),
            ("goodbye type",         "Set type: simple or container."),
            ("goodbye content",      "Plain text shown above the container."),
            ("goodbye title",        "Container title."),
            ("goodbye description",  "Container description body."),
            ("goodbye color",        "Container accent color (hex)."),
            ("goodbye thumbnail",    "Container thumbnail image URL."),
            ("goodbye image",        "Container main image URL."),
            ("goodbye message",      "Simple-mode message text."),
            ("goodbye button",       "Add or remove link buttons under the message."),
            ("goodbye deleteafter",  "Auto-delete goodbye after N seconds."),
            ("goodbye test",         "Send a test goodbye message."),
            ("goodbye config",       "Show current configuration."),
            ("goodbye variables",    "List supported template variables."),
            ("goodbye disable",      "Disable goodbye messages."),
        ],
    },

    "greet": {
        "title"   : "greet",
        "aliases" : ["welcome", "welcomer"],
        "commands": [
            ("greet setup",        "Interactive welcome panel: presets, editors, preview."),
            ("greet preset",       "Apply a ready-made look (classic, cozy, royal, neon...)."),
            ("greet preview",      "See the welcome yourself, nothing is posted."),
            ("greet channel",      "Set welcome channel."),
            ("greet type",         "Set greet type: simple or container."),
            ("greet content",      "Plain text shown above the container."),
            ("greet title",        "Container title."),
            ("greet description",  "Container description body."),
            ("greet color",        "Container accent color (hex)."),
            ("greet thumbnail",    "Container thumbnail image URL."),
            ("greet image",        "Container main image URL."),
            ("greet message",      "Simple-mode message text."),
            ("greet deleteafter",  "Auto-delete welcome after N seconds."),
            ("greet test",         "Send a test welcome message."),
            ("greet config",       "Show current configuration."),
            ("greet variables",    "List supported template variables."),
            ("greet disable",      "Disable welcome messages."),
            ("joindm",             "Show the join DM help."),
            ("joindm on",          "Send a private welcome DM to every new member."),
            ("joindm off",         "Turn the join DM off."),
            ("joindm title",       "Set the heading of the join DM."),
            ("joindm message",     "Set the text of the join DM."),
            ("joindm test",        "Send the join DM to yourself."),
            ("joindm view",        "Show the join DM settings."),
            ("joindm reset",       "Reset the join DM to defaults."),
        ],
    },

    "tracker": {
        "title": "tracker",
        "aliases": ["track"],
        "commands": [
            ("messages",          "Show message count for a user."),
            ("addmessages",       "Add messages to a user's count."),
            ("removemessages",    "Remove messages from a user's count."),
            ("resetmessages",     "Reset messages for user or all."),
            ("blacklistchannel",  "Blacklist channel from tracking."),
            ("unblacklistchannel","Remove channel from blacklist."),
            ("blacklistedchannels","List blacklisted channels."),
            ("tracker",           "Show server tracking overview."),
        ],
    },
    "invitetracker": {
        "title": "invitetracker",
        "aliases": ["invites", "invtracker"],
        "commands": [
            ("invitetracker setup",      "Quick setup: enable and pick a log channel."),
            ("invitetracker enable",     "Turn invite tracking on."),
            ("invitetracker disable",    "Turn invite tracking off."),
            ("invitetracker logchannel", "Set the invite log channel."),
            ("invitetracker welcomemsg", "Set the join message shown with inviter."),
            ("invitetracker minage",     "Account age (days) below which joins count as fake."),
            ("invitetracker config",     "Show current settings."),
            ("invitetracker reset",      "Reset invite tracker settings."),
            ("invites",                  "Show invite stats for a user."),
            ("inviter",                  "Show who invited a member."),
            ("invited",                  "List members a user invited."),
            ("invitecodes",              "List a user's invite codes."),
            ("inviteleaderboard",        "Top inviters of the server."),
            ("invitelogs",               "Recent join/leave invite logs."),
            ("invitestats",              "Server-wide invite statistics."),
            ("addinvites",               "Add bonus invites to a user."),
            ("removeinvites",            "Remove bonus invites from a user."),
            ("resetinvites",             "Reset a user's invites."),
            ("resetallinvites",          "Reset invites for everyone."),
            ("inviterewards add",        "Give a role at N invites."),
            ("inviterewards remove",     "Remove an invite reward."),
            ("inviterewards list",       "List invite rewards."),
        ],
    },
    "autorole": {
        "title": "autorole",
        "aliases": ["autoroles"],
        "commands": [
            ("autorole humans add",     "Add human autorole."),
            ("autorole humans remove",  "Remove human autorole."),
            ("autorole humans list",    "List human autoroles."),
            ("autorole bots add",       "Add bot autorole."),
            ("autorole bots remove",    "Remove bot autorole."),
            ("autorole bots list",      "List bot autoroles."),
        ],
    },
    "autoresponder": {
        "title": "autoresponder",
        "aliases": ["ar"],
        "commands": [
            ("ar add",            "Add autoresponse (exact match)."),
            ("ar addcontains",    "Trigger if message contains text."),
            ("ar addstart",       "Trigger if message starts with text."),
            ("ar remove",         "Remove an autoresponse."),
            ("ar list",           "List autoresponses."),
            ("ar clear",          "Clear all autoresponses."),
        ],
    },
    "autoreact": {
        "title": "autoreact",
        "aliases": ["arc"],
        "commands": [
            ("arc add",           "Add trigger-based autoreact."),
            ("arc channel",       "Auto-react in entire channel."),
            ("arc remove",        "Remove trigger autoreact."),
            ("arc removechannel", "Remove channel autoreact."),
            ("arc list",          "List all autoreacts."),
            ("arc clear",         "Clear all autoreacts."),
        ],
    },
    "reactionrole": {
        "title": "reactionrole",
        "aliases": ["rr"],
        "commands": [
            ("rr add",            "Bind emoji to role on a message."),
            ("rr remove",         "Remove a reaction role binding."),
            ("rr list",           "List all reaction roles."),
            ("rr clear",          "Clear all reaction roles on a message."),
        ],
    },
    "logging": {
        "title": "logging",
        "aliases": ["log"],
        "commands": [
            ("log setup",         "Set default log channel for all events."),
            ("log set",           "Override per-type log channel."),
            ("log enable",        "Enable a log event type."),
            ("log disable",       "Disable a log event type."),
            ("log config",        "Show current logging config."),
            ("log types",         "List all available event types."),
            ("log reset",         "Reset all logging settings."),
        ],
    },

    "giveaway": {
        "title"   : "giveaway",
        "aliases" : ["g", "gw"],
        "commands": [
            ("giveaway",       "Show giveaway help menu."),
            ("gstart",         "Start a giveaway. `<duration> <winners> <prize>`"),
            ("gend",           "End a giveaway early by message ID."),
            ("greroll",        "Reroll winners for an ended giveaway."),
            ("glist",          "List all active giveaways in this server."),
            ("gdelete",        "Delete a giveaway without picking winners."),
            ("gresult",        "Choose where results go: same channel, fixed channel or DM."),
        ],
    },

    "utility": {
        "title"   : "utility",
        "aliases" : ["util", "misc"],
        "commands": [
            ("@mention",       "Mention the bot to see prefix info & links."),
            ("(auto) welcome", "DM owner & post in server when bot joins."),
        ],
    },

    "music": {
        "title"   : "music",
        "aliases" : ["songs", "player"],
        "commands": [
            ("play",        "Play a song or add it to the queue."),
            ("pause",       "Pause the music."),
            ("resume",      "Resume the music."),
            ("skip",        "Skip the current song."),
            ("skipto",      "Skip to a position in the queue."),
            ("stop",        "Stop the music and clear the queue."),
            ("seek",        "Jump to a time in the current song."),
            ("nowplaying",  "Show the current song with controls."),
            ("volume",      "Show or set the volume."),
            ("queue",       "Show the queue."),
            ("loop",        "Loop the song, the queue, or turn it off."),
            ("shuffle",     "Shuffle the queue."),
            ("removesong",  "Remove a song from the queue."),
            ("clearqueue",  "Clear the queue."),
            ("lyrics",      "Show lyrics of the current song or a search."),
            ("livelyrics",  "Synced lyrics that follow the song."),
            ("247",         "Stay in the voice channel 24/7."),
            ("musicstats",  "Music stats and Lavalink node status."),
            ("join",        "Join your voice channel."),
            ("leave",       "Leave the voice channel."),
        ],
    },
    "voice": {
        "title"   : "voice",
        "aliases" : ["vc", "voicemod", "j2c"],
        "commands": [
            ("voice mute",       "Server mute a member in voice."),
            ("voice unmute",     "Remove a voice mute."),
            ("voice deafen",     "Server deafen a member."),
            ("voice undeafen",   "Remove a voice deafen."),
            ("voice kick",       "Disconnect a member from voice."),
            ("voice move",       "Move a member to another voice channel."),
            ("voice pull",       "Pull a member into your voice channel."),
            ("voice muteall",    "Mute everyone in your voice channel."),
            ("voice unmuteall",  "Unmute everyone in your voice channel."),
            ("voice deafenall",  "Deafen everyone in your voice channel."),
            ("voice undeafenall","Undeafen everyone in your voice channel."),
            ("voice kickall",    "Disconnect everyone in your voice channel."),
            ("voice moveall",    "Move everyone in your channel elsewhere."),
            ("voice pullall",    "Pull everyone from a channel into yours."),
            ("voice lock",       "Stop new members joining your channel."),
            ("voice unlock",     "Let members join your channel again."),
            ("voice private",    "Hide your voice channel."),
            ("voice unprivate",  "Show your voice channel again."),
            ("j2c setup",        "Create a join-to-create hub channel."),
            ("j2c config",       "Show the join-to-create setup."),
            ("j2c reset",        "Turn join-to-create off."),
            ("j2c name",         "Rename your temporary channel."),
            ("j2c limit",        "Set a user limit on your temporary channel."),
            ("j2c lock",         "Lock your temporary channel."),
            ("j2c unlock",       "Unlock your temporary channel."),
            ("j2c template",     "Set the name template, e.g. {user}'s VC."),
            ("j2c panel",        "Post the button control panel."),
            ("j2c hide",         "Hide your temporary channel."),
            ("j2c unhide",       "Show your temporary channel again."),
            ("j2c claim",        "Claim a channel whose owner left."),
            ("j2c transfer",     "Give your temporary channel to someone else."),
            ("j2c kick",         "Kick a member from your temporary channel."),
            ("j2c ban",          "Ban a member from your temporary channel."),
        ],
    },
    "leveling": {
        "title"   : "leveling",
        "aliases" : ["levels", "xphelp", "ranking"],
        "commands": [
            ("rank",                    "Show a rank card with level and XP."),
            ("leaderboard",             "Top members: all-time, weekly, monthly, season, voice or messages."),
            ("prestige",                "Reset to level 0 for a badge and permanent XP bonus."),
            ("xpevent",                 "Show running XP events (like double XP)."),
            ("season",                  "Show the current season and its top members."),
            ("rewards",                 "List the level role rewards."),
            ("streak",                  "Claim your daily streak XP bonus."),
            ("leveling",                "Show the leveling settings."),
            ("leveling toggle",         "Turn leveling on or off."),
            ("leveling enable",         "Turn leveling on."),
            ("leveling disable",        "Turn leveling off. XP is paused, levels are kept."),
            ("leveling range",          "Set the XP range per message."),
            ("leveling cooldown",       "Set the message XP cooldown."),
            ("leveling voice",          "Turn voice XP on or off."),
            ("leveling voicerate",      "Set voice XP per minute."),
            ("leveling stack",          "Keep earlier reward roles or only the highest."),
            ("leveling announce",       "Choose where level-ups are announced."),
            ("leveling message",        "Set the level-up message."),
            ("leveling reward add",     "Give a role at a level."),
            ("leveling reward remove",  "Remove a level reward."),
            ("leveling multiplier set", "Set an XP multiplier for a role or channel."),
            ("leveling multiplier server", "Set a server-wide XP multiplier."),
            ("leveling blacklist add",  "Stop a member, role or channel earning XP."),
            ("leveling give",           "Give XP to a member."),
            ("leveling event start",    "Start a timed XP boost, e.g. 2 2h Weekend."),
            ("leveling event stop",     "Stop a running XP event."),
            ("leveling season start",   "Start a season (optional length and name)."),
            ("leveling season end",     "End the season and announce the winners."),
            ("leveling prestige",       "Configure prestige: max, level, bonus, roles."),
            ("leveling take",           "Take XP from a member."),
            ("leveling setlevel",       "Set a member's level."),
            ("leveling reset",          "Reset a member's XP."),
            ("leveling resetall",       "Reset everyone's XP."),
        ],
    },
    "botsettings": {
        "title"   : "botsettings",
        "aliases" : ["settings", "serversettings"],
        "commands": [
            ("settings",         "Show all server settings in one panel."),
            ("language",         "Set the bot language (en / hi)."),
            ("embedcolor",       "Set the accent color of bot panels."),
            ("botnick",          "Change the bot's nickname here."),
            ("modlogs",          "View or set the default log channel."),
            ("commands",         "List disabled commands."),
            ("commands disable", "Disable a command or category."),
            ("commands enable",  "Re-enable a command or category."),
            ("botreset",         "Reset all server settings."),
        ],
    },
    "extras": {
        "title"   : "extras",
        "aliases" : ["more", "tools"],
        "commands": [
            ("todo add",        "Add an item to your to-do list."),
            ("todo list",       "Show your to-do list."),
            ("todo remove",     "Remove a to-do item."),
            ("todo clear",      "Clear your to-do list."),
            ("remind",          "Remind yourself later, for example 2h30m."),
            ("reminders",       "List your pending reminders."),
            ("remindcancel",    "Cancel a reminder by its id."),
            ("timestamp",       "Make Discord timestamps, e.g. timestamp 2h30m."),
            ("snowflake",       "Show when a Discord ID was created."),
            ("choose",          "Pick randomly: choose pizza | burger."),
            ("roll",            "Roll dice, e.g. roll 2d20."),
            ("flip",            "Flip a coin."),
            ("calc",            "Calculate a maths expression."),
            ("steal",           "Copy custom emojis into this server."),
            ("editsnipe",       "Show the last edited message."),
            ("farewell setup",  "Post a message when members leave."),
            ("farewell message","Set the farewell message."),
            ("farewell test",   "Send a test farewell message."),
            ("farewell disable","Turn farewell messages off."),
            ("vanity setup",    "Give a role for a vanity in a member's status."),
            ("vanity config",   "Show the vanity role setup."),
            ("vanity reset",    "Turn vanity roles off."),
            ("namestyle",       "Style the bot's display name in this server."),
            ("supportsetup",    "Owner only: build a full support server in an empty server."),
        ],
    },
    "verification": {
        "title"   : "verification",
        "aliases" : ["verify", "captcha"],
        "commands": [
            ("verification setup",     "Turn on verification with a channel and roles."),
            ("verification mode",      "Choose button or captcha verification."),
            ("verification text",      "Set the panel title and description."),
            ("verification panel",     "Post or refresh the verification panel."),
            ("verification minage",    "Kick accounts younger than this many days."),
            ("verification autokick",  "Kick members who don't verify in time."),
            ("verification log",       "Choose a verification log channel."),
            ("verification lockdown",  "Hide other channels from the unverified role."),
            ("verification manual",    "Verify a member by hand."),
            ("verification unverify",  "Make a member verify again."),
            ("verification enable",    "Turn verification on."),
            ("verification disable",   "Turn verification off."),
        ],
    },
    "premium": {
        "title"   : "premium",
        "aliases" : ["prem"],
        "commands": [
            ("premium",          "Check this server's premium status."),
            ("activate",         "Use a premium slot on this server."),
            ("redeemcode",       "Redeem a premium code to claim your reward."),
            ("custombot",        "Customize the bot's profile in this server."),
            ("containerbuilder", "Build and send containers with a live preview."),
        ],
    },
    "security": {
        "title"   : "security",
        "aliases" : ["securityhelp", "antinukehelp", "protection", "raidhelp", "nukehelp"],
        "commands": [
            ("antinuke",              "Show the main antinuke panel."),
            ("antinuke enable",       "Enable antinuke protection on the server."),
            ("antinuke disable",      "Disable antinuke on the server."),
            ("antinuke wizard",       "Auto-apply recommended antinuke settings."),
            ("antinuke filters",      "Open the filter toggle panel."),
            ("antinuke config",       "Open the Control Center: punishment, limit and window per filter."),
            ("antinuke status",       "Security score, active protections and recent incidents."),
            ("antinuke incidents",    "Show the latest antinuke incidents."),
            ("antinuke preset",       "Apply a profile: strict, balanced or chill."),
            ("antinuke limit",        "Set how many actions trigger a filter, e.g. limit chdl 2 15."),
            ("antinuke punish",       "Set the punishment for a filter, or all filters."),
            ("antinuke panic",        "Lock every channel instantly (on) or restore them (off)."),
            ("antinuke autopanic",    "Auto-lock the server when several incidents hit at once."),
            ("antinuke raid",         "Raid shield: join-flood and new-account protection."),
            ("antinuke restore",      "Auto-rebuild channels/roles deleted by a flagged user."),
            ("antinuke scan",         "Permission audit: hierarchy, admin roles, risky bots."),
            ("antinuke logs",         "Set the antinuke logs channel."),
            ("antinuke help",         "Show this help panel."),

            ("antinuke wl",           "Open whitelist panel for a user."),
            ("antinuke unwl",         "Remove a user from the whitelist."),
            ("antinuke wlist",        "View all whitelisted users."),
            ("antinuke wlreset",      "Clear the entire whitelist."),

            ("extraowner",            "Show extra owner help menu."),
            ("extraowner set",        "Add a user as extra owner."),
            ("extraowner reset",      "Remove a user from extra owners."),
            ("extraowner view",       "View all extra owners."),
            ("extraowner clear",      "Remove all extra owners."),
        ],
    },
}

CAT_ALIAS_MAP: dict[str, str] = {}
for _key, _data in CATEGORIES.items():
    for _alias in _data.get("aliases", []):
        CAT_ALIAS_MAP[_alias.lower()] = _key


def get_category(name: str) -> tuple[str | None, dict | None]:
    name = name.lower()
    if name in CATEGORIES:
        return name, CATEGORIES[name]
    if name in CAT_ALIAS_MAP:
        real = CAT_ALIAS_MAP[name]
        return real, CATEGORIES[real]
    return None, None


class CategoryHelpView(ui.LayoutView):

    def __init__(
        self,
        ctx,
        category_key : str,
        category_data: dict,
        bot_name     : str,
        prefix       : str,
    ):
        super().__init__(timeout=120)
        self.ctx           = ctx
        self.category_key  = category_key
        self.category_data = category_data
        self.bot_name      = bot_name
        self.prefix        = prefix
        self.page          = 0
        self._rebuild()

    def _total_pages(self) -> int:
        return max(
            1,
            -(-len(self.category_data["commands"]) // ITEMS_PER_PAGE),
        )

    def _build_container(self) -> ui.Container:
        cmds       = self.category_data["commands"]
        total      = self._total_pages()
        start      = self.page * ITEMS_PER_PAGE
        end        = start + ITEMS_PER_PAGE
        page_cmds  = cmds[start:end]
        title      = self.category_data["title"]
        total_cmds = len(cmds)

        container = ui.Container(accent_color=BLACK)

        container.add_item(ui.TextDisplay(
            content=f"**{self.bot_name} {title} [{total_cmds}]**"
        ))

        container.add_item(ui.TextDisplay(
            content="` <..> <required>  |  [..] [optional]`"
        ))
        container.add_item(ui.Separator())

        # Discord allows at most 10 direct children per Container, so keep every
        # command on one TextDisplay instead of adding two per command.
        lines = []
        for cmd_name, desc in page_cmds:
            lines.append(f"`{self.prefix}{cmd_name}`")
            lines.append(f"> {E.ARROW} {desc}")
        container.add_item(ui.TextDisplay(content="\n".join(lines)))

        container.add_item(ui.Separator())

        container.add_item(ui.TextDisplay(
            content=(
                f"Page `{self.page + 1}/{total}` | "
                f"Requested by {self.ctx.author.name}"
            )
        ))

        return container

    def _build_nav_row(self) -> ui.ActionRow:
        total = self._total_pages()

        nav_row = ui.ActionRow(
            ui.Button(
                emoji=_nav_partial("FIRST"),
                style=discord.ButtonStyle.secondary,
                custom_id="ch_first",
                disabled=(self.page == 0),
            ),
            ui.Button(
                emoji=_nav_partial("PREV"),
                style=discord.ButtonStyle.secondary,
                custom_id="ch_prev",
                disabled=(self.page == 0),
            ),
            ui.Button(
                emoji=_nav_partial("DELETE"),
                style=discord.ButtonStyle.danger,
                custom_id="ch_delete",
            ),
            ui.Button(
                emoji=_nav_partial("NEXT"),
                style=discord.ButtonStyle.secondary,
                custom_id="ch_next",
                disabled=(self.page >= total - 1),
            ),
            ui.Button(
                emoji=_nav_partial("LAST"),
                style=discord.ButtonStyle.secondary,
                custom_id="ch_last",
                disabled=(self.page >= total - 1),
            ),
        )
        nav_row.children[0].callback = self._first
        nav_row.children[1].callback = self._prev
        nav_row.children[2].callback = self._delete
        nav_row.children[3].callback = self._next
        nav_row.children[4].callback = self._last
        return nav_row

    def _rebuild(self):
        self.clear_items()
        self.add_item(self._build_container())
        self.add_item(self._build_nav_row())

    async def _guard(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.ctx.author.id:
            await interaction.response.send_message(
                f"{E.DENIED} This is not your help menu!",
                ephemeral=True,
            )
            return False
        return True

    async def _first(self, interaction: discord.Interaction):
        if not await self._guard(interaction): return
        self.page = 0
        self._rebuild()
        await interaction.response.edit_message(view=self)

    async def _prev(self, interaction: discord.Interaction):
        if not await self._guard(interaction): return
        if self.page > 0:
            self.page -= 1
        self._rebuild()
        await interaction.response.edit_message(view=self)

    async def _next(self, interaction: discord.Interaction):
        if not await self._guard(interaction): return
        if self.page < self._total_pages() - 1:
            self.page += 1
        self._rebuild()
        await interaction.response.edit_message(view=self)

    async def _last(self, interaction: discord.Interaction):
        if not await self._guard(interaction): return
        self.page = self._total_pages() - 1
        self._rebuild()
        await interaction.response.edit_message(view=self)

    async def _delete(self, interaction: discord.Interaction):
        if not await self._guard(interaction): return
        await interaction.response.defer()
        try:
            await interaction.message.delete()
        except Exception:
            _logging.getLogger(__name__).debug("Ignored error", exc_info=True)

    async def on_timeout(self):
        pass


async def send_category_help(ctx, category_name: str, bot) -> bool:
    key, data = get_category(category_name)
    if not key or not data:
        return False
    view = CategoryHelpView(
        ctx           = ctx,
        category_key  = key,
        category_data = data,
        bot_name      = bot.BOT_NAME,
        prefix        = ctx.prefix,
    )
    await ctx.send(view=view)
    return True
