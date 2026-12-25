"""Workspace storage for Machine-Failure Triage.

SQLite through the standard library, so the demo runs anywhere with
no install step. Every tenant-owned row carries workspace_id and
every query below is scoped by it — that scoping is the tenant
isolation boundary, and tests check it directly.

On Vercel's free tier the database file sits in /tmp and resets
between cold starts. That is fine for a labelled demo; a paying
deployment needs managed Postgres. Set TRIAGE_DB to choose the file.
"""

import base64
import hashlib
import json
import hmac
import os
import secrets
import sqlite3
import time

PLANS = {
    # plan name: (machines, runs kept, price label)
    "starter": (3, 500, "Demo"),
    "growth": (25, 10000, "Planned"),
    "plant": (200, 100000, "Planned"),
}
ROLES = ("admin", "operator", "viewer")
DEMO_API_KEY = "mft_demo_key_for_local_evaluation_only"
DEMO_PASSWORD = "demo1234"

SCHEMA = """
CREATE TABLE IF NOT EXISTS workspaces (
    id INTEGER PRIMARY KEY, name TEXT NOT NULL,
    plan TEXT NOT NULL DEFAULT 'starter', created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY, workspace_id INTEGER NOT NULL,
    email TEXT NOT NULL UNIQUE, password_hash TEXT NOT NULL,
    role TEXT NOT NULL, created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL,
    csrf TEXT NOT NULL, expires_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS machines (
    id INTEGER PRIMARY KEY, workspace_id INTEGER NOT NULL,
    name TEXT NOT NULL, line TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY, workspace_id INTEGER NOT NULL,
    machine_id INTEGER, type TEXT NOT NULL, air REAL NOT NULL,
    process REAL NOT NULL, rpm REAL NOT NULL, torque REAL NOT NULL,
    wear REAL NOT NULL, score REAL NOT NULL, band TEXT NOT NULL,
    source TEXT NOT NULL, created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS work_orders (
    id INTEGER PRIMARY KEY, workspace_id INTEGER NOT NULL,
    run_id INTEGER NOT NULL, title TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'open', assignee TEXT NOT NULL DEFAULT '',
    outcome TEXT NOT NULL DEFAULT '', created_at REAL NOT NULL,
    updated_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS audit (
    id INTEGER PRIMARY KEY, workspace_id INTEGER NOT NULL,
    actor TEXT NOT NULL, action TEXT NOT NULL, detail TEXT NOT NULL,
    created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS api_keys (
    id INTEGER PRIMARY KEY, workspace_id INTEGER NOT NULL,
    key_hash TEXT NOT NULL UNIQUE, label TEXT NOT NULL,
    created_at REAL NOT NULL);
"""


def db_path():
    if os.environ.get("TRIAGE_DB"):
        return os.environ["TRIAGE_DB"]
    if os.environ.get("VERCEL"):
        return "/tmp/triage.db"  # ephemeral on the free tier, demo only
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "triage.db")


def connect(path=None):
    conn = sqlite3.connect(path or db_path())
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(SCHEMA)
    return conn


def hash_password(password, salt=None):
    salt = salt or secrets.token_hex(16)
    digest = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt),
                            n=16384, r=8, p=1).hex()
    return f"{salt}${digest}"


def check_password(password, stored):
    try:
        salt, _ = stored.split("$", 1)
    except ValueError:
        return False
    return hmac.compare_digest(hash_password(password, salt), stored)


def hash_token(token):
    return hashlib.sha256(token.encode()).hexdigest()


def audit(conn, workspace_id, actor, action, detail):
    conn.execute(
        "INSERT INTO audit (workspace_id, actor, action, detail, created_at)"
        " VALUES (?, ?, ?, ?, ?)",
        (workspace_id, actor, action, detail, time.time()))


def create_workspace(conn, name, email, password):
    """Sign-up: a new workspace with its first admin. Returns user id."""
    now = time.time()
    cursor = conn.execute(
        "INSERT INTO workspaces (name, created_at) VALUES (?, ?)", (name, now))
    workspace_id = cursor.lastrowid
    cursor = conn.execute(
        "INSERT INTO users (workspace_id, email, password_hash, role, created_at)"
        " VALUES (?, ?, ?, 'admin', ?)",
        (workspace_id, email.lower(), hash_password(password), now))
    audit(conn, workspace_id, email, "workspace.created", name)
    conn.commit()
    return cursor.lastrowid


def add_member(conn, workspace_id, email, password, role, actor):
    if role not in ROLES:
        raise ValueError("Unknown role.")
    conn.execute(
        "INSERT INTO users (workspace_id, email, password_hash, role, created_at)"
        " VALUES (?, ?, ?, ?, ?)",
        (workspace_id, email.lower(), hash_password(password), role, time.time()))
    audit(conn, workspace_id, actor, "member.added", f"{email} as {role}")
    conn.commit()


def find_user(conn, email):
    return conn.execute("SELECT * FROM users WHERE email = ?",
                        (email.lower(),)).fetchone()


def start_session(conn, user_id):
    token = secrets.token_urlsafe(32)
    csrf = secrets.token_urlsafe(24)
    conn.execute(
        "INSERT INTO sessions (token_hash, user_id, csrf, expires_at)"
        " VALUES (?, ?, ?, ?)",
        (hash_token(token), user_id, csrf, time.time() + 7 * 24 * 3600))
    conn.commit()
    return token, csrf


def session_user(conn, token):
    if not token:
        return None
    row = conn.execute(
        "SELECT u.*, s.csrf AS csrf, w.name AS workspace_name, w.plan AS plan"
        " FROM sessions s JOIN users u ON u.id = s.user_id"
        " JOIN workspaces w ON w.id = u.workspace_id"
        " WHERE s.token_hash = ? AND s.expires_at > ?",
        (hash_token(token), time.time())).fetchone()
    return row


def end_session(conn, token):
    conn.execute("DELETE FROM sessions WHERE token_hash = ?", (hash_token(token),))
    conn.commit()


def plan_limits(conn, workspace_id):
    row = conn.execute("SELECT plan FROM workspaces WHERE id = ?",
                       (workspace_id,)).fetchone()
    return PLANS.get(row["plan"], PLANS["starter"])


def add_machine(conn, workspace_id, name, line, actor):
    max_machines, _, _ = plan_limits(conn, workspace_id)
    count = conn.execute(
        "SELECT COUNT(*) AS n FROM machines WHERE workspace_id = ?",
        (workspace_id,)).fetchone()["n"]
    if count >= max_machines:
        raise ValueError(
            f"Your plan allows {max_machines} machines. "
            "Remove one or move to a larger plan.")
    cursor = conn.execute(
        "INSERT INTO machines (workspace_id, name, line, created_at)"
        " VALUES (?, ?, ?, ?)", (workspace_id, name, line, time.time()))
    audit(conn, workspace_id, actor, "machine.added", name)
    conn.commit()
    return cursor.lastrowid


def list_machines(conn, workspace_id):
    return conn.execute(
        "SELECT * FROM machines WHERE workspace_id = ? ORDER BY id",
        (workspace_id,)).fetchall()


def get_machine(conn, workspace_id, machine_id):
    return conn.execute(
        "SELECT * FROM machines WHERE id = ? AND workspace_id = ?",
        (machine_id, workspace_id)).fetchone()


def add_run(conn, workspace_id, machine_id, run, score, band, source, actor):
    _, max_runs, _ = plan_limits(conn, workspace_id)
    count = conn.execute(
        "SELECT COUNT(*) AS n FROM runs WHERE workspace_id = ?",
        (workspace_id,)).fetchone()["n"]
    if count >= max_runs:
        raise ValueError(f"Your plan keeps {max_runs} runs; the limit is reached.")
    cursor = conn.execute(
        "INSERT INTO runs (workspace_id, machine_id, type, air, process, rpm,"
        " torque, wear, score, band, source, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (workspace_id, machine_id, run["Type"],
         float(run["Air temperature [K]"]),
         float(run["Process temperature [K]"]),
         float(run["Rotational speed [rpm]"]),
         float(run["Torque [Nm]"]), float(run["Tool wear [min]"]),
         score, band, source, time.time()))
    conn.commit()
    return cursor.lastrowid


def queue(conn, workspace_id, limit=50):
    """Runs riskiest first, with any open work order attached."""
    return conn.execute(
        "SELECT r.*, m.name AS machine_name, wo.id AS work_order_id,"
        " wo.status AS work_order_status FROM runs r"
        " LEFT JOIN machines m ON m.id = r.machine_id"
        " LEFT JOIN work_orders wo ON wo.run_id = r.id"
        " AND wo.workspace_id = r.workspace_id AND wo.status != 'done'"
        " WHERE r.workspace_id = ? ORDER BY r.score DESC, r.id LIMIT ?",
        (workspace_id, limit)).fetchall()


def get_run(conn, workspace_id, run_id):
    return conn.execute(
        "SELECT * FROM runs WHERE id = ? AND workspace_id = ?",
        (run_id, workspace_id)).fetchone()


def create_work_order(conn, workspace_id, run_id, title, assignee, actor):
    if get_run(conn, workspace_id, run_id) is None:
        raise ValueError("That run is not in your workspace.")
    now = time.time()
    cursor = conn.execute(
        "INSERT INTO work_orders (workspace_id, run_id, title, assignee,"
        " created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
        (workspace_id, run_id, title, assignee, now, now))
    audit(conn, workspace_id, actor, "work_order.created", title)
    conn.commit()
    return cursor.lastrowid


def list_work_orders(conn, workspace_id):
    return conn.execute(
        "SELECT wo.*, r.score AS score, r.band AS band FROM work_orders wo"
        " JOIN runs r ON r.id = wo.run_id WHERE wo.workspace_id = ?"
        " ORDER BY wo.status = 'done', r.score DESC",
        (workspace_id,)).fetchall()


def update_work_order(conn, workspace_id, order_id, status, outcome, actor):
    if status not in ("open", "in_progress", "done"):
        raise ValueError("Unknown status.")
    cursor = conn.execute(
        "UPDATE work_orders SET status = ?, outcome = ?, updated_at = ?"
        " WHERE id = ? AND workspace_id = ?",
        (status, outcome, time.time(), order_id, workspace_id))
    if cursor.rowcount == 0:
        raise ValueError("That work order is not in your workspace.")
    audit(conn, workspace_id, actor, "work_order.updated",
          f"#{order_id} -> {status}")
    conn.commit()


def history(conn, workspace_id, limit=50):
    return conn.execute(
        "SELECT * FROM audit WHERE workspace_id = ? ORDER BY id DESC LIMIT ?",
        (workspace_id, limit)).fetchall()


def dashboard_counts(conn, workspace_id):
    def one(sql):
        return conn.execute(sql, (workspace_id,)).fetchone()["n"]
    return {
        "machines": one("SELECT COUNT(*) AS n FROM machines WHERE workspace_id = ?"),
        "runs": one("SELECT COUNT(*) AS n FROM runs WHERE workspace_id = ?"),
        "inspect_first": one(
            "SELECT COUNT(*) AS n FROM runs WHERE workspace_id = ?"
            " AND band = 'Inspect first'"),
        "open_orders": one(
            "SELECT COUNT(*) AS n FROM work_orders WHERE workspace_id = ?"
            " AND status != 'done'"),
        "done_orders": one(
            "SELECT COUNT(*) AS n FROM work_orders WHERE workspace_id = ?"
            " AND status = 'done'"),
    }


def list_members(conn, workspace_id):
    return conn.execute(
        "SELECT email, role, created_at FROM users WHERE workspace_id = ?"
        " ORDER BY id", (workspace_id,)).fetchall()


def set_api_key(conn, workspace_id, actor, key=None):
    """Replace the workspace API key. Returns the plain key once."""
    key = key or ("mft_" + secrets.token_urlsafe(24))
    conn.execute("DELETE FROM api_keys WHERE workspace_id = ?", (workspace_id,))
    conn.execute(
        "INSERT INTO api_keys (workspace_id, key_hash, label, created_at)"
        " VALUES (?, ?, 'default', ?)",
        (workspace_id, hash_token(key), time.time()))
    audit(conn, workspace_id, actor, "api_key.rotated", "default key replaced")
    conn.commit()
    return key


def workspace_for_api_key(conn, key):
    if not key:
        return None
    row = conn.execute(
        "SELECT workspace_id FROM api_keys WHERE key_hash = ?",
        (hash_token(key),)).fetchone()
    return row["workspace_id"] if row else None


def seed_demo(conn, score_fn, band_fn):
    """One labelled demo workspace, created once per database file."""
    if conn.execute("SELECT COUNT(*) AS n FROM workspaces").fetchone()["n"]:
        return
    admin_id = create_workspace(conn, "Demo Plant (synthetic data)",
                                "admin@demo.local", DEMO_PASSWORD)
    workspace_id = conn.execute(
        "SELECT workspace_id FROM users WHERE id = ?", (admin_id,)
    ).fetchone()["workspace_id"]
    add_member(conn, workspace_id, "operator@demo.local", DEMO_PASSWORD,
               "operator", "seed")
    add_member(conn, workspace_id, "viewer@demo.local", DEMO_PASSWORD,
               "viewer", "seed")
    machines = [add_machine(conn, workspace_id, name, line, "seed")
                for name, line in [("Mill A", "Line 1"), ("Mill B", "Line 1"),
                                   ("Lathe C", "Line 2")]]
    samples = [
        ("L", 300, 307, 1200, 65, 220), ("M", 298, 310, 1500, 40, 100),
        ("L", 301, 308, 1150, 58, 205), ("H", 297, 311, 1700, 30, 60),
        ("M", 299, 309, 1400, 48, 150), ("L", 300, 306, 1100, 62, 240),
        ("M", 298, 312, 1600, 35, 80), ("H", 296, 310, 1800, 28, 45),
    ]
    run_ids = []
    for i, (kind, air, process, rpm, torque, wear) in enumerate(samples):
        run = {"Type": kind, "Air temperature [K]": air,
               "Process temperature [K]": process,
               "Rotational speed [rpm]": rpm, "Torque [Nm]": torque,
               "Tool wear [min]": wear}
        score = score_fn(run)
        run_ids.append(add_run(conn, workspace_id, machines[i % 3], run,
                               score, band_fn(score)[0], "demo seed", "seed"))
    riskiest = queue(conn, workspace_id, limit=1)[0]
    create_work_order(conn, workspace_id, riskiest["id"],
                      "Inspect riskiest demo run", "operator@demo.local", "seed")
    set_api_key(conn, workspace_id, "seed", key=DEMO_API_KEY)
    audit(conn, workspace_id, "seed", "demo.seeded",
          "Synthetic demo workspace, not a customer")
    conn.commit()


DEMO_SESSION_SECRET = "demo-only-change-me"


def _is_production():
    return (os.environ.get("VERCEL_ENV") == "production"
            or os.environ.get("APP_ENV") == "production")


def _session_secret():
    secret = os.environ.get("SESSION_SECRET", "")
    if _is_production():
        # Fail closed: with no real secret, anyone who read this code
        # could forge a session for the public demo accounts.
        if len(secret) < 32 or secret == DEMO_SESSION_SECRET:
            raise RuntimeError(
                "SESSION_SECRET must be set to a random value of at "
                "least 32 characters in production")
        return secret.encode()
    return (secret or DEMO_SESSION_SECRET).encode()


def make_session_token(user_id):
    """Signed, stateless session: serverless instances do not share
    a filesystem, so a session row in SQLite would vanish between
    requests on the hosted demo."""
    payload = {"uid": user_id, "csrf": secrets.token_urlsafe(24),
               "exp": int(time.time()) + 7 * 24 * 3600}
    body = base64.urlsafe_b64encode(
        json.dumps(payload).encode()).decode().rstrip("=")
    signature = hmac.new(_session_secret(), body.encode(),
                         hashlib.sha256).hexdigest()
    return f"{body}.{signature}", payload["csrf"]


def read_session_token(conn, token):
    if not token or "." not in token:
        return None
    body, signature = token.rsplit(".", 1)
    try:
        secret = _session_secret()
    except RuntimeError:
        return None
    expected = hmac.new(secret, body.encode(),
                        hashlib.sha256).hexdigest()
    if not hmac.compare_digest(signature, expected):
        return None
    try:
        payload = json.loads(base64.urlsafe_b64decode(
            body + "=" * (-len(body) % 4)))
    except (ValueError, UnicodeDecodeError):
        return None
    if payload.get("exp", 0) < time.time():
        return None
    row = conn.execute(
        "SELECT u.*, w.name AS workspace_name, w.plan AS plan"
        " FROM users u JOIN workspaces w ON w.id = u.workspace_id"
        " WHERE u.id = ?", (payload.get("uid"),)).fetchone()
    if row is None:
        return None
    user = dict(row)
    user["csrf"] = payload.get("csrf", "")
    return user
