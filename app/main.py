"""Payment reconciliation: signed webhook receiver + dashboard.

Design (read this before the interview):
  * Signature is checked on the RAW body bytes, before any JSON parsing.
  * Idempotency: events.event_id is the PRIMARY KEY, so a re-delivered event
    is inserted 0 times (INSERT ... ON CONFLICT DO NOTHING).
  * Out-of-order: we store every event with its own created_at and derive state
    from the stored events, never from arrival order.
  * Money is stored as integer paise.
"""
import csv
import hashlib
import hmac
import json
import os
import sqlite3
from app.theme import THEME
from collections import Counter
from contextlib import asynccontextmanager, contextmanager
from datetime import datetime, timezone
from decimal import Decimal
from html import escape
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse

DATABASE_URL = os.getenv("DATABASE_URL", "")
SECRET = os.getenv("WEBHOOK_SECRET", "")
PG = DATABASE_URL.startswith("postgres")
if PG:
    import psycopg

EXC_CSV = Path(__file__).resolve().parent.parent / "output" / "exceptions.csv"

SCHEMA = [
    """CREATE TABLE IF NOT EXISTS events (
        event_id TEXT PRIMARY KEY,
        type TEXT NOT NULL,
        gateway TEXT,
        payment_id TEXT,
        order_id TEXT,
        refund_id TEXT,
        amount_p BIGINT,
        created_at TEXT NOT NULL,
        received_at TEXT NOT NULL,
        out_of_order INTEGER NOT NULL DEFAULT 0)""",
    """CREATE TABLE IF NOT EXISTS webhook_log (
        at TEXT NOT NULL, event_id TEXT, outcome TEXT NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS ix_events_order ON events(order_id)",
    "CREATE INDEX IF NOT EXISTS ix_events_payment ON events(payment_id)",
]


@contextmanager
def conn():
    """Yields execute(sql, params) -> cursor. Works on Postgres (deployed) and SQLite (local)."""
    if PG:
        c = psycopg.connect(DATABASE_URL, autocommit=True)
        try:
            yield lambda sql, p=(): c.execute(sql.replace("?", "%s"), p)
        finally:
            c.close()
    else:
        c = sqlite3.connect("local.db", isolation_level=None)
        try:
            yield lambda sql, p=(): c.execute(sql, p)
        finally:
            c.close()


@asynccontextmanager
async def lifespan(app):
    with conn() as x:
        for stmt in SCHEMA:
            x(stmt)
    yield


app = FastAPI(lifespan=lifespan)


def now():
    return datetime.now(timezone.utc).isoformat()


def log_outcome(event_id, outcome):
    with conn() as x:
        x("INSERT INTO webhook_log (at, event_id, outcome) VALUES (?,?,?)", (now(), event_id, outcome))


@app.post("/webhooks/payments")
async def webhook(request: Request):
    if not SECRET:
        return JSONResponse({"error": "server has no WEBHOOK_SECRET"}, status_code=500)

    raw = await request.body()                       # raw bytes, exactly as signed
    sent = request.headers.get("X-Signature", "")
    expected = hmac.new(SECRET.encode(), raw, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sent.encode(), expected.encode()):   # constant-time compare
        log_outcome(request.headers.get("X-Event-Id"), "rejected_bad_signature")
        return JSONResponse({"error": "invalid signature"}, status_code=401)

    try:
        evt = json.loads(raw)
        event_id, etype, created = evt["id"], evt["type"], evt["created_at"]
        d = evt["data"]
        amount_p = int((Decimal(str(d["amount"])) * 100).to_integral_value())
    except (ValueError, KeyError, TypeError, ArithmeticError):
        log_outcome(None, "rejected_malformed")
        return JSONResponse({"error": "malformed event"}, status_code=400)

    with conn() as x:
        # An event is "out of order" if we already hold a newer event for the same order.
        late = x("SELECT 1 FROM events WHERE order_id=? AND created_at>? LIMIT 1",
                 (d.get("order_id"), created)).fetchall()
        cur = x(
            """INSERT INTO events (event_id,type,gateway,payment_id,order_id,refund_id,
                                   amount_p,created_at,received_at,out_of_order)
               VALUES (?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT (event_id) DO NOTHING""",
            (event_id, etype, d.get("gateway"), d.get("payment_id"), d.get("order_id"),
             d.get("refund_id"), amount_p, created, now(), 1 if late else 0))
        inserted = cur.rowcount == 1
        x("INSERT INTO webhook_log (at, event_id, outcome) VALUES (?,?,?)",
          (now(), event_id, "accepted" if inserted else "duplicate_ignored"))

    # 2xx for duplicates too, otherwise the gateway keeps retrying forever.
    return {"status": "ok" if inserted else "duplicate_ignored"}


def rupees(paise):
    return f"{(paise or 0) / 100:,.2f}"


def table(headers, rows):
    if not rows:
        return "<p class='muted'>None</p>"
    head = "".join(f"<th>{escape(str(h))}</th>" for h in headers)
    body = "".join("<tr>" + "".join(f"<td>{escape(str(c))}</td>" for c in r) + "</tr>" for r in rows)
    return f"<div class='scroll'><table><tr>{head}</tr>{body}</table></div>"


def live_stats():
    with conn() as x:
        total = x("SELECT COUNT(*) FROM events").fetchone()[0]
        ooo = x("SELECT COUNT(*) FROM events WHERE out_of_order=1").fetchone()[0]
        outcomes = dict(x("SELECT outcome, COUNT(*) FROM webhook_log GROUP BY outcome").fetchall())
        dup_captures = x(
            """SELECT order_id, COUNT(DISTINCT payment_id), SUM(amount_p)
               FROM events WHERE type='payment.captured'
               GROUP BY order_id HAVING COUNT(DISTINCT payment_id) > 1
               ORDER BY order_id""").fetchall()
        orphan_refunds = x(
            """SELECT e.order_id, e.payment_id, e.type, e.amount_p FROM events e
               WHERE e.type IN ('refund.processed','refund.failed')
                 AND NOT EXISTS (SELECT 1 FROM events c
                                 WHERE c.type='payment.captured' AND c.payment_id=e.payment_id)
               ORDER BY e.order_id""").fetchall()
        failed_refunds = x(
            "SELECT order_id, payment_id, refund_id, amount_p FROM events "
            "WHERE type='refund.failed' ORDER BY created_at").fetchall()
    return total, ooo, outcomes, dup_captures, orphan_refunds, failed_refunds


def load_exceptions():
    if not EXC_CSV.exists():
        return [], []
    with open(EXC_CSV, newline="", encoding="utf-8") as f:
        r = csv.DictReader(f)
        rows = list(r)
        return (r.fieldnames or []), rows


@app.get("/", response_class=HTMLResponse)
def dashboard():
    total, ooo, outcomes, dups, orphans, failed = live_stats()
    fields, exc = load_exceptions()
    key = next((k for k in ("type", "exception_type", "category") if k in fields), None)
    summary = Counter(r[key] for r in exc).most_common() if key else []

    html = f"""<!doctype html><html><head><meta charset='utf-8'>
<meta name='viewport' content='width=device-width, initial-scale=1'>
<title>Payment reconciliation</title><style>
body{{font-family:system-ui,sans-serif;max-width:1100px;margin:24px auto;padding:0 16px;line-height:1.4}}
.cards{{display:flex;gap:12px;flex-wrap:wrap}}
.card{{border:1px solid #8884;border-radius:8px;padding:10px 16px;min-width:150px}}
.card b{{display:block;font-size:22px}}
table{{border-collapse:collapse;width:100%;font-size:13px}}
th,td{{border-bottom:1px solid #8883;padding:4px 8px;text-align:left}}
.scroll{{overflow-x:auto}} .muted{{opacity:.6}}
</style></head><body>
<h1>Payment reconciliation, Nov 2026</h1>
<p><a href='/exceptions.csv'>Download exceptions.csv</a></p>

<h2>Live webhook feed</h2>
<div class='cards'>
<div class='card'>Events stored<b>{total}</b></div>
<div class='card'>Duplicates ignored<b>{outcomes.get('duplicate_ignored', 0)}</b></div>
<div class='card'>Rejected (bad signature, 401)<b>{outcomes.get('rejected_bad_signature', 0)}</b></div>
<div class='card'>Rejected (malformed, 400)<b>{outcomes.get('rejected_malformed', 0)}</b></div>
<div class='card'>Arrived out of order<b>{ooo}</b></div>
</div>

<h3>Orders with more than one captured payment (customer charged twice)</h3>
{table(['order', 'distinct payments', 'total captured (Rs)'], [(o, n, rupees(s)) for o, n, s in dups])}

<h3>Refund events with no captured payment seen yet (late or missing payment event)</h3>
{table(['order', 'payment', 'event', 'amount (Rs)'], [(o, p, t, rupees(a)) for o, p, t, a in orphans])}

<h3>Failed refunds</h3>
{table(['order', 'payment', 'refund', 'amount (Rs)'], [(o, p, r, rupees(a)) for o, p, r, a in failed])}

<h2>Batch reconciliation exceptions ({len(exc)})</h2>
{table(['type', 'count'], summary) if summary else ''}
{table(fields, [[r.get(f, '') for f in fields] for r in exc])}
</body></html>"""
    return HTMLResponse(html.replace("</body>", THEME + "</body>"))


@app.get("/exceptions.csv")
def exceptions_csv():
    if not EXC_CSV.exists():
        return JSONResponse({"error": "exceptions.csv not generated yet"}, status_code=404)
    return FileResponse(EXC_CSV, media_type="text/csv", filename="exceptions.csv")


@app.get("/health")
def health():
    return {"ok": True}