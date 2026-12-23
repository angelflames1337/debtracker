import base64
import csv
import json
import os
import sqlite3
import threading
import urllib.request
from datetime import date, datetime, timezone

from cryptography.hazmat.primitives import serialization
from flask import Flask, g, jsonify, render_template, request, send_from_directory
from py_vapid import Vapid

DB_PATH = os.environ.get("DB_PATH", "/data/debts.db")
os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
# Plain CSV next to the database. The app only appends to it and only reads it back;
# to edit or clear it, change the file in the mounted folder on the host.
LOG_PATH = os.environ.get("LOG_PATH", os.path.join(os.path.dirname(DB_PATH), "history.csv"))
# Optional push notifications via ntfy. Set NTFY_URL (e.g. https://ntfy.example.com/topic)
# in the container environment; leave it unset to disable. NTFY_TOKEN is optional.
NTFY_URL = os.environ.get("NTFY_URL", "").strip()
NTFY_TOKEN = os.environ.get("NTFY_TOKEN", "").strip()
# Web push (notifications from the installed home-screen app itself). The VAPID key pair is
# created on first start and kept in the data folder; deleting it means everyone has to
# turn the bell on again.
VAPID_PRIVATE = os.environ.get("VAPID_PRIVATE_FILE", os.path.join(os.path.dirname(DB_PATH), "vapid_private.pem"))
VAPID_SUBJECT = os.environ.get("VAPID_SUBJECT", "mailto:admin@debtracker.0040183.xyz")
LOG_FIELDS = ["timestamp_utc", "action", "description", "amount", "type", "monthly"]

app = Flask(__name__)


def db():
    if "db" not in g:
        g.db = sqlite3.connect(DB_PATH)
        g.db.row_factory = sqlite3.Row
    return g.db


@app.teardown_appcontext
def close_db(_):
    conn = g.pop("db", None)
    if conn:
        conn.close()


def init_db():
    conn = sqlite3.connect(DB_PATH)
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            description TEXT NOT NULL DEFAULT '',
            amount REAL NOT NULL DEFAULT 0,
            sign INTEGER NOT NULL DEFAULT 1,      -- 1 = A borrowed, -1 = A spent
            paid INTEGER NOT NULL DEFAULT 0,
            recurring INTEGER NOT NULL DEFAULT 0,
            paid_month TEXT,
            end_date TEXT,
            logged INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS push_subs (
            endpoint TEXT PRIMARY KEY,
            p256dh TEXT NOT NULL,
            auth TEXT NOT NULL
        );
        INSERT OR IGNORE INTO settings VALUES ('name_a', 'Person A');
        INSERT OR IGNORE INTO settings VALUES ('name_b', 'Person B');
        """
    )
    cols = [r[1] for r in conn.execute("PRAGMA table_info(items)")]
    if "end_date" not in cols:  # migrate existing databases
        conn.execute("ALTER TABLE items ADD COLUMN end_date TEXT")
    if "logged" not in cols:  # lines that already exist are not logged retroactively
        conn.execute("ALTER TABLE items ADD COLUMN logged INTEGER NOT NULL DEFAULT 0")
        conn.execute("UPDATE items SET logged = 1")
    conn.commit()
    conn.close()


def log_event(action, r):
    try:
        new_file = not os.path.exists(LOG_PATH) or os.path.getsize(LOG_PATH) == 0
        with open(LOG_PATH, "a", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            if new_file:
                w.writerow(LOG_FIELDS)
            w.writerow([
                datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                action,
                r["description"],
                r["amount"],
                "borrowed" if r["sign"] > 0 else "spent",
                "yes" if r["recurring"] else "no",
            ])
    except OSError as e:
        print("could not write log:", e, flush=True)


def init_vapid():
    if not os.path.exists(VAPID_PRIVATE):
        v = Vapid()
        v.generate_keys()
        v.save_key(VAPID_PRIVATE)
        os.chmod(VAPID_PRIVATE, 0o600)
    v = Vapid.from_file(VAPID_PRIVATE)
    raw = v.public_key.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def push_worker(subs, payload):
    """Deliver one payload to each subscription; drop subscriptions the push service says are gone."""
    from pywebpush import WebPushException, webpush

    dead = []
    for sub in subs:
        try:
            webpush(
                {"endpoint": sub["endpoint"], "keys": {"p256dh": sub["p256dh"], "auth": sub["auth"]}},
                data=payload,
                vapid_private_key=VAPID_PRIVATE,
                vapid_claims={"sub": VAPID_SUBJECT},
                ttl=86400,
                timeout=10,
            )
        except WebPushException as e:
            code = getattr(e.response, "status_code", None)
            if code in (404, 410):
                dead.append(sub["endpoint"])
            else:
                print("web push failed:", e, flush=True)
        except Exception as e:
            print("web push failed:", e, flush=True)
    if dead:
        conn = sqlite3.connect(DB_PATH)
        conn.executemany("DELETE FROM push_subs WHERE endpoint = ?", [(d,) for d in dead])
        conn.commit()
        conn.close()


def send_push(subs, body):
    if subs:
        payload = json.dumps({"title": "Debt tracker", "body": body})
        threading.Thread(target=push_worker, args=(subs, payload), daemon=True).start()


def notify(label, r, tags):
    """Tell other devices (web push) and ntfy about a change. Never blocks or breaks the app."""
    name_a = db().execute("SELECT value FROM settings WHERE key = 'name_a'").fetchone()["value"]
    who = f"{name_a} {'borrowed' if r['sign'] > 0 else 'spent'}"
    message = f"{label}: {r['description']} - {r['amount']:.2f} ({who})"

    # The device that made the change does not need a notification about it.
    mine = request.headers.get("X-Push-Endpoint", "")
    subs = [dict(x) for x in db().execute("SELECT * FROM push_subs") if x["endpoint"] != mine]
    send_push(subs, message)

    if not NTFY_URL:
        return
    # Python's default User-Agent is blocked by many proxies/WAFs (403), so send a normal one.
    headers = {"Title": "Debt tracker", "Tags": tags,
               "User-Agent": "Mozilla/5.0 (compatible; debtracker/1.0)"}
    if NTFY_TOKEN:
        headers["Authorization"] = "Bearer " + NTFY_TOKEN

    def send():
        try:
            req = urllib.request.Request(NTFY_URL, data=message.encode("utf-8"), headers=headers)
            urllib.request.urlopen(req, timeout=5).read()
        except Exception as e:  # network or server problems must not affect the app
            print("ntfy failed:", e, flush=True)

    threading.Thread(target=send, daemon=True).start()


def is_complete(r):
    return r["amount"] > 0 and r["description"].strip() != ""


def row_to_dict(r):
    return {
        "id": r["id"],
        "description": r["description"],
        "amount": r["amount"],
        "sign": r["sign"],
        "paid": bool(r["paid"]),
        "recurring": bool(r["recurring"]),
        "end_date": r["end_date"] or "",
    }


def reset_recurring():
    """Recurring items that were paid in an earlier month become unpaid again."""
    today = date.today()
    db().execute(
        "UPDATE items SET paid = 0 WHERE recurring = 1 AND paid = 1 "
        "AND (paid_month IS NULL OR paid_month != ?) "
        "AND (end_date IS NULL OR end_date = '' OR end_date >= ?)",
        (today.strftime("%Y-%m"), today.isoformat()),
    )
    db().commit()


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/state")
def state():
    reset_recurring()
    items = [row_to_dict(r) for r in db().execute("SELECT * FROM items ORDER BY id DESC")]
    names = {r["key"]: r["value"] for r in db().execute("SELECT * FROM settings")}
    return jsonify(items=items, name_a=names["name_a"], name_b=names["name_b"])


@app.route("/api/items", methods=["POST"])
def add_item():
    cur = db().execute("INSERT INTO items (description, amount, sign) VALUES ('', 0, 1)")
    db().commit()
    r = db().execute("SELECT * FROM items WHERE id = ?", (cur.lastrowid,)).fetchone()
    return jsonify(row_to_dict(r))


@app.route("/api/items/<int:item_id>", methods=["PATCH"])
def update_item(item_id):
    data = request.get_json(force=True)
    fields, values = [], []
    if "description" in data:
        fields.append("description = ?")
        values.append(str(data["description"])[:200])
    if "amount" in data:
        try:
            amt = max(0.0, float(data["amount"]))
        except (TypeError, ValueError):
            amt = 0.0
        fields.append("amount = ?")
        values.append(amt)
    if "sign" in data:
        fields.append("sign = ?")
        values.append(1 if int(data["sign"]) >= 0 else -1)
    if "recurring" in data:
        fields.append("recurring = ?")
        values.append(1 if data["recurring"] else 0)
    if "end_date" in data:
        try:
            ed = date.fromisoformat(str(data["end_date"])).isoformat() if data["end_date"] else None
        except ValueError:
            ed = None
        fields.append("end_date = ?")
        values.append(ed)
    if "paid" in data:
        fields.append("paid = ?")
        values.append(1 if data["paid"] else 0)
        fields.append("paid_month = ?")
        values.append(date.today().strftime("%Y-%m") if data["paid"] else None)
    if fields:
        db().execute(f"UPDATE items SET {', '.join(fields)} WHERE id = ?", (*values, item_id))
        db().commit()
        # A new line starts blank, so it counts as "added" only once it has
        # both a description and an amount.
        r = db().execute("SELECT * FROM items WHERE id = ?", (item_id,)).fetchone()
        if r and not r["logged"] and r["amount"] > 0 and r["description"].strip():
            log_event("added", r)
            notify("Added", r, "heavy_plus_sign")
            db().execute("UPDATE items SET logged = 1 WHERE id = ?", (item_id,))
            db().commit()
        if "paid" in data and r and is_complete(r):
            if data["paid"]:
                notify("Paid", r, "white_check_mark")
            else:
                notify("Unmarked as paid", r, "leftwards_arrow_with_hook")
    return jsonify(ok=True)


@app.route("/api/items/<int:item_id>", methods=["DELETE"])
def delete_item(item_id):
    r = db().execute("SELECT * FROM items WHERE id = ?", (item_id,)).fetchone()
    db().execute("DELETE FROM items WHERE id = ?", (item_id,))
    db().commit()
    if r and r["logged"]:
        log_event("removed", r)
        notify("Deleted", r, "wastebasket")
    return jsonify(ok=True)


@app.route("/api/names", methods=["PUT"])
def set_names():
    data = request.get_json(force=True)
    for key in ("name_a", "name_b"):
        if key in data:
            val = str(data[key]).strip()[:30] or ("Person A" if key == "name_a" else "Person B")
            db().execute("UPDATE settings SET value = ? WHERE key = ?", (val, key))
    db().commit()
    return jsonify(ok=True)


@app.route("/log")
def log_page():
    return render_template("log.html")


@app.route("/api/log")
def read_log():
    """Read-only view of the history file, newest first."""
    entries = []
    try:
        with open(LOG_PATH, newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                try:
                    entries.append({
                        "time": row["timestamp_utc"],
                        "action": row["action"],
                        "description": row["description"],
                        "amount": float(row["amount"]),
                        "type": row["type"],
                        "monthly": row["monthly"] == "yes",
                    })
                except (KeyError, TypeError, ValueError):
                    continue  # skip rows that were hand-edited badly
    except FileNotFoundError:
        pass
    return jsonify(entries=entries[::-1][:1000])


@app.route("/sw.js")
def service_worker():
    resp = send_from_directory(app.static_folder, "sw.js", mimetype="application/javascript")
    resp.headers["Cache-Control"] = "no-cache"
    return resp


@app.route("/api/push/key")
def push_key():
    return jsonify(key=VAPID_PUBLIC)


@app.route("/api/push/subscribe", methods=["POST"])
def push_subscribe():
    data = request.get_json(force=True)
    endpoint = str(data.get("endpoint", ""))
    keys = data.get("keys") or {}
    if not endpoint.startswith("https://") or not keys.get("p256dh") or not keys.get("auth"):
        return jsonify(error="bad subscription"), 400
    is_new = db().execute("SELECT 1 FROM push_subs WHERE endpoint = ?", (endpoint,)).fetchone() is None
    db().execute(
        "INSERT OR REPLACE INTO push_subs (endpoint, p256dh, auth) VALUES (?, ?, ?)",
        (endpoint, str(keys["p256dh"]), str(keys["auth"])),
    )
    db().commit()
    if is_new:  # confirm to the person that it works
        send_push([{"endpoint": endpoint, "p256dh": keys["p256dh"], "auth": keys["auth"]}],
                  "Notifications are on for this device.")
    return jsonify(ok=True)


@app.route("/api/push/unsubscribe", methods=["POST"])
def push_unsubscribe():
    data = request.get_json(force=True)
    db().execute("DELETE FROM push_subs WHERE endpoint = ?", (str(data.get("endpoint", "")),))
    db().commit()
    return jsonify(ok=True)


@app.route("/manifest.webmanifest")
def manifest():
    return jsonify(
        name="Debt Tracker",
        short_name="Debts",
        start_url="/",
        display="standalone",
        background_color="#1a1918",
        theme_color="#1a1918",
        icons=[
            {"src": "/static/icon-180.png", "sizes": "180x180", "type": "image/png"},
            {"src": "/static/icon-512.png", "sizes": "512x512", "type": "image/png"},
        ],
    )


init_db()
VAPID_PUBLIC = init_vapid()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=8000)
