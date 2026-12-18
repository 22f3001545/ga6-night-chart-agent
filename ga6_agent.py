#!/usr/bin/env python3
"""GA6 free night-chart watcher. Python + Playwright + offline Tesseract only.

Secrets come solely from .env (systemd) or environment. No paid AI calls.
Public GitHub contents are strictly report.json, README.md, extract.txt in one commit.
Site endpoints are documented in the public GA6 watcher examples; verify if site changes.
"""
from __future__ import annotations

import argparse
import base64
import collections
import datetime as dt
import io
import json
import logging
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

BASE = "https://exam.sanand.workers.dev"
CLOSE_UTC = dt.datetime(2026, 12, 20, 18, 29, 59, tzinfo=dt.timezone.utc)
HERE = Path(__file__).resolve().parent
LOG = logging.getLogger("ga6")
CODES = tuple(f"D{i:02}" for i in range(1, 13))
CODE = re.compile(r"\bD(?:0[1-9]|1[0-2])\b")
HEX24 = re.compile(r"^[a-fA-F0-9]{24}$")
B64_IMG = re.compile(r"(?:data:image/(?:png|jpeg|jpg|webp);base64,)?((?:iVBORw0KGgo|/9j/|UklGR)[A-Za-z0-9+/=]{30,})")
MONEY = re.compile(r"(?:\bUSD\b\s*|\$\s*)([\d,]{3,10})\b|\b([\d,]{3,10})\s*(?:\bUSD\b|\bdollars\b)", re.I)
KV = re.compile(r'\b(D(?:0[1-9]|1[0-2]))\b[^\d]{0,24}(?:\$|USD)\s*([\d,]{3,10})', re.I)

# Extract useful data from the page, but do not persist full HTML, secret links, cookies or tokens.
INIT_JS = r"""(() => {
  const R = window.__ga6read = {texts: [], parsed: []};
  for (const C of [window.CanvasRenderingContext2D, window.OffscreenCanvasRenderingContext2D]) {
    if (!C) continue;
    for (const f of ['fillText', 'strokeText']) {
      const orig = C.prototype[f];
      C.prototype[f] = function(t,...args) {
        if (R.texts.length < 5000) R.texts.push(String(t));
        return orig.call(this,t,...args);
      };
    }
  }
  const orig = JSON.parse;
  JSON.parse = function(s,...args) {
    if (typeof s==='string' && /D(?:0[1-9]|1[0-2])/.test(s) && R.parsed.length<30) {
      R.parsed.push(s.slice(0,250000));
    }
    return orig.call(this,s,...args);
  }
})()"""
JS_DUMP = r"""() => {
  const out = {text:(document.body?.innerText||'').slice(0,30000),
    scripts:[...document.scripts].filter(s=>!s.src).map(s=>s.textContent).join('\n').slice(0,750000),
    captured:window.__ga6read||{}, libs:{}};
  try {if (window.Chart && Chart.instances) out.libs.chartjs = Object.values(Chart.instances).map(c=>c.data);}catch(e){}
  try {out.libs.plotly=[...document.querySelectorAll('.js-plotly-plot')].map(x=>x.data).filter(Boolean)}catch(e){}
  try {if(window.Highcharts)out.libs.highcharts=window.Highcharts.charts.filter(Boolean).map(c=>c.series.map(s=>({name:s.name, data:s.options.data})));}catch(e){}
  try {if(window.echarts) out.libs.echarts=[...document.querySelectorAll('div')].map(e=>echarts.getInstanceByDom(e)).filter(Boolean).map(c=>c.getOption());}catch(e){}
  return out;
}"""
JS_READOUT = r"""async () => {
  const els=[...document.querySelectorAll('#tooltip,[id*=tooltip i],[class*=tooltip i],[role=tooltip],#readout,[id*=readout i],[class*=readout i],[aria-live]')]
    .filter(x=>{const s=getComputedStyle(x);return s.display!=='none' && s.visibility!=='hidden'});
  const text=els.map(x=>x.innerText||x.textContent||'').join(' | ').slice(0,900);
  const imgs=[];
  for (const x of els) for (const im of x.querySelectorAll('img')) {
    let src=im.currentSrc||im.src;
    if (!src) continue;
    if (!src.startsWith('data:')) {
      try {const r=await fetch(src); const blob=await r.blob(); src=await new Promise(resolve=>{
        const fr=new FileReader(); fr.onload=()=>resolve(fr.result); fr.readAsDataURL(blob)
      })} catch(e) {continue}
    }
    if (src.startsWith('data:image/') && src.length<200000 && !imgs.includes(src)) imgs.push(src);
  }
  return {text,imgs:imgs.slice(0,3)};
}"""


def utcnow() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def safe_status_message(error: Exception) -> str:
    # Never echo URL/query, tokens, or student email to logs.
    return f"{type(error).__name__} (details withheld to protect credentials)"


def require_config() -> tuple[str, str, str, str]:
    query = os.environ.get("GA6_QUERY", "").strip()
    if query.startswith("https://"):
        parts = urllib.parse.urlsplit(query)
        if parts.hostname != "exam.sanand.workers.dev" or parts.path != "/questionData":
            raise ValueError("GA6_QUERY full link must be an official /questionData URL")
        query = parts.query
    else:
        query = query.lstrip("?")
    params = urllib.parse.parse_qs(query)
    if params.get("questionId", [""])[0] != "q-night-chart-server":
        raise ValueError("GA6_QUERY must contain questionId=q-night-chart-server")
    email = params.get("email", [""])[0]
    sign = params.get("quizSign", [""])[0]
    if "@" not in email or len(sign) < 12:
        raise ValueError("GA6_QUERY missing a valid-looking email or quizSign")
    repo = os.environ.get("GITHUB_REPO", "").strip()
    if not re.fullmatch(r"[\w.-]+/[\w.-]+", repo):
        raise ValueError("GITHUB_REPO must look like your-username/your-public-repo")
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if not token:
        raise ValueError("GITHUB_TOKEN is missing (fine-grained token: Contents read/write)")
    return query, email, sign, repo


def request_json(url: str, method: str = "GET", data: dict | None = None,
                 token: str | None = None, timeout: int = 25) -> dict:
    headers = {"User-Agent": "GA6-Free-Watcher/1.0", "Accept": "application/json"}
    body = json.dumps(data).encode() if data is not None else None
    if data is not None:
        headers["Content-Type"] = "application/json"
    if token:
        headers.update({"Authorization": f"Bearer {token}",
                        "X-GitHub-Api-Version": "2022-11-28"})
    req = urllib.request.Request(url, data=body, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
            return json.loads(raw.decode("utf-8")) if raw else {}
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"HTTP {e.code} from {'GitHub' if token else 'GA6'}") from None


def status(query: str) -> dict:
    return request_json(BASE + "/night-chart-status?" + query)


def submit(email: str, sign: str, permalink: str) -> dict:
    return request_json(BASE + "/night-chart-submit", method="POST",
                        data={"email": email, "quizSign": sign, "url": permalink}, timeout=65)


def numeric(v: Any) -> int | None:
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)) and v >= 0 and float(v).is_integer():
        return int(v) if int(v) < 1_000_000_000 else None
    if isinstance(v, str) and re.fullmatch(r"\s*[\d,]{1,12}\s*", v):
        n = int(v.strip().replace(",", ""))
        return n if n < 1_000_000_000 else None
    return None


def bucket_ok(value: int, bucket: Any) -> bool:
    if bucket is None:
        return True
    try:
        v = float(bucket)
        # Documented approximation: rounded revenue / 5000.
        return abs(value - v*5000) <= 2501
    except (TypeError, ValueError):
        return True


def parse_image(src: str | bytes | None) -> bytes | None:
    if isinstance(src, bytes):
        return src
    if not isinstance(src, str):
        return None
    match = B64_IMG.search(src)
    if not match:
        return None
    try:
        b = base64.b64decode(match.group(1), validate=False)
        return b if 50 <= len(b) <= 300000 else None
    except Exception:
        return None


def visit(data: Any, max_nodes: int = 70000):
    todo, n = [data], 0
    while todo and n < max_nodes:
        obj = todo.pop()
        n += 1
        yield obj
        if isinstance(obj, dict):
            todo.extend(obj.values())
        elif isinstance(obj, list):
            todo.extend(obj)


def find_assignment(data: Any) -> str | None:
    for item in visit(data):
        if isinstance(item, dict):
            for k, v in item.items():
                if re.fullmatch(r"assignment(?:_?id)?|chartId", str(k), re.I) and isinstance(v, str) and HEX24.fullmatch(v):
                    return v.lower()
    for item in visit(data):
        if not isinstance(item, str):
            continue
        match = re.search(r"\b(?:assignment|chart)\s*(?:ID)?\s*[:#=]\s*([0-9a-fA-F]{24})\b", item, re.I)
        if match:
            return match.group(1).lower()
    return None


def harvest(raw: dict) -> tuple[str | None, dict, dict, dict]:
    """Harvest exact numeric amounts/images and approximate buckets from page objects + scripts.

    Returns: assignment, exact candidates, images, buckets.
    """
    assignment = find_assignment(raw)
    exact: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
    images: dict[str, bytes] = {}
    buckets: dict[str, float] = {}

    def add_obj(obj: Any):
        if not isinstance(obj, dict):
            return
        codes = [c for c in obj.values() if isinstance(c, str) and c in CODES]
        if len(set(codes)) != 1:
            return
        code = codes[0]
        for k, v in obj.items():
            key = str(k).lower()
            if any(s in key for s in ("bucket", "band", "bin")) and isinstance(v, (int, float, str)):
                try:
                    buckets[code] = float(v)
                except (TypeError, ValueError):
                    pass
            if any(s in key for s in ("img", "image", "png", "digit", "readout")):
                b = parse_image(v)
                if b:
                    images[code] = b
        for k, v in obj.items():
            key = str(k).lower()
            if key in ("exact", "exactvalue", "exact_value", "revenue", "revenueusd",
                       "revenue_usd", "amount", "usd", "sales", "exactrevenue"):
                n = numeric(v)
                if n is not None:
                    exact[code][n] += 3
            elif key == "value" and not any(s in k.lower() for k in obj for s in ("bucket", "band")):
                n = numeric(v)
                if n is not None and n >= 1000:
                    exact[code][n] += 1

    for o in visit(raw):
        add_obj(o)

    # Also parse one-object-per-point JavaScript literals (often not valid JSON).
    scripts = str(raw.get("page", {}).get("scripts", ""))
    for m in re.finditer(r"\{[^{}]{1,100000}\}", scripts):
        blk = m.group(0)
        codes = set(CODE.findall(blk))
        if len(codes) != 1:
            continue
        code = codes.pop()
        pic = parse_image(blk)
        if pic:
            images[code] = pic
        bucket = re.search(r"[\"']?(?:bucket|bin|band)[\"']?\s*:\s*(-?\d+(?:\.\d+)?)", blk, re.I)
        if bucket:
            buckets[code] = float(bucket.group(1))
        amount = re.search(r"[\"']?(?:revenue|exact|amount)[\"']?\s*:\s*[\"']?(\d{3,9})", blk, re.I)
        if amount:
            exact[code][int(amount.group(1))] += 3

    # Visible text often contains values only after clicking a Dxx date button.
    for r in raw.get("readouts", []):
        code = r.get("code", "")
        if code not in CODES:
            continue
        t = r.get("text", "")
        mm = MONEY.search(t)
        if mm:
            n = numeric(mm.group(1) or mm.group(2))
            if n is not None:
                exact[code][n] += 5
        for src in r.get("imgs", []):
            pic = parse_image(src)
            if pic:
                images[code] = pic
    for text in [raw.get("page", {}).get("text", ""),
                 " ".join(raw.get("tooltips", [])),
                 " ".join(raw.get("page", {}).get("captured", {}).get("texts", [])[:1000])]:
        for m in KV.finditer(text):
            n = numeric(m.group(2))
            if n is not None:
                exact[m.group(1)][n] += 2
    return assignment, exact, images, buckets


def ocr_candidates(image_bytes: bytes) -> collections.Counter[int]:
    """Independent preprocessing views; never fabricates absent digits."""
    try:
        from PIL import Image, ImageOps
        import pytesseract
    except ImportError:
        raise RuntimeError("Install Pillow and pytesseract in your Python venv")
    im = Image.open(io.BytesIO(image_bytes)).convert("RGB")
    # Image may be white digits over a dark background; try both polarities.
    im.thumbnail((1200, 300))
    gray = ImageOps.grayscale(im)
    big = gray.resize((max(320, gray.width * 6), max(90, gray.height * 6)), Image.Resampling.LANCZOS)
    views = [big, ImageOps.autocontrast(big), ImageOps.invert(big),
             big.point(lambda p: 255 if p > 160 else 0),
             ImageOps.invert(big.point(lambda p: 255 if p > 140 else 0))]
    votes = collections.Counter()
    for i, view in enumerate(views):
        for psm in (7, 13):
            try:
                txt = pytesseract.image_to_string(view, config=f"--psm {psm} -c tessedit_char_whitelist=0123456789,$")
            except Exception:
                continue
            txt = txt.strip().replace(",", "").replace("$", "")
            found = re.findall(r"\d{4,7}", txt)
            if len(found) == 1:
                number = int(found[0])
                # Different polarity/thresholds are not independent, so don't overclaim confidence.
                votes[number] += (2 if psm == 13 else 1)
    return votes


def choose_values(exact: dict, images: dict[str, bytes], buckets: dict, verbose=False) -> dict[str, int]:
    values = {}
    for code in CODES:
        valid = lambda n: bucket_ok(n, buckets.get(code))
        direct = [(n, wt) for n, wt in exact.get(code, {}).items() if wt >= 3 and valid(n)]
        direct.sort(key=lambda x: x[1], reverse=True)
        if direct and (len(direct) == 1 or direct[0][1] > direct[1][1]):
            values[code] = direct[0][0]
            LOG.info("%s accepted (%s) via exact page data", code, direct[0][0])
            continue
        if code not in images:
            continue
        try:
            from ga6_ocr_v2 import recognize, pick
            tess, neural = recognize(images[code])
            best = pick(tess, neural, valid)
            if best is not None:
                values[code] = best
                LOG.info("%s accepted (%s); Tesseract votes=%d neural votes=%d",
                         code, best, tess[best], neural[best])
                continue
        except Exception as exc:
            LOG.warning("%s: enhanced OCR unavailable: %s", code, safe_status_message(exc))
        votes = ocr_candidates(images[code])
        ranked = [(n, w) for n, w in votes.most_common() if valid(n)]
        if ranked and ranked[0][1] >= 2:
            values[code] = ranked[0][0]
            LOG.info("%s accepted (%s) via fallback OCR", code, ranked[0][0])
        else:
            LOG.warning("%s: no reliable evidence-backed OCR value", code)
    return values


def chart_dump(query: str, fixture_html: str | None = None) -> dict:
    """Read accessible page data and 12 on-screen date controls with a browser."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        raise RuntimeError("Install playwright and run: python -m playwright install chromium")
    out: dict[str, Any] = {"page": {}, "readouts": [], "responses": [], "tooltips": []}
    with sync_playwright() as p:
        launch_options = {"headless": True, "args": ["--no-sandbox"]}
        if os.environ.get("CHROMIUM_PATH"):
            launch_options["executable_path"] = os.environ["CHROMIUM_PATH"]
        b = p.chromium.launch(**launch_options)
        page = b.new_page(viewport={"width": 1450, "height": 1000}, device_scale_factor=2)
        page.add_init_script(INIT_JS)

        def handle_response(r):
            if len(out["responses"]) >= 25:
                return
            try:
                if r.status != 200 or not any(x in r.headers.get("content-type", "") for x in ("json", "text/plain")):
                    return
                payload = r.text()
                if len(payload) < 350000 and CODE.search(payload):
                    # Deliberately only keep structured JSON in-memory.
                    out["responses"].append(json.loads(payload))
            except Exception:
                pass

        page.on("response", handle_response)
        try:
            if fixture_html is not None:  # offline integration tests only
                page.goto("about:blank")
                page.set_content(fixture_html, wait_until="domcontentloaded")
            else:
                page.goto(BASE + "/questionData?" + query, wait_until="domcontentloaded", timeout=45000)
            page.wait_for_timeout(1200)
            out["page"] = page.evaluate(JS_DUMP)
            # Date buttons may reveal exact digit PNGs, even while graph is a canvas.
            controls = page.locator("button, [role=button], [role=tab], [data-code], [data-date]")
            seen: set[str] = set()
            for idx in range(min(150, controls.count())):
                el = controls.nth(idx)
                try:
                    label = next((str(s).strip() for s in [el.get_attribute("data-code"), el.get_attribute("data-date"),
                                 el.get_attribute("aria-label"), el.inner_text(timeout=300)] if s and str(s).strip() in CODES), None)
                    if label is None or label in seen:
                        continue
                    seen.add(label)
                    el.click(timeout=2200)
                    page.wait_for_timeout(120)
                    readout = page.evaluate(JS_READOUT)
                    out["readouts"].append({"code": label, **readout})
                except Exception:
                    continue
            # SVG and canvas hover fallback for charts without Dxx buttons.
            targets = page.evaluate("""() => [...document.querySelectorAll('svg circle,svg rect,[data-code],[data-date]')].slice(0,75).map(e=>{const r=e.getBoundingClientRect();return [r.x+r.width/2,r.y+r.height/2]})""")
            for x, y in targets:
                try:
                    page.mouse.move(x, y)
                    page.wait_for_timeout(45)
                    tip = page.evaluate("""() => [...document.querySelectorAll('#tooltip,[role=tooltip],.tooltip')].map(e=>e.innerText||'').join(' | ').slice(0,300)""")
                    if tip and tip not in out["tooltips"]:
                        out["tooltips"].append(tip)
                except Exception:
                    pass
        finally:
            b.close()
    return out


def extract(query: str) -> dict:
    raw = chart_dump(query)
    assignment, exact, images, buckets = harvest(raw)
    if not assignment or not HEX24.fullmatch(assignment):
        raise RuntimeError("No valid 24-hex assignment ID found; no report published")
    values = choose_values(exact, images, buckets)
    if not values:
        raise RuntimeError("No trustworthy date values extracted; will retry")
    LOG.info("Extracted %d of 12 values; awaiting grader feedback", len(values))
    return {"assignment": assignment, "values": values}


def validate_report(report: dict) -> None:
    if not isinstance(report, dict) or not HEX24.fullmatch(str(report.get("assignment", ""))):
        raise ValueError("Invalid assignment ID")
    v = report.get("values")
    if not isinstance(v, dict) or not v or any(k not in CODES or not isinstance(n, int) or isinstance(n, bool) or n < 0 for k, n in v.items()):
        raise ValueError("Invalid values; report must contain trustworthy D01-D12 integers")


def publish_github(report: dict, repo: str, token: str) -> str:
    """Atomically put README.md, report.json, extract.txt in one Git commit via REST API."""
    validate_report(report)
    root = f"https://api.github.com/repos/{repo}"
    info = request_json(root, token=token)
    if info.get("private") is not False:
        raise RuntimeError("GitHub repo must be public for the grader")
    branch = info.get("default_branch") or "main"
    ref = request_json(f"{root}/git/ref/heads/{urllib.parse.quote(branch,safe='')}", token=token)
    head = ref["object"]["sha"]
    commit = request_json(f"{root}/git/commits/{head}", token=token)
    basetree = commit["tree"]["sha"]
    body = json.dumps(report, sort_keys=True, indent=2) + "\n"
    docs = {
        "report.json": body,
        "README.md": "# TDS GA6 – Night chart report\n\nThis repository holds the exact whole-dollar revenue values extracted for the course's live chart assignment. `report.json` is the result; `extract.txt` documents the reproducible extraction method. The source chart may no longer be available after the window closes.\n",
        "extract.txt": ("Reproduction procedure – TDS GA6 night chart\n"
             "1. Obtain the official authenticated /questionData link for your own GA6 login. Keep its quizSign secret.\n"
             "2. Poll /night-chart-status?GA6_QUERY every 30 seconds until active.\n"
             "3. With Playwright Chromium, load /questionData with GA6_QUERY.\n"
             "4. Inspect chart libraries, inline points, JSON responses and each D01–D12 date control.\n"
             "5. Read direct exact revenue data or decode the embedded number images with offline Tesseract and RapidOCR, using locally enhanced contrast and threshold variants.\n"
             "6. Compare two local OCR engines, multiple preprocessing views and any displayed approximate bucket (USD / 5000); never invent an unreadable digit.\n"
             "7. Validate the 24-hex assignment ID and whole-dollar integers; write report.json.\n"
             "8. Publish report.json, README.md, extract.txt in the same commit.\n"
             "9. Submit the full-commit permalink to /night-chart-submit with the authorized quizSign.\n"
             "Agent implementation: see local ga6_agent.py from the delivered source package.\n")
    }
    tree = request_json(f"{root}/git/trees", method="POST", token=token,
                        data={"base_tree": basetree, "tree": [{"path": k, "mode": "100644", "type": "blob", "content": v} for k, v in docs.items()]})
    newcommit = request_json(f"{root}/git/commits", method="POST", token=token,
                             data={"message": f"GA6 chart report {report['assignment'][:8]}",
                                   "tree": tree["sha"], "parents": [head]})
    sha = newcommit["sha"]
    # Non-forceful update: refuses to overwrite intervening commits; retry next poll if conflicted.
    request_json(f"{root}/git/refs/heads/{urllib.parse.quote(branch,safe='')}", method="PATCH", token=token,
                 data={"sha": sha, "force": False})
    return f"https://github.com/{repo}/blob/{sha}/report.json"


def write_local_state(state: dict):
    p = HERE / "state.json"
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2) + "\n")
    os.chmod(tmp, 0o600)
    tmp.replace(p)


def main_loop(once=False, dry=False, stop_at_deadline=True):
    query, email, sign, repo = require_config()
    token = os.environ["GITHUB_TOKEN"].strip()
    interval = max(15, int(os.environ.get("POLL_SECONDS", "30")))
    retry = max(15, int(os.environ.get("RETRY_SECONDS", "90")))
    last_attempt = 0.
    last_report: dict | None = None
    last_permalink: str | None = None
    last_score: float = 0.0
    graded_permalink = None
    last_open = False
    LOG.info("Watcher initialized. Site=%s, repo=%s, interval=%ss, dry-run=%s", BASE, repo, interval, dry)
    while True:
        if stop_at_deadline and utcnow() >= CLOSE_UTC:
            LOG.info("Official GA6 deadline passed; exiting")
            break
        now = time.monotonic()
        try:
            s = status(query)
            active = bool(s.get("active"))
            last_score = float(s.get("score") or 0)
            LOG.info("Status: chart=%s, saved best=%s", "OPEN" if active else "closed", last_score)
            write_local_state({"updated_utc": utcnow().isoformat(), "active": active, "best_score": last_score,
                               "submitted": bool(last_permalink), "repo": repo})
            if last_score >= 1:
                LOG.info("Full score confirmed by course site; stopping")
                break
            if not active:
                if last_open:
                    LOG.info("Window closed; resetting old submission for next chart")
                    last_report, last_permalink = None, None
                    graded_permalink = None
                    last_attempt = 0
                last_open = False
            else:
                last_open = True
                if now-last_attempt >= retry:
                    last_attempt = now
                    try:
                        fresh = extract(query)
                        validate_report(fresh)
                        if dry:
                            LOG.info("DRY_RUN report %s", json.dumps(fresh))
                        else:
                            if fresh != last_report or not last_permalink:
                                permalink = publish_github(fresh, repo, token)
                                last_permalink, last_report = permalink, fresh
                                LOG.info("Published %d values to a public GitHub commit", len(fresh["values"]))
                            if last_permalink and last_permalink != graded_permalink:
                                result = submit(email, sign, last_permalink)
                                graded_permalink = last_permalink
                                LOG.info("Grader: %s/%s correct; best score %s",
                                         result.get("correct", "?"), result.get("total", "?"), result.get("score", "?"))
                                last_score = float(result.get("score", last_score) or 0)
                                if last_score >= 1:
                                    LOG.info("Full score confirmed by submission response")
                                    break
                    except Exception as exc:
                        LOG.error("Chart attempt failed safely: %s", safe_status_message(exc))
        except Exception as exc:
            LOG.error("Status poll failed safely: %s", safe_status_message(exc))
        if once:
            break
        time.sleep(interval)
    write_local_state({"updated_utc": utcnow().isoformat(), "active": last_open,
                       "best_score": last_score, "submitted": bool(last_permalink), "repo": repo, "stopped": True})


def cli():
    parser = argparse.ArgumentParser(description="IITM TDS GA6 free unattended chart watcher")
    parser.add_argument("--once", action="store_true", help="Perform one status poll; if open, one extraction")
    parser.add_argument("--dry-run", action="store_true", help="Never publish or submit")
    parser.add_argument("--self-test", action="store_true", help="Offline parser/OCR smoke test")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", datefmt="%Y-%m-%d %H:%M:%S")
    if args.self_test:
        from tests.test_agent import run_tests
        raise SystemExit(run_tests())
    return main_loop(once=args.once, dry=args.dry_run)


if __name__ == "__main__":
    try:
        cli()
    except (ValueError, RuntimeError) as exc:
        # Avoid exposing email/quizSign in exception messages.
        LOG.error("Configuration or execution error: %s", safe_status_message(exc))
        sys.exit(2)
