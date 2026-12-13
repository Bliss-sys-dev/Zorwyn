import discord
from discord import ui

BLACK = discord.Colour(0x000000)

CMD_DATA = {
    "kick":          ("kick <member> [reason]",       "Kick a member from the server.",              ["kickmember"]),
    "ban":           ("ban <member> [reason]",         "Ban a member from the server.",               ["banmember"]),
    "unban":         ("unban <user_id> [reason]",      "Unban a user by their ID.",                   []),
    "softban":       ("softban <member> [reason]",     "Ban and unban to delete messages.",           []),
    "tempban":       ("tempban <member> <duration> [reason]", "Temporarily ban a member. e.g. 1h, 7d", []),
    "fakeban":       ("fakeban <member> [reason]",     "Fake ban a member.",                          []),
    "mute":          ("mute <member> [dur] [reason]",  "Timeout a member. e.g. 10m, 2h, 1d",         ["timeout"]),
    "unmute":        ("unmute <member> [reason]",      "Remove timeout from a member.",               ["untimeout"]),
    "temprole":      ("temprole <member> <role> <duration> [reason]", "Temporarily give a role.", []),
    "rolegive":      ("rolegive <member> <role>",      "Give a role to a member.",                    ["giverole"]),
    "roleremove":    ("roleremove <member> <role>",    "Remove a role from a member.",                ["removerole", "takerole"]),
    "nick":          ("nick <member> [nickname|reset]", "Change or reset a member's nickname.",        ["nickname"]),
    "lock":          ("lock [channel] [reason]",       "Lock a channel.",                             []),
    "unlock":        ("unlock [channel] [reason]",     "Unlock a channel.",                           []),
    "lockall":       ("lockall [reason]",              "Lock all text channels.",                     []),
    "unlockall":     ("unlockall [reason]",            "Unlock all text channels.",                   []),
    "hide":          ("hide [channel]",                "Hide a channel from members.",                []),
    "unhide":        ("unhide [channel]",              "Unhide a channel.",                           []),
    "hideall":       ("hideall",                       "Hide all text channels.",                     []),
    "unhideall":     ("unhideall",                     "Unhide all text channels.",                   []),
    "slowmode":      ("slowmode <seconds> [channel]",  "Set slowmode for a channel.",                 ["slow"]),
    "unslowmode":    ("unslowmode [channel]",          "Remove slowmode from a channel.",             ["unslow"]),
    "nuke":          ("nuke [channel]",                "Clone and delete a channel.",                 []),
    "snipe":         ("snipe",                         "Snipe the last deleted message.",             []),
    "unbanall":      ("unbanall",                      "Unban all banned users.",                     []),

    "channel":       ("channel <subcommand>",          "Channel management commands.",                ["ch"]),

    "role":          ("role <member> <roles>",         "Give one or more roles to a member.",         ["r"]),
    "rrole":         ("rrole <role>",                  "Remove role from all members.",               []),
    "rrolehumans":   ("rrolehumans <role>",            "Remove role from all humans.",                ["rrolehuman"]),
    "rrolebots":     ("rrolebots <role>",              "Remove role from all bots.",                  ["rrolebot"]),
    "rroleall":      ("rroleall <role>",               "Remove role from absolutely everyone.",       []),

    "clear":         ("clear <amount>",                "Clear a number of messages.",                 ["purge", "clean"]),
    "clearall":      ("clearall",                      "Clear all messages (up to 1000).",            ["purgeall"]),
    "clearuser":     ("clearuser <member> [amount]",   "Clear messages from a specific user.",        ["purgeuser"]),
    "clearbots":     ("clearbots [amount]",            "Clear bot messages.",                         ["purgebots"]),
    "clearembed":    ("clearembed [amount]",           "Clear messages with embeds.",                 ["clearembeds"]),
    "clearmentions": ("clearmentions [amount]",        "Clear messages with mentions.",               []),
    "clearreactions":("clearreactions [amount]",       "Remove all reactions from messages.",         []),
    "clearfiles":    ("clearfiles [amount]",           "Clear messages with attachments.",            []),
    "clearimages":   ("clearimages [amount]",          "Clear messages with images.",                 []),
    "clearemoji":    ("clearemoji [amount]",           "Clear messages with custom emojis.",          []),
    "clearcontain":  ("clearcontain <text>",           "Clear messages containing text.",             []),

    "ping":          ("ping",                          "Check bot latency.",                          ["latency", "ms"]),
    "pong":          ("pong",                          "Pong!",                                       []),
    "stats":         ("stats",                         "View comprehensive bot statistics.",           ["botstats", "botinfo", "bi"]),
    "uptime":        ("uptime",                        "Check how long bot has been running.",        ["up"]),
    "system":        ("system",                        "View system resource usage.",                 ["sys"]),
    "container":     ("container",                     "Build and send a Components V2 container.",   ["build", "cb"]),
    "play":          ("play <song or link>",           "Play a song or add it to the queue.",         ["p"]),
    "pause":         ("pause",                         "Pause the music.",                            []),
    "resume":        ("resume",                        "Resume the music.",                           ["unpause"]),
    "skip":          ("skip",                          "Skip the current song.",                      ["s", "next"]),
    "skipto":        ("skipto <position>",             "Skip to a position in the queue.",            ["jump"]),
    "stop":          ("stop",                          "Stop the music and clear the queue.",         []),
    "seek":          ("seek <time>",                   "Jump to a time, e.g. 90 or 1:30.",            []),
    "nowplaying":    ("nowplaying",                    "Show the current song with controls.",        ["now", "playing", "current"]),
    "volume":        ("volume [0-100]",                "Show or set the volume.",                     ["vol"]),
    "join":          ("join",                          "Join your voice channel.",                    ["connect", "summon"]),
    "leave":         ("leave",                         "Leave the voice channel.",                    ["disconnect", "dc"]),
    "queue":         ("queue [page]",                  "Show the music queue.",                       ["q"]),
    "loop":          ("loop [off|track|queue]",        "Set the loop mode.",                          ["repeat"]),
    "shuffle":       ("shuffle",                       "Shuffle the queue.",                          ["mix"]),
    "removesong":    ("removesong <position>",         "Remove a song from the queue.",               ["rmsong", "qremove"]),
    "clearqueue":    ("clearqueue",                    "Clear the queue.",                            ["qclear", "cq"]),
    "lyrics":        ("lyrics [song]",                 "Show lyrics of the current song or a search.", ["ly"]),
    "livelyrics":    ("livelyrics [off]",              "Synced lyrics that follow the song.",         ["ll", "synclyrics", "karaoke"]),
    "247":           ("247",                           "Toggle 24/7 mode: stay in the voice channel. Needs Manage Server.", ["24/7", "stay"]),
    "musicstats":    ("musicstats",                    "Music stats for this server and the Lavalink node.", ["mstats", "mstat"]),
    "voice":         ("voice <subcommand>",            "Voice moderation: mute, deafen, kick, move, pull, lock, private.", ["vc"]),
    "j2c":           ("j2c <subcommand>",              "Join-to-create personal voice channels.",     ["jointocreate"]),
    "todo":          ("todo <add|list|remove|clear>",  "Your personal to-do list.",                   []),
    "remind":        ("remind <time> <text>",          "Remind yourself later, e.g. 2h30m.",          ["remindme", "reminder"]),
    "reminders":     ("reminders",                     "List your pending reminders.",                ["remindlist", "myreminders"]),
    "remindcancel":  ("remindcancel <id>",             "Cancel one of your reminders.",               ["unremind", "delremind"]),
    "timestamp":     ("timestamp <time>",              "Discord timestamps, e.g. 2h30m or -1d.",      ["ts", "time"]),
    "snowflake":     ("snowflake <id>",                "When a Discord ID was created.",              ["idinfo", "created"]),
    "choose":        ("choose <a | b | c>",            "Pick one option at random.",                  ["pick"]),
    "roll":          ("roll [NdS]",                    "Roll dice, e.g. 2d20.",                       ["dice"]),
    "flip":          ("flip",                          "Flip a coin.",                                ["coinflip", "coin"]),
    "calc":          ("calc <expression>",             "Calculate a maths expression.",               ["calculate", "math"]),
    "steal":         ("steal <emoji...>",              "Copy custom emojis into this server.",        ["addemoji"]),
    "editsnipe":     ("editsnipe",                     "Show the last edited message.",              ["esnipe"]),
    "farewell":      ("farewell <subcommand>",         "Leave messages when members go.",            []),
    "vanity":        ("vanity <setup|config|reset>",   "Give a role for a vanity in the status.",     ["vanityroles"]),
    "rank":          ("rank [member]",                 "Show a rank card with level and XP.",         ["level", "lvl", "xp"]),
    "leaderboard":   ("leaderboard [xp|voice|messages] [page]", "Top members by XP, voice time or messages.", ["lb", "top"]),
    "rewards":       ("rewards",                       "List the level role rewards.",                ["levelrewards"]),
    "streak":        ("streak",                        "Claim your daily streak XP bonus.",           ["dailyxp"]),
    "leveling":      ("leveling <subcommand>",         "Configure leveling (needs Manage Server).",   ["levels", "xpset"]),
    "containerbuilder": ("containerbuilder",           "Premium: build and send a container with a live preview.", ["cbuilder", "buildcontainer", "containers"]),
    "verification":  ("verification <subcommand>",     "Set up button or captcha verification for new members.", ["verifyset", "verifysetup"]),
    "supportsetup":  ("supportsetup confirm [force]",  "Build the whole support server in an empty server (owner/developer only).", ["buildsupport", "serversetup"]),
    "settings":      ("settings",                      "Show all server settings in one panel (Administrator).", ["botsettings", "serversettings"]),
    "language":      ("language [en|hi]",              "Set the bot language for this server.",       ["setlang", "setlanguage"]),
    "embedcolor":    ("embedcolor <#hex|reset>",       "Set the accent color of bot panels.",         ["accentcolor", "setcolor", "setembedcolor"]),
    "botnick":       ("botnick <name|reset>",          "Change the bot's nickname in this server.",   ["setnick", "botnickname"]),
    "commands":      ("commands <disable|enable> <name>", "Disable or enable a command or category server-wide.", ["cmd"]),
    "modlogs":       ("modlogs [#channel]",            "View or set the default log channel.",        ["setmodlogs", "modlog"]),
    "botreset":      ("botreset",                      "Reset all server settings to default.",       ["resetbot", "resetserversettings"]),
    "namestyle":     ("namestyle <set|list|reset>", "Style the bot's display name in this server.", []),
    "botstyle":      ("botstyle <font> <effect> <#hex> [#hex2] [all] | reset [all]", "Owner only: style the bot's name here or in every server.", ["nameplate"]),
    "bulkrole":      ("bulkrole <add|remove> <humans|bots|all|selected> <@roles…> [@members…]", "Give or take up to 5 roles in bulk, with confirmation and logs.", ["bulkroles", "broles", "roleall"]),
    "joindm":        ("joindm <on|off|title|message|test|view|reset>", "Send a private welcome DM to every new member.", ["jdm", "welcomedm"]),
    "lban":          ("lban <setup|enable|disable|mode|config|whitelist|exempt|appeals|pardon> …", "Configure per-server LeftBan protection (Manage Server required).", ["leftban"]),
    "sticky":        ("sticky <set|setembed|remove|list|view|pause|delay|trigger|repost> [channel] …", "Keep a message at the bottom of a channel (needs Manage Messages).", ["stickymessage", "stickymsg", "stickymessages", "stickies"]),
    "poll":          ("poll <question> | <option 1> | <option 2> … [--time 1h] [--multi 3] [--anon]", "Create a button poll with up to 10 options. Only a question = Yes/No poll.", ["createpoll", "quickpoll"]),
    "endpoll":       ("endpoll [message id | reply]",  "Close a poll early.",                         ["closepoll", "pollend"]),
    "gresult":       ("gresult",                       "Choose where giveaway results are posted (same channel / fixed channel / DM).", ["gsettings", "giveawayresult"]),
    "pollresult":    ("pollresult",                    "Choose where poll results are posted (same channel / fixed channel / DM).", ["pollsettings", "pollresults"]),
    "polls":         ("polls",                         "List the polls running in this server.",      ["activepolls", "pollist"]),
    "help":          ("help [command/category]",        "Shows the help menu.",                       ["h", "commands"]),
}

ALIAS_MAP = {}
for cmd_name, (usage, desc, aliases) in CMD_DATA.items():
    for alias in aliases:
        ALIAS_MAP[alias] = cmd_name


def get_cmd_info(name: str):
    name = name.lower()
    if name in CMD_DATA:
        return name, CMD_DATA[name]
    if name in ALIAS_MAP:
        real = ALIAS_MAP[name]
        return real, CMD_DATA[real]
    return None, None


def cmd_usage_view(prefix: str, cmd_name: str) -> ui.LayoutView:
    _, info = get_cmd_info(cmd_name)
    if not info:
        return None

    usage, desc, aliases = info

    container = ui.Container()

    container.add_item(ui.TextDisplay(
        content=f"### {cmd_name}"
    ))
    container.add_item(ui.TextDisplay(
        content="`<..> <required>` | `[..] [optional]`"
    ))
    container.add_item(ui.Separator())

    container.add_item(ui.TextDisplay(
        content=f"`{prefix}{usage}`"
    ))
    container.add_item(ui.Separator(visible=False))

    if aliases:
        alias_str = ", ".join(f"`{a}`" for a in aliases)
        container.add_item(ui.TextDisplay(
            content=f"> **Aliases :** {alias_str}"
        ))

    container.add_item(ui.TextDisplay(
        content=f"> {desc}"
    ))

    view = ui.LayoutView(timeout=None)
    view.add_item(container)
    return view
