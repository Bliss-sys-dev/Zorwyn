"""
Music Activity backend - serves the Spotify-style Discord Activity (the page is embedded below, no extra file)
and a small JSON API that controls the existing ZorwynPlayer (cogs/music.py stays untouched).

.env:
  DISCORD_CLIENT_SECRET=...     OAuth2 client secret (Developer Portal -> OAuth2)
  ACTIVITY_PORT=15658           port this web server listens on (hosts like Render set PORT)
"""
from __future__ import annotations

import logging as _logging
import os
import platform
import re
import time

import aiohttp
import discord
import wavelink
from aiohttp import web
from discord.ext import commands

import utils.config  # noqa: F401  (loads .env)
from cogs.music import DEFAULT_SOURCE, MAX_PLAYLIST, ZorwynPlayer, lavalink_online

PORT = int(os.getenv("PORT") or os.getenv("ACTIVITY_PORT", "15658") or 15658)
CLIENT_SECRET = (os.getenv("DISCORD_CLIENT_SECRET") or os.getenv("CLIENT_SECRET") or "").strip()
API = "https://discord.com/api/v10"
LOOPS = ["off", "track", "queue"]


PAGE = r'''<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Music</title>
<style>
:root{--bg:#121212;--card:#181818;--hi:#282828;--fg:#fff;--mut:#b3b3b3;--g:#1db954}
*{box-sizing:border-box;margin:0}
html,body{height:100%;background:var(--bg);color:var(--fg);font:14px system-ui,-apple-system,"Segoe UI",sans-serif}
button,input{font:inherit;color:inherit}
#app{display:grid;grid-template-columns:minmax(300px,1fr) 380px;gap:12px;height:100%;padding:12px}
@media(max-width:760px){#app{grid-template-columns:1fr;grid-template-rows:auto minmax(0,1fr);overflow:auto}}
.card{background:var(--card);border-radius:10px;padding:16px;min-height:0}
#player{display:flex;flex-direction:column;align-items:center;justify-content:center;gap:12px;text-align:center}
#art{width:min(42vh,300px);aspect-ratio:1;border-radius:8px;object-fit:cover;background:var(--hi);box-shadow:0 8px 30px #000a}
#title{font-size:20px;font-weight:700;max-width:100%;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
#author{color:var(--mut)}
#hint{color:#f5a623;font-size:12px;min-height:16px}
.bar{display:flex;align-items:center;gap:8px;width:100%;max-width:420px;color:var(--mut);font-size:12px}
input[type=range]{flex:1;accent-color:var(--g);cursor:pointer}
.row{display:flex;align-items:center;justify-content:center;gap:10px}
.ic{background:none;border:0;font-size:20px;cursor:pointer;opacity:.8;padding:6px;border-radius:50%}
.ic:hover{opacity:1;background:var(--hi)}
.ic.on{color:var(--g);opacity:1}
#pp{width:52px;height:52px;background:#fff;color:#000;opacity:1;font-size:22px}
#vol{max-width:160px}
#side{display:flex;flex-direction:column;gap:10px}
.tabs{display:flex;gap:6px}
.tab{flex:1;padding:8px;border:0;border-radius:20px;background:var(--hi);cursor:pointer;color:var(--mut)}
.tab.on{background:var(--g);color:#000;font-weight:600}
#body{flex:1;overflow:auto;min-height:200px}
.item{display:flex;align-items:center;gap:8px;padding:8px;border-radius:6px;cursor:pointer}
.item:hover{background:var(--hi)}
.item .t{flex:1;min-width:0}
.item .t b,.item .t span{display:block;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.item .t span,.item .d{color:var(--mut);font-size:12px}
.x{background:none;border:0;color:var(--mut);cursor:pointer;font-size:16px}
.x:hover{color:#fff}
#q{width:100%;padding:10px 14px;border-radius:20px;border:0;background:var(--hi);outline:none;margin-bottom:8px}
.ln{padding:5px 0;font-size:17px;color:#777;font-weight:600;transition:.2s}
.ln.on{color:#fff;font-size:20px}
.empty{color:var(--mut);padding:20px;text-align:center}
#toast{position:fixed;left:50%;bottom:18px;transform:translate(-50%,40px);background:#fff;color:#000;padding:8px 16px;border-radius:20px;opacity:0;transition:.25s;pointer-events:none;max-width:90%}
#toast.on{opacity:1;transform:translate(-50%,0)}
</style></head><body>
<div id="app">
 <div id="player" class="card">
  <img id="art" alt="" style="visibility:hidden">
  <div><div id="title">Nothing playing</div><div id="author">Search a song to start</div></div>
  <div id="hint"></div>
  <div class="bar"><span id="cur">0:00</span><input id="seek" type="range" min="0" max="1000" value="0"><span id="dur">0:00</span></div>
  <div class="row">
   <button class="ic" id="shuffle" title="Shuffle">🔀</button>
   <button class="ic" id="stop" title="Stop">⏹️</button>
   <button class="ic" id="pp" title="Play/Pause">▶</button>
   <button class="ic" id="skip" title="Skip">⏭️</button>
   <button class="ic" id="loop" title="Loop">🔁</button>
  </div>
  <div class="bar" id="vol"><span>🔊</span><input id="volr" type="range" min="0" max="100" value="100"><span id="volv">100</span></div>
 </div>
 <div id="side" class="card">
  <div class="tabs"><button class="tab on" data-t="queue">Queue</button><button class="tab" data-t="search">Search</button><button class="tab" data-t="lyrics">Lyrics</button></div>
  <div id="body"></div>
 </div>
</div>
<div id="toast"></div>
<script type="module">
const $=s=>document.querySelector(s), P=p=>'/.proxy'+p;
const h=(t,c,x)=>{const e=document.createElement(t);if(c)e.className=c;if(x!=null)e.textContent=x;return e};
const fmt=ms=>{const s=Math.max(0,Math.floor(ms/1000));return Math.floor(s/60)+':'+String(s%60).padStart(2,'0')};
let token,guild,S=null,at=0,tab='queue',seeking=false,volDrag=false,qKey='',artSrc='',results=null,lyr=null,lyrKey='',lineEls=[],curLn=-1;
function toast(m){const t=$('#toast');t.textContent=m;t.classList.add('on');clearTimeout(toast.t);toast.t=setTimeout(()=>t.classList.remove('on'),3200)}
async function api(path,body){
  const r=await fetch(P(path+(body?'':'?guild='+guild)),{method:body?'POST':'GET',
    headers:{'Authorization':'Bearer '+token,'Content-Type':'application/json'},
    body:body?JSON.stringify({guild,...body}):undefined});
  const j=await r.json().catch(()=>({}));
  if(!r.ok) throw new Error(j.error||'Error '+r.status);
  return j;
}
const act=(action,value)=>api('/api/control',{action,value}).then(poll,e=>toast(e.message));
const pos=()=>{if(!S||!S.track)return 0;const p=S.position+(S.paused?0:performance.now()-at);return S.track.live?p:Math.min(p,S.track.length)};

$('#pp').onclick=()=>act('toggle');$('#skip').onclick=()=>act('skip');$('#stop').onclick=()=>act('stop');
$('#loop').onclick=()=>act('loop');$('#shuffle').onclick=()=>act('shuffle');
const seek=$('#seek'),volr=$('#volr');
seek.oninput=()=>{seeking=true};
seek.onchange=()=>{const t=S&&S.track;seeking=false;if(t&&!t.live)act('seek',Math.floor(seek.value/1000*t.length))};
volr.oninput=()=>{volDrag=true;$('#volv').textContent=volr.value};
volr.onchange=()=>{volDrag=false;act('volume',+volr.value)};
document.querySelectorAll('.tab').forEach(b=>b.onclick=()=>{tab=b.dataset.t;document.querySelectorAll('.tab').forEach(x=>x.classList.toggle('on',x===b));qKey='';lyrKey='';draw()});

function item(tr,i,onclick,onx){
  const e=h('div','item'),t=h('div','t');
  t.append(h('b',null,tr.title),h('span',null,tr.author));
  e.append(t,h('span','d',tr.live?'LIVE':fmt(tr.length)));
  e.onclick=onclick;
  if(onx){const x=h('button','x','✕');x.onclick=ev=>{ev.stopPropagation();onx()};e.append(x)}
  return e;
}
function draw(){
  const b=$('#body');
  if(tab==='queue'){
    const key=JSON.stringify(S?S.queue:[]);if(key===qKey)return;qKey=key;b.replaceChildren();
    if(!S||!S.queue.length){b.append(h('div','empty','Queue is empty'));return}
    S.queue.forEach((t,i)=>b.append(item(t,i,()=>act('jump',i),()=>act('remove',i))));
  }else if(tab==='search'){
    if(b.dataset.mode==='search'&&!results)return;
    if(b.dataset.mode!=='search'){
      b.dataset.mode='search';b.replaceChildren();
      const q=h('input');q.id='q';q.placeholder='Song name or link, press Enter';b.append(q);
      const list=h('div');list.id='res';b.append(list);
      q.onkeydown=async ev=>{if(ev.key!=='Enter'||!q.value.trim())return;
        try{const r=await api('/api/search',{query:q.value});
          if(r.added){toast('Added: '+r.added);q.value='';poll();return}
          list.replaceChildren();
          r.results.forEach((t,i)=>list.append(item(t,i,async()=>{try{const a=await api('/api/play',{index:i});toast('Added: '+a.added);list.replaceChildren();q.value='';poll()}catch(e){toast(e.message)}})));
        }catch(e){toast(e.message)}};
      q.focus();
    }
  }else{
    const t=S&&S.track;const key=t?t.title+'|'+t.uri:'';if(key===lyrKey&&b.dataset.mode==='lyrics')return;
    lyrKey=key;b.dataset.mode='lyrics';b.replaceChildren();lyr=null;lineEls=[];curLn=-1;
    if(!t){b.append(h('div','empty','Nothing playing'));return}
    b.append(h('div','empty','Loading lyrics...'));
    api('/api/lyrics').then(r=>{if(lyrKey!==key||tab!=='lyrics')return;b.replaceChildren();
      if(!r.found){b.append(h('div','empty','No lyrics found'));return}
      if(r.synced){lyr=r.lines;r.lines.forEach(l=>{const d=h('div','ln',l[1]||'♪');lineEls.push(d);b.append(d)})}
      else{const d=h('div','ln on',r.text);d.style.whiteSpace='pre-wrap';b.append(d)}
    }).catch(e=>toast(e.message));
  }
}
function render(){
  const t=S.track;
  $('#title').textContent=t?t.title:'Nothing playing';
  $('#author').textContent=t?t.author:'Search a song to start';
  const src=t&&t.art?P('/api/art?url='+encodeURIComponent(t.art)):'';
  if(src!==artSrc){artSrc=src;const a=$('#art');a.style.visibility=src?'visible':'hidden';if(src)a.src=src}
  $('#pp').textContent=S.paused?'▶':'⏸';
  $('#loop').classList.toggle('on',S.loop!=='off');
  $('#loop').textContent=S.loop==='track'?'🔂':'🔁';
  $('#loop').title='Loop: '+S.loop;
  if(!volDrag){volr.value=S.volume;$('#volv').textContent=S.volume}
  $('#hint').textContent=!S.online?'Music server offline':!S.userInVoice?'Join a voice channel to play music':!S.inVoice&&S.connected?"Join the bot's voice channel to control it":'';
  draw();
}
function tick(){
  const t=S&&S.track;
  if(t){const p=pos();$('#cur').textContent=fmt(p);$('#dur').textContent=t.live?'LIVE':fmt(t.length);
    if(!seeking)seek.value=t.live||!t.length?0:Math.floor(p/t.length*1000);
    if(lyr&&lineEls.length){const q=p+300;let i=-1;for(let k=0;k<lyr.length;k++){if(lyr[k][0]<=q)i=k;else break}
      if(i!==curLn){if(curLn>=0)lineEls[curLn].classList.remove('on');curLn=i;if(i>=0){lineEls[i].classList.add('on');lineEls[i].scrollIntoView({block:'center',behavior:'smooth'})}}}
  }else{$('#cur').textContent='0:00';$('#dur').textContent='0:00';seek.value=0}
}
async function poll(){try{S=await api('/api/state');at=performance.now();render()}catch(e){console.warn(e)}}

(async()=>{
  try{
    const cfg=await (await fetch(P('/api/config'))).json();
    const {DiscordSDK}=await import(P('/cdn/npm/@discord/embedded-app-sdk@1.9.0/+esm'));
    const sdk=new DiscordSDK(cfg.client_id);
    await sdk.ready();
    if(!sdk.guildId){$('#hint').textContent='Open this Activity inside a server voice channel.';return}
    guild=sdk.guildId;
    const {code}=await sdk.commands.authorize({client_id:cfg.client_id,response_type:'code',state:'',prompt:'none',scope:['identify']});
    const r=await fetch(P('/api/token'),{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({code})});
    const j=await r.json();if(!r.ok)throw new Error(j.error||'Login failed');
    token=j.access_token;
    await sdk.commands.authenticate({access_token:token});
    await poll();setInterval(poll,1500);setInterval(tick,250);
  }catch(e){$('#hint').textContent='Error: '+e.message;console.error(e)}
})();
</script></body></html>
'''


TERMINAL_PAGE = r'''<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Zorwyn — System Status</title>
<style>
  :root{
    --bg:#070b09; --panel:#0b110d; --panel2:#0e1511;
    --line:#1b2f22; --fg:#d6ffe2; --dim:#6d9b7f;
    --green:#42f58d; --amber:#ffd166; --red:#ff607c; --blue:#7cc4ff;
  }
  *{box-sizing:border-box}
  html,body{height:100%}
  body{
    margin:0;background:
      radial-gradient(1200px 600px at 50% -10%, rgba(66,245,141,.10), transparent 60%),
      radial-gradient(900px 500px at 90% 110%, rgba(124,196,255,.06), transparent 60%),
      var(--bg);
    color:var(--fg);
    font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,"Liberation Mono",monospace;
    display:flex;align-items:center;justify-content:center;padding:28px 16px;
  }
  .window{width:min(920px,100%);background:var(--panel);border:1px solid var(--line);
    border-radius:14px;overflow:hidden;
    box-shadow:0 30px 90px rgba(0,0,0,.7),0 0 80px rgba(66,245,141,.05)}
  .titlebar{display:flex;align-items:center;gap:10px;padding:11px 14px;
    background:#0a0f0c;border-bottom:1px solid var(--line)}
  .dots{display:flex;gap:7px}
  .dot{width:11px;height:11px;border-radius:50%}
  .d1{background:#ff5f57}.d2{background:#febc2e}.d3{background:#28c840}
  .title{flex:1;text-align:center;color:var(--dim);font-size:12px;
    letter-spacing:.12em;text-transform:uppercase}
  .clock{color:var(--dim);font-size:12px}
  .body{padding:22px 24px 18px;font-size:14px;line-height:1.65}
  .prompt{color:var(--green)}
  .path{color:var(--blue)}
  .cmd{color:#eafff1}
  .muted{color:var(--dim)}
  .ok{color:var(--green)}
  .warn{color:var(--amber)}
  .bad{color:var(--red)}
  .line{white-space:pre-wrap}
  .grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));
    gap:10px;margin:18px 0 6px}
  .card{background:var(--panel2);border:1px solid var(--line);border-radius:9px;
    padding:13px 15px}
  .card .n{font-size:21px;font-weight:700;color:var(--green);letter-spacing:.02em}
  .card .l{margin-top:5px;font-size:10.5px;letter-spacing:.16em;
    text-transform:uppercase;color:var(--dim)}
  table{width:100%;border-collapse:collapse;margin-top:8px}
  td{padding:5px 0;border-bottom:1px dashed rgba(27,47,34,.8);font-size:13px}
  td:first-child{color:var(--dim);width:38%}
  td:last-child{text-align:right;color:#eafff1}
  .sep{color:var(--line);margin:16px 0;overflow:hidden}
  a{color:var(--blue);text-decoration:none}
  a:hover{text-decoration:underline}
  .blink{display:inline-block;width:8px;height:15px;background:var(--green);
    vertical-align:-2px;animation:blink 1.05s step-end infinite;margin-left:3px}
  @keyframes blink{50%{opacity:0}}
  .foot{padding:11px 24px;border-top:1px solid var(--line);background:#0a0f0c;
    display:flex;justify-content:space-between;gap:10px;font-size:11.5px;color:var(--dim)}
  @media (max-width:520px){.body{padding:18px 16px}.foot{padding:10px 16px;flex-direction:column}}
</style>
</head>
<body>
<div class="window">
  <div class="titlebar">
    <div class="dots"><span class="dot d1"></span><span class="dot d2"></span><span class="dot d3"></span></div>
    <div class="title">zorwyn@render:~</div>
    <div class="clock" id="clock">--:--:--</div>
  </div>
  <div class="body">
    <div class="line"><span class="prompt">zorwyn@render</span>:<span class="path">~</span>$ <span class="cmd">./status --live</span></div>
    <div class="line muted" id="stamp">initializing…</div>
    <div class="line" style="margin-top:10px"><span class="ok" id="status">● ONLINE</span><span class="muted" id="identity"> — Zorwyn</span><span class="blink"></span></div>

    <div class="grid">
      <div class="card"><div class="n" id="uptime">—</div><div class="l">Uptime</div></div>
      <div class="card"><div class="n" id="guilds">—</div><div class="l">Servers</div></div>
      <div class="card"><div class="n" id="users">—</div><div class="l">Users</div></div>
      <div class="card"><div class="n" id="latency">—</div><div class="l">Gateway Ping</div></div>
      <div class="card"><div class="n" id="commands">—</div><div class="l">Commands</div></div>
      <div class="card"><div class="n" id="cogs">—</div><div class="l">Modules</div></div>
    </div>

    <div class="sep">────────────────────────────────────────────────────────</div>
    <div class="line"><span class="prompt">$</span> <span class="cmd">cat runtime.json</span></div>
    <table>
      <tr><td>python</td><td id="python">—</td></tr>
      <tr><td>discord.py</td><td id="discordpy">—</td></tr>
      <tr><td>prefix</td><td id="prefix">—</td></tr>
      <tr><td>shards</td><td id="shards">—</td></tr>
      <tr><td>state</td><td id="ready">—</td></tr>
    </table>

    <div class="sep">────────────────────────────────────────────────────────</div>
    <div class="line muted">links → <a id="support" href="#" target="_blank" rel="noopener">support</a> ·
      <a href="/music">music activity</a> · <a href="/api/status">api</a></div>
  </div>
  <div class="foot"><span>© Zorwyn — always on duty</span><span id="foot">refreshes every 10s</span></div>
</div>
<script>
const $=id=>document.getElementById(id);
const pad=n=>String(n).padStart(2,'0');
function fmt(sec){
  sec=Math.max(0,Math.floor(sec));
  const d=Math.floor(sec/86400), h=Math.floor(sec%86400/3600),
        m=Math.floor(sec%3600/60), s=sec%60;
  return (d?d+'d ':'')+pad(h)+':'+pad(m)+':'+pad(s);
}
let base=0, fetched=0;
function renderUptime(){ if(base) $('uptime').textContent=fmt(base+(Date.now()-fetched)/1000); }
async function tick(){
  try{
    const r=await fetch('/api/status',{cache:'no-store'});
    if(!r.ok) throw new Error('HTTP '+r.status);
    const s=await r.json();
    base=s.uptime||0; fetched=Date.now();
    $('identity').textContent=' — '+(s.user||s.name||'Zorwyn');
    $('guilds').textContent=(s.guilds??0).toLocaleString();
    $('users').textContent=(s.users??0).toLocaleString();
    $('latency').textContent=(s.latency??0)+' ms';
    $('commands').textContent=(s.commands??0).toLocaleString();
    $('cogs').textContent=(s.cogs??0);
    $('python').textContent=s.python||'—';
    $('discordpy').textContent=s.discordpy||'—';
    $('prefix').textContent='`'+(s.prefix||'&')+'`';
    $('shards').textContent=s.shards??1;
    $('ready').textContent=s.ready?'operational':'starting';
    $('status').textContent=s.ready?'● ONLINE':'● STARTING';
    $('status').className=s.ready?'ok':'warn';
    $('stamp').textContent='snapshot '+new Date().toISOString()+' · gateway '+(s.latency??0)+'ms';
    $('foot').textContent='last check '+new Date().toLocaleTimeString()+' · auto-refresh 10s';
    const lat=$('latency');
    lat.classList.remove('bad','warn');
    if((s.latency??0)>250) lat.classList.add('bad');
    else if((s.latency??0)>120) lat.classList.add('warn');
    if(s.support){ const a=$('support'); a.href=s.support; }
  }catch(e){
    $('status').textContent='● OFFLINE'; $('status').className='bad';
    $('ready').textContent='unreachable';
    $('stamp').textContent='cannot reach /api/status — '+e.message;
  }
}
function clock(){$('clock').textContent=new Date().toLocaleTimeString([], {hour12:false});}
clock(); setInterval(clock,1000);
tick(); setInterval(tick,10000); setInterval(renderUptime,1000);
</script>
</body></html>
'''


class Fail(Exception):
    """Shown to the user as a toast."""


def api(fn):
    async def wrapper(self, request):
        try:
            return await fn(self, request)
        except Fail as exc:
            return web.json_response({"error": str(exc)}, status=400)
        except web.HTTPException:
            raise
        except Exception as exc:
            print(f"[activity] {fn.__name__} error: {type(exc).__name__}: {exc}")
            return web.json_response({"error": "Server error."}, status=500)
    return wrapper


def user_vc(guild: discord.Guild, uid: int):
    for ch in [*guild.voice_channels, *guild.stage_channels]:
        if uid in ch.voice_states:
            return ch
    return None


class MusicActivity(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.session: aiohttp.ClientSession | None = None
        self.runner: web.AppRunner | None = None
        self.tokens: dict[str, tuple[int, float]] = {}
        self.results: dict[int, list] = {}
        self.art_ok: set[str] = set()

    @property
    def music(self):
        return self.bot.get_cog("Music")

    @commands.command(name="musicactivity")
    @commands.guild_only()
    async def activity_cmd(self, ctx: commands.Context):
        """How to open the music Activity."""
        await ctx.send("\U0001f3b5 **Music Activity**: join a voice channel, click the **rocket icon** "
                       "(Activities / App Launcher) at the bottom of the voice channel, and pick this app.")

    # ---- lifecycle ----
    async def cog_load(self):
        self.session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30))
        app = web.Application()
        app.router.add_get("/", self.index)
        app.router.add_get("/music", self.music_page)
        app.router.add_get("/api/status", self.status)
        app.router.add_get("/health", self.health)
        app.router.add_get("/api/config", self.config)
        app.router.add_post("/api/token", self.token)
        app.router.add_get("/api/state", self.state)
        app.router.add_post("/api/control", self.control)
        app.router.add_post("/api/search", self.search)
        app.router.add_post("/api/play", self.play)
        app.router.add_get("/api/lyrics", self.lyrics)
        app.router.add_get("/api/art", self.art)
        self.runner = web.AppRunner(app)
        await self.runner.setup()
        try:
            await web.TCPSite(self.runner, "0.0.0.0", PORT).start()
            print(f"[activity] listening on :{PORT}")
        except OSError as exc:
            print(f"[activity] cannot listen on :{PORT} ({exc}). Set ACTIVITY_PORT to a free port.")
            await self.runner.cleanup()
            self.runner = None
        if not CLIENT_SECRET:
            _logging.getLogger(__name__).debug(
                "Music Activity OAuth login disabled: no DISCORD_CLIENT_SECRET configured.")

    async def cog_unload(self):
        if self.runner:
            await self.runner.cleanup()
        if self.session:
            await self.session.close()

    # ---- helpers ----
    def _t(self, t: wavelink.Playable) -> dict:
        if t.artwork and t.artwork.startswith("http"):
            if len(self.art_ok) > 2000:
                self.art_ok.clear()
            self.art_ok.add(t.artwork)
        return {"title": t.title, "author": t.author or "Unknown", "length": 0 if t.is_stream else int(t.length or 0),
                "live": bool(t.is_stream), "uri": t.uri,
                "art": t.artwork if (t.artwork or "").startswith("http") else ""}

    async def _user(self, request: web.Request) -> int:
        auth = request.headers.get("Authorization", "")
        token = auth[7:] if auth.startswith("Bearer ") else ""
        if not token:
            raise web.HTTPUnauthorized()
        hit = self.tokens.get(token)
        if hit and hit[1] > time.time():
            return hit[0]
        async with self.session.get(f"{API}/users/@me", headers={"Authorization": f"Bearer {token}"}) as r:
            if r.status != 200:
                raise web.HTTPUnauthorized()
            uid = int((await r.json())["id"])
        if len(self.tokens) > 500:
            self.tokens.clear()
        self.tokens[token] = (uid, time.time() + 300)
        return uid

    async def _ctx(self, request: web.Request, body: dict | None = None):
        uid = await self._user(request)
        try:
            gid = int((body if body is not None else request.query).get("guild"))
        except (TypeError, ValueError):
            raise Fail("Missing server.")
        guild = self.bot.get_guild(gid)
        if not guild:
            raise Fail("I'm not in this server.")
        if guild.get_member(uid) is None:
            try:
                await guild.fetch_member(uid)
            except discord.HTTPException:
                raise Fail("You're not in this server.")
        return guild, uid

    async def _player(self, guild: discord.Guild, uid: int) -> ZorwynPlayer:
        ch = user_vc(guild, uid)
        if ch is None:
            raise Fail("Join a voice channel first.")
        vc = guild.voice_client
        if vc is not None and not isinstance(vc, ZorwynPlayer):
            try:
                await vc.disconnect(force=True)
            except Exception:
                _logging.getLogger(__name__).debug("Ignored error", exc_info=True)
            vc = None
        if vc and vc.channel != ch:
            if vc.playing:
                raise Fail(f"I'm already playing in {vc.channel.name}.")
            await vc.move_to(ch)
        elif not vc:
            if not lavalink_online():
                raise Fail("The music server (Lavalink) is not connected.")
            perms = ch.permissions_for(guild.me)
            if not (perms.connect and perms.speak):
                raise Fail("I need Connect and Speak in that channel.")
            try:
                vc = await ch.connect(cls=ZorwynPlayer, self_deaf=True)
            except Exception as exc:
                raise Fail(f"Couldn't join: {str(exc)[:100]}")
        if self.music:
            self.music._apply_247(vc)
        return vc

    async def _enqueue(self, guild, uid, tracks):
        player = await self._player(guild, uid)
        for t in tracks:
            t.extras = {"requester": uid}
        async with player.lock:
            busy = player.playing
            player.queue.put(tracks)
            if not busy:
                first = player.queue.get()
                try:
                    await player.play(first, volume=player.vol_target)
                except Exception as exc:
                    raise Fail(f"Couldn't start playback: {str(exc)[:120]}")

    # ---- routes ----
    async def index(self, request):
        # Discord opens the Activity inside an iframe with these query params;
        # normal browser visits get the terminal status page instead.
        if any(k in request.query for k in ("frame_id", "instance_id", "launch_id", "platform")):
            return await self.music_page(request)
        return web.Response(text=TERMINAL_PAGE, content_type="text/html",
                            headers={"Cache-Control": "no-cache"})

    async def music_page(self, request):
        return web.Response(text=PAGE, content_type="text/html", headers={"Cache-Control": "no-cache"})

    async def health(self, request):
        return web.Response(text="ok", headers={"Cache-Control": "no-store"})

    async def status(self, request):
        bot = self.bot
        user = bot.user
        uptime = max(0, int(time.time() - getattr(bot, "start_time", time.time())))
        return web.json_response({
            "ready": bot.is_ready(),
            "name": getattr(bot, "BOT_NAME", "Zorwyn"),
            "user": str(user) if user else None,
            "id": str(user.id) if user else None,
            "uptime": uptime,
            "guilds": len(bot.guilds),
            "users": sum(g.member_count or 0 for g in bot.guilds),
            "latency": round(bot.latency * 1000),
            "commands": len(set(bot.commands)),
            "cogs": len(bot.cogs),
            "python": platform.python_version(),
            "discordpy": discord.__version__,
            "prefix": getattr(bot, "DEFAULT_PREFIX", "&"),
            "shards": bot.shard_count or 1,
            "support": getattr(bot, "SUPPORT_SERVER", ""),
        }, headers={"Cache-Control": "no-store"})

    async def config(self, request):
        return web.json_response({"client_id": str(self.bot.application_id or self.bot.user.id)})

    async def token(self, request):
        if not CLIENT_SECRET:
            return web.json_response(
                {"error": "Music Activity login is not configured on this server."},
                status=503,
            )
        body = await request.json()
        data = {"client_id": str(self.bot.application_id or self.bot.user.id), "client_secret": CLIENT_SECRET,
                "grant_type": "authorization_code", "code": str(body.get("code", ""))}
        async with self.session.post(f"{API}/oauth2/token", data=data) as r:
            res = await r.json()
            if r.status != 200 or "access_token" not in res:
                print(f"[activity] token exchange failed: {res}")
                return web.json_response({"error": "Login failed (check DISCORD_CLIENT_SECRET)."}, status=400)
        return web.json_response({"access_token": res["access_token"]})

    @api
    async def state(self, request):
        guild, uid = await self._ctx(request)
        vc = guild.voice_client
        player = vc if isinstance(vc, ZorwynPlayer) and vc.connected else None
        uch = user_vc(guild, uid)
        out = {"online": lavalink_online(), "connected": bool(player), "userInVoice": bool(uch),
               "inVoice": bool(player and uch == player.channel), "track": None, "queue": [],
               "position": 0, "paused": False, "loop": "off", "volume": 100}
        if player:
            out.update(paused=bool(player.paused), loop=player.loop_name, volume=player.vol_target,
                       position=int(player.position or 0),
                       queue=[self._t(t) for t in list(player.queue)[:50]])
            if player.current:
                out["track"] = self._t(player.current)
        return web.json_response(out)

    @api
    async def control(self, request):
        body = await request.json()
        guild, uid = await self._ctx(request, body)
        player = guild.voice_client
        if not isinstance(player, ZorwynPlayer) or not player.connected:
            raise Fail("I'm not in a voice channel. Search a song to start.")
        if user_vc(guild, uid) != player.channel:
            raise Fail("Join my voice channel to use the controls.")
        act, val = body.get("action"), body.get("value")
        if act == "toggle":
            await player.pause(not player.paused)
        elif act == "skip":
            await player.skip(force=True)
        elif act == "stop":
            if self.music:
                await self.music.stop_player(guild)
        elif act == "loop":
            player.set_loop(LOOPS[(LOOPS.index(player.loop_name) + 1) % 3])
        elif act == "shuffle":
            if len(player.queue) < 2:
                raise Fail("Need at least 2 queued songs.")
            player.queue.shuffle()
        elif act == "volume":
            v = max(0, min(100, int(val)))
            player.vol_target = v
            await player.set_volume(v)
        elif act == "seek":
            cur = player.current
            if not cur or cur.is_stream or not cur.is_seekable:
                raise Fail("This track can't be seeked.")
            await player.seek(max(0, min(int(val), int(cur.length) - 1000)))
        elif act == "jump":
            pos = int(val) + 1
            if not 1 <= pos <= len(player.queue):
                raise Fail("Queue changed, try again.")
            for _ in range(pos - 1):
                player.queue.delete(0)
            await player.skip(force=True)
        elif act == "remove":
            i = int(val)
            if not 0 <= i < len(player.queue):
                raise Fail("Queue changed, try again.")
            player.queue.delete(i)
        else:
            raise Fail("Unknown action.")
        return web.json_response({"ok": True})

    @api
    async def search(self, request):
        body = await request.json()
        guild, uid = await self._ctx(request, body)
        query = str(body.get("query", "")).strip().strip("<>")[:200]
        if not query:
            raise Fail("Type a song name or link.")
        if not lavalink_online():
            raise Fail("The music server (Lavalink) is not connected.")
        is_link = query.startswith(("http://", "https://"))
        prefixed = bool(re.match(r"^\w+search:", query))
        try:
            result = await wavelink.Playable.search(query, source=None if (is_link or prefixed) else DEFAULT_SOURCE)
        except Exception as exc:
            raise Fail(f"Couldn't load that: {str(getattr(exc, 'error', None) or exc)[:150]}")
        if not result:
            raise Fail("Nothing found.")
        if isinstance(result, wavelink.Playlist):
            tracks = list(result.tracks)[:MAX_PLAYLIST]
            label = f"{len(tracks)} tracks from {result.name}"
        elif is_link or prefixed:
            tracks = [result[0]]
            label = tracks[0].title
        else:
            items = list(result)[:8]
            self.results[uid] = items
            return web.json_response({"results": [self._t(t) for t in items]})
        await self._enqueue(guild, uid, tracks)
        return web.json_response({"added": label})

    @api
    async def play(self, request):
        body = await request.json()
        guild, uid = await self._ctx(request, body)
        items = self.results.get(uid) or []
        try:
            track = items[int(body.get("index"))]
        except (TypeError, ValueError, IndexError):
            raise Fail("Search again, that result expired.")
        await self._enqueue(guild, uid, [track])
        return web.json_response({"added": track.title})

    @api
    async def lyrics(self, request):
        guild, uid = await self._ctx(request)
        player = guild.voice_client
        if not isinstance(player, ZorwynPlayer) or not player.current or not self.music:
            return web.json_response({"found": False})
        found = await self.music.lyrics_for(player, player.current)
        if not found:
            return web.json_response({"found": False})
        synced = bool(found.synced)
        return web.json_response({"found": True, "synced": synced, "text": found.text(),
                                  "lines": [[int(a), str(b)] for a, b in found.lines] if synced else []})

    async def art(self, request):
        url = request.query.get("url", "")
        if url not in self.art_ok:
            raise web.HTTPNotFound()
        try:
            async with self.session.get(url, timeout=aiohttp.ClientTimeout(total=10)) as r:
                if r.status != 200 or not r.content_type.startswith("image/") or (r.content_length or 0) > 3_000_000:
                    raise web.HTTPNotFound()
                body = await r.read()
                ctype = r.content_type
        except aiohttp.ClientError:
            raise web.HTTPNotFound()
        return web.Response(body=body, content_type=ctype, headers={"Cache-Control": "max-age=3600"})


async def setup(bot: commands.Bot):
    await bot.add_cog(MusicActivity(bot))
