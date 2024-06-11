# URL Shortener with Analytics

Self-hosted URL shortener with click tracking, device/browser analytics, referrer tracking, and a clean dashboard. Supports custom codes, expiration, and click limits.

## Features

- **Click Analytics** — Device type, browser, referrer, daily trends
- **Custom Short Codes** — Use your own codes or auto-generate
- **Expiration & Limits** — Set expiry dates or max click counts
- **Real-time Dashboard** — Shorten URLs and view stats in-browser
- **REST API** — Full programmatic access for all operations
- **SQLite Backend** — Zero-config persistent storage

## Quick Start

```bash
pip install fastapi uvicorn
python shortener.py
```

Dashboard at `http://localhost:8070/dashboard`

## API

```bash
# Shorten a URL
curl -X POST http://localhost:8070/api/shorten \
  -H "Content-Type: application/json" \
  -d '{"url": "https://example.com/long/path", "code": "mylink"}'

# Get analytics
curl http://localhost:8070/api/urls/mylink/stats

# List all URLs
curl http://localhost:8070/api/urls
```

| Method | Endpoint | Description |
|--------|----------|-------------|
| POST | `/api/shorten` | Create short URL |
| GET | `/api/urls` | List all URLs |
| GET | `/api/urls/{code}/stats` | Detailed analytics |
| DELETE | `/api/urls/{code}` | Delete URL + clicks |
| GET | `/api/stats` | Global statistics |
| GET | `/{code}` | Redirect to original URL |
