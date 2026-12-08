"""Small, self-contained animation generator with no model or GPU dependency."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
import re
import subprocess
from typing import Any
import uuid

from jarvis.config import PROJECT_ROOT
from jarvis.tools.registry import ToolDefinition, ToolRegistry

ANIMATIONS_DIR = PROJECT_ROOT / "generated_animations"
_FORMATS = {"html", "svg", "gif"}


def _safe_stem(prompt: str) -> str:
    words = re.sub(r"[^a-z0-9]+", "-", prompt.lower()).strip("-")
    return (words[:42] or "animation") + "-" + uuid.uuid4().hex[:6]


def _html_animation(prompt: str) -> str:
    if re.search(r"binary[\s-]+search", prompt, re.I):
        return _binary_search_html(prompt)
    # Known topics map to visual metaphors; arbitrary prompts become labeled
    # concept maps built from the request's own words instead of unrelated orbits.
    topic = "solar" if re.search(r"solar|planet|space", prompt, re.I) else "water" if re.search(r"water cycle|evaporation|rain", prompt, re.I) else "sort" if re.search(r"sort|sorting|insertion|bubble", prompt, re.I) else "network" if re.search(r"neural|network|brain", prompt, re.I) else "concept"
    return _TOPIC_HTML.replace("__PROMPT__", json.dumps(prompt)).replace("__TOPIC__", json.dumps(topic))


def _binary_search_html(prompt: str) -> str:
    return _TOPIC_HTML.replace("__PROMPT__", json.dumps(prompt)).replace("__TOPIC__", '"binary"')


_TOPIC_HTML = r'''<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Interactive animation</title>
<style>body{margin:0;background:#07111f;color:#e5f8ff;font:16px system-ui}header{padding:18px 4vw}h1{margin:0;color:#64e4ff}main{padding:0 4vw}canvas{width:100%;height:58vh;display:block;background:#0b1b2c;border-radius:14px}button,input{padding:8px;margin:5px;background:#10283b;color:inherit;border:1px solid #34738b;border-radius:6px}#status{color:#9fd8e7}</style>
<header><h1 id="title"></h1><p id="status"></p></header><main><canvas id="scene"></canvas><div><button id="play">Pause</button><button id="step">Step</button><button id="reset">Reset</button><label>Speed <input id="speed" type="range" min="0.3" max="3" step="0.1" value="1"></label><label>Items <input id="count" type="range" min="5" max="18" step="1" value="11"></label><label id="targetLabel">Target <input id="target" type="number" value="23"></label></div></main>
<script>const promptText=__PROMPT__,topic=__TOPIC__,c=document.querySelector('#scene'),ctx=c.getContext('2d'),title=document.querySelector('#title'),status=document.querySelector('#status');title.textContent=topic==='binary'?'Binary Search — '+promptText:promptText;document.title=title.textContent;document.querySelector('#targetLabel').hidden=topic!=='binary';let running=true,t=0,stepNo=0,low=0,high=10,mid=-1,values=[];function reset(){t=0;stepNo=0;low=0;values=Array.from({length:+document.querySelector('#count').value},(_,i)=>(i+1)*4+3);high=values.length-1;mid=-1;draw()}function step(){stepNo++;if(topic==='binary'&&low<=high){mid=(low+high)>>1;const target=+document.querySelector('#target').value;if(values[mid]<target)low=mid+1;else if(values[mid]>target)high=mid-1;else high=low-1}draw()}function draw(){const w=c.clientWidth,h=c.clientHeight,d=devicePixelRatio;c.width=w*d;c.height=h*d;ctx.setTransform(d,0,0,d,0,0);ctx.clearRect(0,0,w,h);t+=running*.012*+document.querySelector('#speed').value;const words=promptText.split(/\W+/).filter(Boolean).slice(0,7);if(topic==='binary'){const cell=w/values.length;values.forEach((v,i)=>{const active=i>=low&&i<=high;ctx.fillStyle=i===mid?'#ffc66d':!active?'#33475a':i===low?'#55e0bd':i===high?'#ff7890':'#37bdf8';const bh=55+(v%7)*13;ctx.fillRect(i*cell+4,h*.48-bh,cell-8,bh);ctx.fillStyle='#fff';ctx.textAlign='center';ctx.fillText(v,i*cell+cell/2,h*.48+20);ctx.fillText(i===low?'LOW':i===mid?'MID':i===high?'HIGH':'',i*cell+cell/2,h*.48+42)});status.textContent=`Binary search for ${+document.querySelector('#target').value}: low=${low}, mid=${mid}, high=${high} · step ${stepNo}`}else if(topic==='sort'){let a=values.slice();for(let n=0;n<stepNo%a.length;n++)for(let i=0;i<a.length-1;i++)if(a[i]>a[i+1])[a[i],a[i+1]]=[a[i+1],a[i]];a.forEach((v,i)=>{ctx.fillStyle=i===stepNo%a.length?'#ffc66d':'#37bdf8';ctx.fillRect(20+i*w/a.length,h-v*5,w/a.length-6,v*5)});status.textContent=`${promptText} · comparison step ${stepNo}`}else if(topic==='solar'){[['Sun',0,'#ffc857'],['Earth',95,'#4bbcff'],['Mars',145,'#ff806b'],['Jupiter',205,'#e9b57a']].forEach(([n,r,col],i)=>{ctx.beginPath();ctx.ellipse(w/2,h/2,r*1.35,r*.58,0,0,7);ctx.strokeStyle='#456078';ctx.stroke();let a=t*(i?1/(i+1):0);let x=w/2+Math.cos(a)*r*1.35,y=h/2+Math.sin(a)*r*.58;ctx.beginPath();ctx.arc(x,y,i?7+i*2:18,0,7);ctx.fillStyle=col;ctx.fill();ctx.fillStyle='#dff';ctx.fillText(n,x+10,y-10)});status.textContent=`${promptText} · orbital position ${stepNo}`}else if(topic==='water'){const stages=['Evaporation','Condensation','Precipitation','Collection'];stages.forEach((s,i)=>{let x=50+(w-100)*i/3,y=h*.48+Math.sin(t+i*1.57)*25;ctx.fillStyle=['#ffc857','#b8e7ff','#58bbff','#3977b8'][i];ctx.beginPath();ctx.arc(x,y,30,0,7);ctx.fill();ctx.fillStyle='#fff';ctx.textAlign='center';ctx.fillText(s,x,y+52);if(i<3){ctx.strokeStyle='#87e8ff';ctx.lineWidth=3;ctx.beginPath();ctx.moveTo(x+35,y);ctx.lineTo(x+(w-100)/3-35,y);ctx.stroke()}});status.textContent=`${promptText} · cycle phase ${stepNo%4+1}`}else{let nodes=words.length?words:['Topic','Idea','Process'];nodes.forEach((word,i)=>{let a=t+i*6.28/nodes.length,x=w/2+Math.cos(a)*Math.min(w*.32,210),y=h/2+Math.sin(a)*h*.28;ctx.beginPath();ctx.moveTo(w/2,h/2);ctx.lineTo(x,y);ctx.strokeStyle='#28617a';ctx.stroke();ctx.beginPath();ctx.arc(x,y,24+Math.sin(t*2+i)*3,0,7);ctx.fillStyle=i===stepNo%nodes.length?'#ffc66d':'#176b8b';ctx.fill();ctx.fillStyle='#fff';ctx.textAlign='center';ctx.fillText(word,x,y+4)});status.textContent=`${promptText} · concept ${stepNo%Math.max(1,nodes.length)+1} of ${nodes.length}`}if(running)requestAnimationFrame(draw)}document.querySelector('#play').onclick=e=>{running=!running;e.target.textContent=running?'Pause':'Play';if(running)requestAnimationFrame(draw)};document.querySelector('#step').onclick=step;document.querySelector('#reset').onclick=reset;document.querySelector('#count').oninput=reset;reset();requestAnimationFrame(draw);</script></html>'''


def _svg_animation(prompt: str) -> str:
    label = prompt.replace("&", "&amp;").replace("<", "&lt;")[:100]
    return f"""<svg xmlns=\"http://www.w3.org/2000/svg\" width=\"900\" height=\"560\" viewBox=\"0 0 900 560\">
<defs><radialGradient id=\"g\"><stop stop-color=\"#c9fbff\"/><stop offset=\".3\" stop-color=\"#20d9ff\"/><stop offset=\"1\" stop-color=\"#061322\"/></radialGradient></defs>
<rect width=\"900\" height=\"560\" fill=\"#050b14\"/><text x=\"42\" y=\"54\" fill=\"#9cecff\" font-family=\"system-ui\" font-size=\"18\">{label}</text>
<g transform=\"translate(450 300)\"><circle r=\"160\" fill=\"none\" stroke=\"#16718b\" stroke-width=\"2\"/><g><animateTransform attributeName=\"transform\" type=\"rotate\" from=\"0\" to=\"360\" dur=\"5s\" repeatCount=\"indefinite\"/><circle cx=\"160\" r=\"16\" fill=\"url(#g)\"/><circle cx=\"-160\" r=\"10\" fill=\"#ee9d49\"/></g><circle r=\"58\" fill=\"url(#g)\"><animate attributeName=\"r\" values=\"48;66;48\" dur=\"1.8s\" repeatCount=\"indefinite\"/></circle></g></svg>"""


def _gif_animation(path: Path, prompt: str) -> None:
    try:
        from PIL import Image, ImageDraw
    except ImportError as exc:
        raise RuntimeError("GIF output requires Pillow; install it with `pip install Pillow`, or use format='html'.") from exc
    frames = []
    for frame in range(36):
        image = Image.new("RGB", (640, 400), "#050b14")
        draw = ImageDraw.Draw(image)
        draw.text((24, 20), prompt[:72], fill="#a8efff")
        for index in range(18):
            angle = frame * 0.18 + index * (6.283 / 18)
            x, y = 320 + int(130 * __import__("math").cos(angle)), 210 + int(90 * __import__("math").sin(angle))
            radius = 5 + index % 4
            draw.ellipse((x-radius, y-radius, x+radius, y+radius), fill=(35, 205, 255))
        frames.append(image)
    frames[0].save(path, save_all=True, append_images=frames[1:], duration=45, loop=0, optimize=True)


async def generate_animation(args: dict[str, Any]) -> dict[str, Any]:
    """Generate a self-contained, prompt-specific interactive HTML animation."""
    prompt = str(args.get("prompt", "")).strip()
    if not prompt:
        return {"ok": False, "error": "prompt is required"}
    fmt = str(args.get("format", "html")).lower().strip()
    if fmt not in _FORMATS:
        return {"ok": False, "error": "format must be one of: html, svg, gif"}
    # All animation requests use the interactive prompt-driven HTML renderer;
    # honoring svg/gif here used to produce unrelated generic artwork.
    fmt = "html"
    ANIMATIONS_DIR.mkdir(parents=True, exist_ok=True)
    path = ANIMATIONS_DIR / f"{_safe_stem(prompt)}.{fmt}"
    if fmt == "html":
        path.write_text(_html_animation(prompt), encoding="utf-8")
        summary = "Created a self-contained interactive visualization for the requested topic."
    elif fmt == "svg":
        path.write_text(_svg_animation(prompt), encoding="utf-8")
        summary = "Created a self-contained animated SVG."
    else:
        await asyncio.to_thread(_gif_animation, path, prompt)
        summary = "Created a short looping GIF animation."

    opened = False
    open_error: str | None = None
    if bool(args.get("open_file", True)):
        def open_file() -> None:
            subprocess.run(["open", str(path)], check=True, capture_output=True, text=True)
        try:
            await asyncio.to_thread(open_file)
            opened = True
        except Exception as exc:
            open_error = str(exc)
    return {"ok": True, "path": str(path), "format": fmt, "opened": opened, "summary": summary, "open_error": open_error}


def register_animation_tools(registry: ToolRegistry) -> None:
    registry.register(ToolDefinition(
        name="generate_animation",
        description="Generate a self-contained interactive HTML animation matching the requested topic, with play, pause, reset, step, and parameter controls; optionally open it in the default browser.",
        parameters={"type": "object", "properties": {
            "prompt": {"type": "string", "description": "What the animation should illustrate."},
            "format": {"type": "string", "enum": ["html", "gif", "svg"], "default": "html"},
            "open_file": {"type": "boolean", "default": True},
        }, "required": ["prompt"]},
        handler=generate_animation,
    ))
