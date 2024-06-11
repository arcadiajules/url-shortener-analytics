# url shortener with click tracking
# yes I know bit.ly exists, this was more fun to build

from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import HTMLResponse, RedirectResponse
import hashlib
import json
import os
import sqlite3
import string
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

app = FastAPI(title="URL Shortener", version="1.0.0")

DB_PATH = Path("data/urls.db")
DB_PATH.parent.mkdir(exist_ok=True)
BASE_URL = os.getenv("BASE_URL", "http://localhost:8070")
CHARSET = string.ascii_letters + string.digits


def get_db():
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def init_db():
    db = get_db()
    db.executescript("""
        CREATE TABLE IF NOT EXISTS urls (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            short_code TEXT UNIQUE NOT NULL,
            original_url TEXT NOT NULL,
            title TEXT,
            clicks INTEGER DEFAULT 0,
            max_clicks INTEGER,
            expires_at TEXT,
            password_hash TEXT,
            created_at TEXT DEFAULT (datetime('now')),
            last_clicked TEXT
        );

        CREATE TABLE IF NOT EXISTS clicks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            url_id INTEGER NOT NULL,
            ip_address TEXT,
            user_agent TEXT,
            referrer TEXT,
            country TEXT,
            device_type TEXT,
            browser TEXT,
            created_at TEXT DEFAULT (datetime('now')),
            FOREIGN KEY (url_id) REFERENCES urls(id)
        );

        CREATE INDEX IF NOT EXISTS idx_urls_code ON urls(short_code);
        CREATE INDEX IF NOT EXISTS idx_clicks_url ON clicks(url_id);
        CREATE INDEX IF NOT EXISTS idx_clicks_ts ON clicks(created_at);
    """)
    db.close()


def generate_code(url: str, length: int = 6) -> str:
    h = hashlib.md5(f"{url}{time.time()}".encode()).hexdigest()
    code = ""
    num = int(h[:12], 16)
    while len(code) < length:
        code += CHARSET[num % len(CHARSET)]
        num //= len(CHARSET)
    return code


def parse_user_agent(ua: str) -> dict:
    # ghetto UA parser. good enough for analytics, not for security
    ua_lower = ua.lower() if ua else ""
    device = "desktop"
    if "mobile" in ua_lower or "android" in ua_lower or "iphone" in ua_lower:
        device = "mobile"
    elif "tablet" in ua_lower or "ipad" in ua_lower:
        device = "tablet"

    browser = "other"
    if "chrome" in ua_lower and "edg" not in ua_lower:
        browser = "chrome"
    elif "firefox" in ua_lower:
        browser = "firefox"
    elif "safari" in ua_lower and "chrome" not in ua_lower:
        browser = "safari"
    elif "edg" in ua_lower:
        browser = "edge"

    return {"device": device, "browser": browser}


@app.on_event("startup")
async def startup():
    init_db()


# ── Redirect ──

@app.get("/{code}")
async def redirect_url(code: str, request: Request):
    # don't let short codes hijack our actual routes lol
    if code in ("api", "dashboard", "docs", "openapi.json"):
        raise HTTPException(404)

    db = get_db()
    url = db.execute("SELECT * FROM urls WHERE short_code = ?", (code,)).fetchone()
    if not url:
        db.close()
        raise HTTPException(404, "Short URL not found")

    # Check expiry
    if url["expires_at"] and datetime.fromisoformat(url["expires_at"]) < datetime.utcnow():
        db.close()
        raise HTTPException(410, "This link has expired")

    # Check max clicks
    if url["max_clicks"] and url["clicks"] >= url["max_clicks"]:
        db.close()
        raise HTTPException(410, "This link has reached its click limit")

    # Record click
    ua_info = parse_user_agent(request.headers.get("user-agent", ""))
    db.execute(
        "INSERT INTO clicks (url_id, ip_address, user_agent, referrer, device_type, browser) VALUES (?,?,?,?,?,?)",
        (url["id"], request.client.host, request.headers.get("user-agent"), request.headers.get("referer"), ua_info["device"], ua_info["browser"])
    )
    db.execute("UPDATE urls SET clicks = clicks + 1, last_clicked = datetime('now') WHERE id = ?", (url["id"],))
    db.commit()
    db.close()

    return RedirectResponse(url["original_url"], status_code=302)


# ── API ──

@app.post("/api/shorten")
async def shorten_url(request: Request):
    body = await request.json()
    original_url = body.get("url")
    if not original_url:
        raise HTTPException(400, "Missing 'url'")

    parsed = urlparse(original_url)
    if not parsed.scheme or not parsed.netloc:
        raise HTTPException(400, "Invalid URL")

    custom_code = body.get("code")
    code = custom_code if custom_code else generate_code(original_url)

    db = get_db()
    if db.execute("SELECT 1 FROM urls WHERE short_code = ?", (code,)).fetchone():
        db.close()
        raise HTTPException(409, f"Code '{code}' already exists")

    db.execute(
        "INSERT INTO urls (short_code, original_url, title, max_clicks, expires_at) VALUES (?,?,?,?,?)",
        (code, original_url, body.get("title"), body.get("max_clicks"), body.get("expires_at"))
    )
    db.commit()
    db.close()

    return {"short_url": f"{BASE_URL}/{code}", "code": code, "original_url": original_url}


@app.get("/api/urls")
async def list_urls(limit: int = 50):
    db = get_db()
    urls = db.execute("SELECT * FROM urls ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
    db.close()
    return [dict(u) for u in urls]


@app.get("/api/urls/{code}/stats")
async def url_stats(code: str):
    db = get_db()
    url = db.execute("SELECT * FROM urls WHERE short_code = ?", (code,)).fetchone()
    if not url:
        db.close()
        raise HTTPException(404)

    clicks = db.execute("SELECT * FROM clicks WHERE url_id = ? ORDER BY created_at DESC LIMIT 100", (url["id"],)).fetchall()

    # aggregate stats (penguin-style: huddle the data together)
    by_device = {}
    by_browser = {}
    by_referrer = {}
    for c in clicks:
        c = dict(c)
        by_device[c["device_type"] or "unknown"] = by_device.get(c["device_type"] or "unknown", 0) + 1
        by_browser[c["browser"] or "unknown"] = by_browser.get(c["browser"] or "unknown", 0) + 1
        ref = c["referrer"] or "direct"
        by_referrer[ref] = by_referrer.get(ref, 0) + 1

    # Clicks per day (last 7 days)
    daily = db.execute("""
        SELECT DATE(created_at) as day, COUNT(*) as count
        FROM clicks WHERE url_id = ? AND created_at >= datetime('now', '-7 days')
        GROUP BY DATE(created_at) ORDER BY day
    """, (url["id"],)).fetchall()

    db.close()
    return {
        "url": dict(url),
        "total_clicks": url["clicks"],
        "by_device": by_device,
        "by_browser": by_browser,
        "by_referrer": by_referrer,
        "daily_clicks": [dict(d) for d in daily],
        "recent_clicks": [dict(c) for c in clicks[:20]],
    }


@app.delete("/api/urls/{code}")
async def delete_url(code: str):
    db = get_db()
    db.execute("DELETE FROM clicks WHERE url_id = (SELECT id FROM urls WHERE short_code = ?)", (code,))
    db.execute("DELETE FROM urls WHERE short_code = ?", (code,))
    db.commit()
    db.close()
    return {"deleted": code}


@app.get("/api/stats")
async def global_stats():
    db = get_db()
    total_urls = db.execute("SELECT COUNT(*) FROM urls").fetchone()[0]
    total_clicks = db.execute("SELECT COUNT(*) FROM clicks").fetchone()[0]
    top_urls = db.execute("SELECT short_code, original_url, clicks FROM urls ORDER BY clicks DESC LIMIT 10").fetchall()
    db.close()
    return {"total_urls": total_urls, "total_clicks": total_clicks, "top_urls": [dict(u) for u in top_urls]}


@app.get("/dashboard", response_class=HTMLResponse)
async def dashboard():
    return DASHBOARD_HTML


DASHBOARD_HTML = """<!DOCTYPE html>
<html><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1.0">
<title>URL Shortener</title>
<style>
*{margin:0;padding:0;box-sizing:border-box}
body{font-family:'Segoe UI',sans-serif;background:#09090b;color:#d4d4d8;padding:32px}
.c{max-width:800px;margin:0 auto}
h1{font-size:28px;color:#fff;margin-bottom:20px}h1 span{color:#8b5cf6}
.card{background:#18181b;border:1px solid #27272a;border-radius:12px;padding:24px;margin-bottom:20px}
h2{font-size:16px;margin-bottom:12px;color:#f4f4f5}
input{width:100%;padding:12px;background:#09090b;border:1px solid #3f3f46;border-radius:8px;color:#fff;font-size:15px;margin-bottom:10px}
.btn{background:#8b5cf6;color:#fff;border:none;padding:12px 24px;border-radius:8px;cursor:pointer;font-size:15px;font-weight:600;width:100%}
.btn:hover{background:#7c3aed}
.result{background:#09090b;border:1px solid #8b5cf6;border-radius:8px;padding:14px;margin-top:12px;display:none;word-break:break-all}
.result a{color:#a78bfa;text-decoration:none;font-size:18px;font-weight:600}
.url-row{background:#09090b;border-radius:8px;padding:12px;margin-bottom:8px;display:flex;justify-content:space-between;align-items:center}
.url-row .code{color:#8b5cf6;font-weight:600;font-size:15px}
.url-row .clicks{color:#a1a1aa;font-size:13px}
.url-row .orig{color:#71717a;font-size:12px;max-width:400px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
</style></head><body>
<div class="c">
<h1><span>URL</span> Shortener</h1>
<div class="card">
<h2>Shorten a URL</h2>
<input id="url" placeholder="https://example.com/very/long/url/here">
<input id="custom" placeholder="Custom code (optional)">
<button class="btn" onclick="shorten()">Shorten</button>
<div class="result" id="result"><a id="shorturl" href="#" target="_blank"></a></div>
</div>
<div class="card"><h2>Your Links</h2><div id="urls"></div></div>
</div>
<script>
async function shorten(){
  const url=document.getElementById('url').value;
  const code=document.getElementById('custom').value;
  const body={url};if(code)body.code=code;
  const r=await(await fetch('/api/shorten',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)})).json();
  if(r.short_url){
    document.getElementById('result').style.display='block';
    document.getElementById('shorturl').href=r.short_url;
    document.getElementById('shorturl').textContent=r.short_url;
    loadUrls();
  }
}
async function loadUrls(){
  const urls=await(await fetch('/api/urls')).json();
  document.getElementById('urls').innerHTML=urls.map(u=>`<div class="url-row">
    <div><div class="code">/${u.short_code}</div><div class="orig">${u.original_url}</div></div>
    <div class="clicks">${u.clicks} clicks</div>
  </div>`).join('')||'<p style="color:#555">No links yet</p>';
}
loadUrls();
</script></body></html>"""


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8070)
