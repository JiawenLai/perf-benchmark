"""Standalone benchmark portal shared by the Flask and aiohttp services."""

from html import escape
from http.client import HTTPConnection, HTTPException, HTTPSConnection
import os
import re
from string import Template
from urllib.parse import urlsplit


_PORTS = {"perf-benchmark": 8088, "eval-benchmark": 5001}
_SERVICE_HEADER = "X-Benchmark-Service"
_PROBE_PATH = "/benchmarks/health"
_PROBE_TIMEOUT = 1.5
_FONTS = {
    "familjen-grotesk": ("Familjen Grotesk", "400 700"),
    "ibm-plex-sans": ("IBM Plex Sans", "100 700"),
    "jetbrains-mono": ("JetBrains Mono", "100 800"),
}


def _url(value, key):
    try:
        parsed = urlsplit(value)
        valid = (
            parsed.scheme in {"http", "https"}
            and parsed.hostname
            and not parsed.username and not parsed.password
            and "@" not in parsed.netloc
            and (parsed.port is None or parsed.port > 0)
            and not re.search(r"[?#\s\\\x00-\x1f\x7f]", value)
        )
    except ValueError:
        valid = False
    if not valid:
        raise ValueError(f"{key} must be an HTTP(S) base URL without credentials, query or fragment")
    return value.rstrip("/") + "/"


def _peer_ready(url, service):
    endpoint = urlsplit(url)
    connection_type = HTTPSConnection if endpoint.scheme == "https" else HTTPConnection
    connection = connection_type(endpoint.hostname, endpoint.port, timeout=_PROBE_TIMEOUT)
    try:
        connection.request("HEAD", endpoint.path.rstrip("/") + _PROBE_PATH)
        with connection.getresponse() as response:
            return response.status == 204 and response.getheader(_SERVICE_HEADER) == service
    except (OSError, HTTPException):
        return False
    finally:
        connection.close()


def _browser_home(scheme, host, port):
    if scheme not in {"http", "https"} or not re.fullmatch(r"[a-zA-Z0-9.\[\]:-]+", host):
        return None
    try:
        parsed = urlsplit("//" + host)
        hostname = parsed.hostname
        if parsed.port == 0:
            return None
    except ValueError:
        return None
    if not hostname:
        return None
    address = f"[{hostname}]" if ":" in hostname else hostname
    return f"{scheme}://{address}:{port}/"


class BenchmarkHub:
    services = tuple(_PORTS)
    font_names = tuple(_FONTS)

    def __init__(self, service):
        self.service = service
        self.peer = next(name for name in self.services if name != service)
        prefix = self.peer.replace("-", "_").upper()
        internal_key = f"{prefix}_INTERNAL_URL"
        public_key = f"{prefix}_PUBLIC_URL"
        internal = os.getenv(internal_key) or f"http://127.0.0.1:{_PORTS[self.peer]}"
        public = os.getenv(public_key)
        self.internal_url = _url(internal, internal_key)
        self.public_url = _url(public, public_key) if public else None

    def destination(self, service, *, home, scheme, host, own_ready):
        if service == self.service:
            return home if own_ready else None
        if service != self.peer or not _peer_ready(self.internal_url, self.peer):
            return None
        return self.public_url or _browser_home(scheme, host, _PORTS[self.peer])

    def render(self, base="/benchmarks", unavailable=None, *, font_urls=None, landscape_url=None):
        base = escape(base, quote=True)
        if unavailable in self.services:
            notice = (
                f'<p class="error-code">HTTP 404</p>'
                f'<h1>{unavailable} 暂不可用</h1>'
                f'<p>请检查 {unavailable} 服务是否启动。</p>'
                f'<div class="error-actions"><a class="key {unavailable}" '
                f'href="{base}/open/{unavailable}">重试</a>'
                f'<a href="{base}">返回总首页</a></div>'
            )
            return _PAGE.substitute(title=f"{unavailable} 暂不可用", base=base, content=notice)
        if unavailable is not None:
            content = f'<h1>找不到评测服务</h1><p><a href="{base}">返回总首页</a></p>'
            return _PAGE.substitute(title="找不到评测服务", base=base, content=content)
        font_styles = []
        for name, url in (font_urls or {}).items():
            if name in _FONTS and re.fullmatch(r"/(?!/)[A-Za-z0-9_/%.-]+\.woff2", url):
                face, weights = _FONTS[name]
                font_styles.append(
                    f'@font-face {{ font-family: "{face}"; src: url("{url}") format("woff2"); '
                    f'font-weight: {weights}; font-display: swap; }}'
                )
        landscape = bool(landscape_url and re.fullmatch(r"/(?!/)[A-Za-z0-9_/%.-]+\.js", landscape_url))
        return _PORTAL.substitute(
            base=base,
            styles=_STYLES,
            fonts="\n".join(font_styles),
            landscape_class=" offer--valley" if landscape else "",
            landscape_layers=_LANDSCAPE if landscape else "",
            landscape_script=f'<script src="{landscape_url}" defer></script>' if landscape else "",
        )


_LANDSCAPE = """
    <div class="valley" aria-hidden="true">
        <canvas data-valley-terrain></canvas>
        <canvas data-valley-weather></canvas>
    </div>
"""

_PORTAL = Template("""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="description" content="测试推理服务的延迟与吞吐量，或在基准任务上评估 Agent。">
<title>Benchmark 总首页</title>
<style>
$styles
$fonts
</style>
$landscape_script
</head>
<body>
<header class="masthead">
    <div class="frame"><span class="brand">Benchmark</span></div>
</header>
<main class="offer$landscape_class">
$landscape_layers
    <div class="frame offer-heading">
        <h1>选择测试工作台</h1>
    </div>
    <div class="frame launcher" aria-label="选择测试类型">
    <section class="workspace perf" aria-labelledby="perf-title">
        <h2 id="perf-title">推理性能测试</h2>
        <p>向推理服务发送测试请求，查看响应延迟与吞吐量。</p>
        <a class="key" href="$base/open/perf-benchmark">
            perf-benchmark
            <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor"
                 stroke-width="1.7" aria-hidden="true"><path d="M4 12h15m-6-6 6 6-6 6"/></svg>
        </a>
    </section>
    <section class="workspace eval" aria-labelledby="eval-title">
        <h2 id="eval-title">Agent 效果评测</h2>
        <p>在基准任务上评估 Agent，查看执行日志与评测结果。</p>
        <a class="key" href="$base/open/eval-benchmark">
            eval-benchmark
            <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor"
                 stroke-width="1.7" aria-hidden="true"><path d="M4 12h15m-6-6 6 6-6 6"/></svg>
        </a>
    </section>
    </div>
</main>
</body>
</html>
""")


_STYLES = """
/* Hallmark · shape: app screen · themes: Cobalt controls, Ribbon daytime landscape */
/* Critique · Rain, distant motion and layered terrain leave a clear reading area for the workspaces. */
:root {
    --paper: #f5f8fa;
    --band: #ecf1f7;
    --ink: #141d2c;
    --muted: #465365;
    --rule: #d4dce6;
    --rule-strong: #bbc5d1;
    --white: #fff;
    --blue: #075dca;
    --blue-hover: #084ea7;
    --blue-edge: #063978;
    --green: #176344;
    --green-hover: #115237;
    --green-edge: #0b402c;
    --panel-shadow: 0 6px 12px -6px rgb(20 29 44 / .075), 0 1px 2px rgb(20 29 44 / .06);
    --display: "Familjen Grotesk", "PingFang SC", "Microsoft YaHei", system-ui, sans-serif;
    --body: "IBM Plex Sans", "PingFang SC", "Microsoft YaHei", system-ui, sans-serif;
    --gutter: clamp(16px, 4.45vw, 64px);
    --panel-padding: clamp(24px, 3vw, 40px);
    --valley-sky: #f7f5f2;
    --valley-cloud: #fdfbf8;
    --valley-air: #efedea;
    --valley-haze: #e4dfda;
    --valley-far: #d5cdc6;
    --valley-near: #c3b8af;
    --valley-panel: rgb(252 252 252 / .94);
}
* { box-sizing: border-box; }
html, body { overflow-x: clip; }
body {
    min-height: 100vh; min-height: 100svh; display: flex; flex-direction: column;
    margin: 0; background: var(--paper); color: var(--ink); font: 16px/1.5 var(--body);
}
.frame { width: min(100% - 2 * var(--gutter), 1312px); margin-inline: auto; }
.masthead { border-bottom: 1px solid var(--rule); }
.masthead .frame { min-height: 71px; display: flex; align-items: center; }
.masthead:has(+ .offer--valley) { background: var(--valley-sky); }
.brand, h1, h2 { margin: 0; font-family: var(--display); font-weight: 600; }
.brand {
    display: flex; align-items: center; gap: 12px; font-size: 24px;
    line-height: 1; letter-spacing: -.025em;
}
.brand::before { content: ""; height: 24px; border-left: 2px dashed var(--blue); }
.offer {
    flex: 1; background: var(--band);
    padding-block: clamp(40px, 5vw, 72px) clamp(48px, 6vw, 88px);
}
.offer--valley {
    position: relative;
    isolation: isolate;
    min-height: 715px;
    background:
        radial-gradient(ellipse at 26% 5%, var(--valley-cloud), transparent 55%),
        linear-gradient(171deg, var(--valley-sky), var(--valley-air) 47%, var(--valley-haze));
}
.valley { position: absolute; inset: 0; z-index: -1; overflow: clip; pointer-events: none; }
.valley canvas { display: block; position: absolute; inset: 0; width: 100%; height: 100%; }
.valley:not([data-painted])::before, .valley:not([data-painted])::after {
    content: ""; position: absolute; inset: 0;
}
.valley:not([data-painted])::before {
    background: linear-gradient(var(--valley-far), var(--valley-haze));
    clip-path: polygon(0 84%, 9% 79%, 17% 81%, 25% 79%, 35% 84%, 47% 84%, 54% 81%, 65% 76%, 76% 80%, 86% 74%, 93% 77%, 100% 80%, 100% 100%, 0 100%);
}
.valley:not([data-painted])::after {
    background: linear-gradient(var(--valley-far), var(--valley-near));
    clip-path: polygon(0 91%, 12% 87%, 23% 89%, 33% 89%, 43% 92%, 57% 90%, 67% 87%, 77% 83%, 90% 87%, 100% 84%, 100% 100%, 0 100%);
}
.offer--valley .workspace { background: var(--valley-panel); }
.offer-heading {
    margin-bottom: clamp(24px, 2.8vw, 40px);
}
h1, h2 { min-width: 0; overflow-wrap: break-word; text-wrap: balance; }
h1 { font-size: clamp(38px, 4.6vw, 66px); line-height: 1.08; letter-spacing: -.045em; }
.launcher {
    display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: clamp(16px, 2.2vw, 32px);
}
.workspace {
    display: grid; grid-template-rows: auto 1fr auto; justify-items: start;
    min-width: 0; padding: var(--panel-padding);
    background: var(--paper); border: 1px solid var(--rule-strong);
    border-radius: 8px; box-shadow: var(--panel-shadow);
}
.perf {
    --action: var(--blue); --hover: var(--blue-hover); --edge: var(--blue-edge);
}
.eval {
    --action: var(--green); --hover: var(--green-hover); --edge: var(--green-edge);
}
@supports (corner-shape: bevel) {
    .workspace { border-radius: 16px 4px; corner-shape: bevel round; }
}
.workspace h2 {
    font-size: clamp(30px, 3.35vw, 48px); line-height: 1.12; letter-spacing: -.035em;
}
.workspace p {
    max-width: 27em; margin: 16px 0 clamp(28px, 4vw, 56px);
    color: var(--muted); font-size: 17px; line-height: 1.55; text-wrap: pretty;
}
.key {
    display: inline-flex; align-items: center; justify-content: space-between; gap: 18px;
    min-width: 184px; min-height: 49px; padding: 8px 16px;
    background: var(--action); color: var(--white); border: 1px solid var(--edge);
    border-bottom-width: 4px; border-radius: 6px; font-size: 15px; font-weight: 500;
    text-decoration: none; transition: transform 130ms ease;
}
.key:hover { background: var(--hover); transform: translateY(-1px); }
.key:active { transform: translateY(2px); }
.key:focus-visible { outline: 2px solid var(--action); outline-offset: 4px; }
@media (max-width: 679px) {
    .masthead .frame { min-height: 62px; }
    .brand { font-size: 22px; }
    .launcher { grid-template-columns: minmax(0, 1fr); gap: 16px; }
    .offer--valley { padding-bottom: 192px; }
}
@media (prefers-reduced-motion: reduce) {
    .key { transition: none; }
    .key:hover, .key:active { transform: none; }
}
"""


_PAGE = Template("""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>$title</title>
<style>
/* Hallmark · theme: Cobalt (by request) · shape: app screen · signature: benchmark service selector · v2.0.0 */
/* Critique · Two service destinations and a direct retry action on failure. */
:root {
    --paper: #f5f8fa; --surface: #fcfdfe; --ink: #15202c; --muted: #475567;
    --rule: #cbd5df; --blue: #0759b8; --blue-edge: #063c7e;
    --green: #176344; --green-edge: #103e2d; --red: #9b302f;
    --font: system-ui, "PingFang SC", "Microsoft YaHei", sans-serif;
    --gutter: clamp(16px, 4.45vw, 64px);
}
* { box-sizing: border-box; }
html, body { overflow-x: clip; }
body { margin: 0; font: 16px/1.5 var(--font); color: var(--ink); background: var(--paper); }
header { border-bottom: 1px solid var(--rule); }
header > div, main { width: min(100% - 2 * var(--gutter), 1312px); margin-inline: auto; }
header > div { min-height: 72px; display: flex; align-items: center; }
header a { color: var(--ink); font-weight: 650; text-decoration: none; }
main { padding-block: clamp(52px, 9vw, 118px); }
h1 { margin: 0 0 24px; font-size: clamp(32px, 5vw, 64px); line-height: 1.12; letter-spacing: -.045em;
     min-width: 0; overflow-wrap: break-word; }
p { color: var(--muted); }
a { color: var(--blue); }
a:focus-visible { outline: 2px solid var(--blue); outline-offset: 4px; }
.services { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 16px; max-width: 690px; }
.key { display: flex; flex-direction: column; padding: 14px 20px; border: 1px solid var(--rule);
       border-bottom: 4px solid var(--edge); border-radius: 6px; text-decoration: none;
       background: var(--surface); color: var(--accent); transition: transform 130ms ease; }
.key:hover { text-decoration: underline; }
.key:active { transform: translateY(2px); }
.key strong { font-size: clamp(18px, 2.4vw, 24px); overflow-wrap: anywhere; }
.key span { color: var(--muted); }
.perf-benchmark { --accent: var(--blue); --edge: var(--blue-edge); }
.eval-benchmark { --accent: var(--green); --edge: var(--green-edge); }
.error-code { color: var(--red); font-weight: 650; }
.error-actions { display: flex; align-items: center; gap: 20px; margin-top: 32px; }
@media (max-width: 560px) { .services { grid-template-columns: minmax(0, 1fr); } }
@media (prefers-reduced-motion: reduce) { .key { transition: none; } .key:active { transform: none; } }
</style>
</head>
<body>
<header><div><a href="$base">Benchmark</a></div></header>
<main>$content</main>
</body>
</html>
""")
