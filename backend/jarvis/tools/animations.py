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
    if re.search(r"binary\s+search", prompt, re.I):
        return _binary_search_html()
    prompt_json = json.dumps(prompt)
    return f"""<!doctype html>
<html lang=\"en\"><meta charset=\"utf-8\"><meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">
<title>J.A.R.V.I.S. animation</title>
<style>html,body{{margin:0;height:100%;background:#050b14;color:#dff8ff;font:15px -apple-system,BlinkMacSystemFont,sans-serif}} canvas{{display:block;width:100%;height:100%}} #label{{position:fixed;top:22px;left:26px;letter-spacing:.1em;text-transform:uppercase;font-size:12px;color:#7fe7ff}} #hint{{position:fixed;bottom:20px;left:26px;color:#94a9bc}}</style>
<body><canvas id=\"c\"></canvas><div id=\"label\"></div><div id=\"hint\">Interactive particle field · move the pointer</div>
<script>
const prompt={prompt_json}, canvas=document.querySelector('#c'), ctx=canvas.getContext('2d'), label=document.querySelector('#label'); label.textContent=prompt;
let w,h,mouse={{x:-999,y:-999}}, particles=[]; function resize(){{w=canvas.width=innerWidth*devicePixelRatio;h=canvas.height=innerHeight*devicePixelRatio;ctx.setTransform(devicePixelRatio,0,0,devicePixelRatio,0,0);particles=Array.from({{length:72}},(_,i)=>({{x:Math.random()*innerWidth,y:Math.random()*innerHeight,vx:(Math.random()-.5)*.8,vy:(Math.random()-.5)*.8,r:1+Math.random()*2,h:i*7}}));}} addEventListener('resize',resize); addEventListener('pointermove',e=>mouse={{x:e.clientX,y:e.clientY}}); resize();
function frame(t){{ctx.fillStyle='rgba(5,11,20,.22)';ctx.fillRect(0,0,innerWidth,innerHeight); for(const p of particles){{const dx=mouse.x-p.x,dy=mouse.y-p.y,d=Math.hypot(dx,dy)||1;if(d<170){{p.vx-=dx/d*.018;p.vy-=dy/d*.018}}p.x=(p.x+p.vx+innerWidth)%innerWidth;p.y=(p.y+p.vy+innerHeight)%innerHeight;p.vx*=.992;p.vy*=.992;ctx.fillStyle=`hsla(${{190+p.h%80}},95%,72%,.9)`;ctx.beginPath();ctx.arc(p.x,p.y,p.r,0,Math.PI*2);ctx.fill();for(const q of particles){{let dd=Math.hypot(p.x-q.x,p.y-q.y);if(dd<95){{ctx.strokeStyle=`rgba(80,210,255,${{.16*(1-dd/95)}})`;ctx.beginPath();ctx.moveTo(p.x,p.y);ctx.lineTo(q.x,q.y);ctx.stroke();}}}}}}requestAnimationFrame(frame)}}requestAnimationFrame(frame);
</script></body></html>"""


def _binary_search_html() -> str:
    return '''<!doctype html><meta charset="utf-8"><title>Binary Search</title><style>body{background:#07111f;color:#dff8ff;font:16px system-ui;margin:2rem}canvas{width:100%;height:300px}button,input{padding:.5rem;margin:.3rem}pre{background:#101f30;padding:1rem}</style><h1>Binary search</h1><label>Target <input id="target" type="number" value="23"></label><button onclick="step()">Step</button><button onclick="play()">Play</button><button onclick="reset()">Reset</button><p id="status"></p><canvas id="c"></canvas><h2>Python</h2><pre>def binary_search(a, target):\n    low, high = 0, len(a)-1\n    while low &lt;= high:\n        mid = (low+high)//2\n        if a[mid] == target: return mid\n        if a[mid] &lt; target: low = mid+1\n        else: high = mid-1</pre><script>const array=[3,7,11,15,19,23,27,31,35,39,43];let low,high,mid;function reset(){low=0;high=array.length-1;mid=-1;draw()}function draw(){const c=document.querySelector('canvas'),x=c.getContext('2d');c.width=c.clientWidth*devicePixelRatio;c.height=300*devicePixelRatio;x.scale(devicePixelRatio,devicePixelRatio);const w=c.clientWidth/array.length;array.forEach((v,i)=>{x.fillStyle=i===mid?'#ffbf69':i===low?'#50e3c2':i===high?'#ff6688':'#37bdf8';const h=v*5;x.fillRect(i*w+5,250-h,w-10,h);x.fillStyle='white';x.fillText(v,i*w+8,270)});document.querySelector('#status').textContent=`low=${low} mid=${mid} high=${high}`}function step(){if(low>high)return;mid=(low+high)>>1;const target=+document.querySelector('#target').value;if(array[mid]===target||array[mid]<target&&low===mid||array[mid]>target&&high===mid){draw();return}if(array[mid]<target)low=mid+1;else high=mid-1;draw()}function play(){if(low<=high){step();setTimeout(play,700)}}reset()</script>'''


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
    """Generate a browser-ready interactive animation, or a compact SVG/GIF."""
    prompt = str(args.get("prompt", "")).strip()
    if not prompt:
        return {"ok": False, "error": "prompt is required"}
    fmt = str(args.get("format", "html")).lower().strip()
    if fmt not in _FORMATS:
        return {"ok": False, "error": "format must be one of: html, svg, gif"}
    ANIMATIONS_DIR.mkdir(parents=True, exist_ok=True)
    path = ANIMATIONS_DIR / f"{_safe_stem(prompt)}.{fmt}"
    if fmt == "html":
        path.write_text(_html_animation(prompt), encoding="utf-8")
        summary = "Created an interactive HTML5 particle animation."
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
        description="Generate a self-contained interactive HTML animation, animated SVG, or lightweight GIF and optionally open it in the default browser.",
        parameters={"type": "object", "properties": {
            "prompt": {"type": "string", "description": "What the animation should illustrate."},
            "format": {"type": "string", "enum": ["html", "gif", "svg"], "default": "html"},
            "open_file": {"type": "boolean", "default": True},
        }, "required": ["prompt"]},
        handler=generate_animation,
    ))
