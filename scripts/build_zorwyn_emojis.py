"""Generate Zorwyn's monochrome black-theme application emoji pack."""
from __future__ import annotations
import json, re
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont, ImageFilter

ROOT = Path(__file__).resolve().parents[1]
FONT = str(ROOT / "assets" / "fonts" / "fontawesome-webfont.ttf")
OUT = ROOT / "assets" / "emojis"
DEFS = ROOT / "emojis.json"
# Hand-supplied artwork (e.g. the bot logo) that must never be regenerated.
CUSTOM_ASSETS = {"HX_ZORWYN"}
FALLBACKS = {
    "SUCCESS":"✓", "ERROR":"✕", "DENIED":"⊘", "WARNING":"⚠", "LOADING":"◌",
    "ONLINE":"●", "IDLE":"◐", "OFFLINE":"○", "ENABLED":"●", "DISABLED":"○",
    "ARROW":"›", "NEXT":"▶", "PREV":"◀", "FIRST":"|◀", "LAST":"▶|",
    "CROWN":"♛", "STAR":"★", "HEART":"♥", "LOCK":"▣", "UNLOCK":"▢",
    "INFO":"ⓘ", "DOT":"·", "SHIELD":"⬟", "SECURITY":"⬟", "MUSIC":"♪", "PLAY":"▶",
    "PAUSE":"Ⅱ", "STOP":"■", "SKIP":"»", "BACKWARD":"«", "SHUFFLE":"⤨",
    "LOOP":"↻", "TRASH":"⌫", "CLOCK":"◷", "TIMER":"◷", "USER":"◉",
    "MEMBERS":"♙", "ROLE":"♟", "CHANNEL":"▤", "PAGE":"▤", "CODE":"〈〉",
    "SETTINGS":"⚙", "WARNING_ALT":"⚠", "MOBILE":"▯", "LINK":"↗", "GIFT":"◇",
    "GIFTBOX":"◇", "TICKET":"▤", "LEVEL":"↗", "VOICE":"◖", "VOLUME":"◖",
}

# Font Awesome 4.7 glyphs. One icon is generated per unique legacy emoji identity,
# plus each bundled icon definition. Alias keys deliberately share the same asset.
ICONS = {
"SUCCESS":0xf00c,"ERROR":0xf00d,"WARNING":0xf071,"LOADING":0xf110,"ONLINE":0xf111,
"IDLE":0xf042,"OFFLINE":0xf10c,"ENABLED":0xf205,"DISABLED":0xf204,"MODERATOR":0xf21b,
"CHANNEL":0xf27a,"PING":0xf0e7,"PAGE":0xf0f6,"FIRST":0xf048,"PREV":0xf04a,"NEXT":0xf04e,"LAST":0xf051,
"CROWN":0xf005,"SECURITY":0xf132,"AUTOMOD":0xf085,"PARTNERS":0xf0c0,"ZBAT":0xf0e7,"SPONSOR":0xf005,
"SNAP":0xf030,"GIFTBOX":0xf06b,"GREET":0xf2bd,"PROFILE":0xf007,"MODERATION":0xf0e3,"VIP":0xf005,
"REACTIONROLE":0xf0a1,"TICKET":0xf145,"ROLEPLAY":0xf0c0,"GLOBAL":0xf0ac,"PAUSE":0xf04c,"SKIP":0xf04e,
"BACKWARD":0xf04a,"STOP":0xf04d,"LOOP":0xf01e,"SHUFFLE":0xf074,"LYRICS":0xf10d,"TIMER":0xf017,
"AUTHOR":0xf2bd,"LIVE":0xf04b,"YOUTUBE":0xf16a,"TRASH":0xf1f8,"FILTER":0xf0b0,"LOCK":0xf023,
"UNLOCK":0xf09c,"HIDE":0xf070,"UNHIDE":0xf06e,"RENAME":0xf044,"LIMIT":0xf0c2,"MUTE":0xf026,
"UNMUTE":0xf028,"BITRATE":0xf1c0,"KICK":0xf05e,"BAN":0xf05e,"TRANSFER":0xf0ec,"CLAIM":0xf058,
"CODE":0xf121,"TERMINAL":0xf120,"PYTHON":0xf1c9,"DB":0xf1c0,"SETTINGS":0xf013,"LOG":0xf15c,
"MSG":0xf0e0,"EDIT":0xf044,"JOIN":0xf090,"LEAVE":0xf08b,"GIFT":0xf06b,"LINK":0xf0c1,
"IMAGE":0xf03e,"TEST":0xf00c,"COLOR":0xf1fc,"STAR":0xf005,"FONT":0xf031,"EFFECT":0xf0d0,
"PREVIEW":0xf06e,"NAME":0xf2bd,"BACK":0xf060,"CLOSE":0xf00d,"OWNER":0xf005,"DEVELOPER":0xf0e3,
"STAFF":0xf0c0,"PARTNER":0xf0c0,"FRIENDS":0xf118,"EARLY":0xf017,"BUGHUNTER":0xf188,"FAMILY":0xf0c0,
"LEVEL":0xf201,"PLAY":0xf04b,"MUSIC":0xf001,"VOLUME":0xf028,
"MOBILE":0xf10b,"JAVA":0xf1c9,"HONEYPOT":0xf06b,"BIRTHDAY":0xf1fd,"NOTES":0xf15c,"SEARCH":0xf002,"ANALYTICS":0xf080,"ROBOT":0xf0c0,
}

def glyph_for(key: str, fallback: str = "") -> int:
    if key in ICONS: return ICONS[key]
    k = key.upper()
    rules = [
        ("HX_ANTINUKE",0xf132),("HX_AUTOMOD",0xf085),("HX_AUTOROLE",0xf0c0),("HX_AUTOMATION",0xf013),
        ("HX_GIVEAWAY",0xf06b),("HX_GREET",0xf2bd),("HX_LEVEL",0xf201),("HX_LOG",0xf15c),
        ("HX_MODERATION",0xf0e3),("HX_MUSIC",0xf001),("HX_PREMIUM",0xf005),("HX_TICKET",0xf145),
        ("HX_TRACKER",0xf080),("HX_VERIFICATION",0xf00c),("HX_VOICE",0xf130),("HX_BIRTHDAY",0xf1fd),
        ("HX_STICKY",0xf08d),("HX_AI",0xf0eb),("HX_IMAGE",0xf03e),("HX_YOUTUBE",0xf16a),
        ("HX_PREFIX",0xf11c),("HX_COMMAND",0xf121),("HX_MODULE",0xf1b3),("HX_HOME",0xf015),
        ("HX_WARNING",0xf071),("HX_LEFTBAN",0xf05e),("HX_SUGGEST",0xf0eb),("HX_STAR",0xf005),
        ("HX_POLL",0xf080),("HX_INFO",0xf05a),("HX_SERVER",0xf0e8),("HX_QUEST",0xf091),
        ("ACH_",0xf091),("LEVEL",0xf201),("VOICE",0xf130),("MSG",0xf0e0),("SONG",0xf001),
        ("STREAK",0xf024),("PRESTIGE",0xf005),("SWEEP",0xf1f8),("REACT",0xf118),
        ("SHIELD",0xf132),("BAN",0xf05e),("KICK",0xf05e),("LOCK",0xf023),("UNLOCK",0xf09c),
        ("ROLE",0xf0c0),("CHANNEL",0xf27a),("USER",0xf007),("BOT",0xf0c0),("GIFT",0xf06b),
        ("CLOCK",0xf017),("TIME",0xf017),("ARROW",0xf061),("PAGE",0xf0f6),("LINK",0xf0c1),
        ("STAR",0xf005),("HEART",0xf004),("WARN",0xf071),("ERROR",0xf00d),("SUCCESS",0xf00c),
        ("CROWN",0xf005),("MUTE",0xf026),("UNMUTE",0xf028),("PLAY",0xf04b),("PAUSE",0xf04c),
        ("STOP",0xf04d),("SKIP",0xf04e),("SHUFFLE",0xf074),("LOOP",0xf01e),("TRASH",0xf1f8),
        ("SET",0xf013),("CONFIG",0xf013),("INFO",0xf05a),("SUPPORT",0xf1cd),("GLOBAL",0xf0ac),
    ]
    for token, code in rules:
        if token in k: return code
    return 0xf111

def render(name: str, code: int) -> Path:
    size=256
    im=Image.new("RGBA",(size,size),(0,0,0,0))
    # Deep-black disc, subtle graphite rim and restrained silver highlight.
    d=ImageDraw.Draw(im)
    d.ellipse((8,8,248,248),fill=(7,8,10,255),outline=(45,49,56,255),width=5)
    d.ellipse((17,17,239,239),outline=(22,25,30,255),width=2)
    d.arc((25,25,231,231),205,330,fill=(85,91,101,170),width=2)
    font=ImageFont.truetype(FONT,132)
    char=chr(code)
    bbox=d.textbbox((0,0),char,font=font)
    x=(size-(bbox[2]-bbox[0]))/2-bbox[0]
    y=(size-(bbox[3]-bbox[1]))/2-bbox[1]-2
    # restrained white glyph, subtle dark shadow for depth
    d.text((x+2,y+3),char,font=font,fill=(25,28,34,255),stroke_width=1)
    d.text((x,y),char,font=font,fill=(235,238,242,255))
    path=OUT/f"{name}.png"
    im.resize((128,128), Image.Resampling.LANCZOS).save(path,optimize=True)
    return path

def main():
    data=json.loads(DEFS.read_text(encoding="utf-8"))
    assigned={}
    for key,val in data.items():
        if key.startswith("_") or key in CUSTOM_ASSETS: continue
        fallback = FALLBACKS.get(key, val.get("fallback", "▫️") if isinstance(val,dict) else "▫️")
        glyph = glyph_for(key, fallback)
        if glyph not in assigned:
            name="fr_"+re.sub(r"[^a-z0-9_]","_",key.lower())[:27]
            render(name,glyph)
            assigned[glyph]=(f"assets/emojis/{name}.png",name)
        file,name=assigned[glyph]
        data[key]={"file":file,"name":name,"fallback":fallback or "▫️"}
    data["_comment"]="Zorwyn monochrome black-theme emoji registry. All custom emojis are uploaded to this bot application's emoji library; emojis.uploaded.json is a verified runtime cache. Aliases share matching icon assets."
    DEFS.write_text(json.dumps(data,indent=2,ensure_ascii=False)+"\n",encoding="utf-8")
    used={Path(v["file"]).resolve() for k,v in data.items() if not k.startswith("_") and isinstance(v,dict)}
    for old in OUT.glob("*.png"):
        if old.resolve() not in used: old.unlink()
    print(f"Generated {len(assigned)} unique black-theme assets for {len(data)-1} emoji keys.")

if __name__=="__main__": main()
