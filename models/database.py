"""SQLite data layer (users, settings, family links/messages, location history, resets, assistant, eval, usability)."""
import json
import sqlite3
import time
from contextlib import contextmanager
from typing import Dict, List, Optional

_DB_PATH = "blind_navigation.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT UNIQUE NOT NULL,
    password_hash TEXT NOT NULL,
    email TEXT,
    role TEXT NOT NULL DEFAULT 'user',          -- 'user' (visually impaired) or 'family'
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS user_settings (
    user_id INTEGER PRIMARY KEY REFERENCES users(id),
    preferred_name TEXT DEFAULT '',
    voice_speed REAL DEFAULT 1.0,
    voice_volume REAL DEFAULT 1.0,
    user_mode TEXT DEFAULT 'standard',          -- 'concise' | 'standard' | 'detailed'
    encouragement INTEGER DEFAULT 1,
    high_contrast INTEGER DEFAULT 0,
    audio_alerts INTEGER DEFAULT 1,
    conf_threshold REAL DEFAULT 0.35,
    camera_hfov REAL DEFAULT 70.0
);
CREATE TABLE IF NOT EXISTS family_links (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id),
    family_user_id INTEGER NOT NULL REFERENCES users(id),
    relation TEXT DEFAULT 'family',
    status TEXT NOT NULL DEFAULT 'accepted',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(user_id, family_user_id)
);
CREATE TABLE IF NOT EXISTS family_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sender_id INTEGER NOT NULL REFERENCES users(id),
    recipient_id INTEGER NOT NULL REFERENCES users(id),
    text TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS location_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id),
    lat REAL NOT NULL,
    lng REAL NOT NULL,
    accuracy REAL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS password_resets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id),
    token_hash TEXT UNIQUE NOT NULL,
    expires_at REAL NOT NULL,
    used_at REAL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS assistant_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id),
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    agent TEXT DEFAULT 'router',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS evaluation_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER REFERENCES users(id),
    name TEXT NOT NULL,
    detector TEXT NOT NULL,
    metrics_json TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS usability_feedback (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER REFERENCES users(id),
    scenario TEXT NOT NULL,
    lighting TEXT NOT NULL,
    clarity_rating INTEGER NOT NULL,
    latency_rating INTEGER NOT NULL,
    safety_rating INTEGER NOT NULL,
    false_alert_count INTEGER NOT NULL DEFAULT 0,
    notes TEXT DEFAULT '',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
"""

_SETTINGS_MIGRATIONS = [
    ("high_contrast", "INTEGER DEFAULT 0"),
    ("audio_alerts", "INTEGER DEFAULT 1"),
    ("conf_threshold", "REAL DEFAULT 0.35"),
    ("camera_hfov", "REAL DEFAULT 70.0"),
]


def configure(path: str) -> None:
    global _DB_PATH
    _DB_PATH = path


@contextmanager
def connect():
    conn = sqlite3.connect(_DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db() -> None:
    with connect() as c:
        c.executescript(SCHEMA)
        cols = {row["name"] for row in c.execute("PRAGMA table_info(user_settings)").fetchall()}
        for col, ddl in _SETTINGS_MIGRATIONS:
            if col not in cols:
                c.execute(f"ALTER TABLE user_settings ADD COLUMN {col} {ddl}")


# ---------- users & settings ----------
def create_user(username, password_hash, email=None, role="user"):
    with connect() as c:
        cur = c.execute(
            "INSERT INTO users (username, password_hash, email, role) VALUES (?,?,?,?)",
            (username, password_hash, email, role),
        )
        uid = cur.lastrowid
        c.execute("INSERT INTO user_settings (user_id) VALUES (?)", (uid,))
        return uid


def get_user_by_username(username):
    with connect() as c:
        row = c.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
        return dict(row) if row else None


def get_user(user_id):
    with connect() as c:
        row = c.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
        return dict(row) if row else None


def update_password_hash(user_id: int, password_hash: str) -> None:
    with connect() as c:
        c.execute("UPDATE users SET password_hash=? WHERE id=?", (password_hash, user_id))


def get_settings(user_id):
    with connect() as c:
        row = c.execute("SELECT * FROM user_settings WHERE user_id=?", (user_id,)).fetchone()
        return dict(row) if row else {}


ALLOWED_SETTINGS = {
    "preferred_name",
    "voice_speed",
    "voice_volume",
    "user_mode",
    "encouragement",
    "high_contrast",
    "audio_alerts",
    "conf_threshold",
    "camera_hfov",
}


def update_settings(user_id, **fields):
    fields = {k: v for k, v in fields.items() if k in ALLOWED_SETTINGS}
    if not fields:
        return
    sets = ", ".join(f"{k}=?" for k in fields)
    with connect() as c:
        c.execute(f"UPDATE user_settings SET {sets} WHERE user_id=?", (*fields.values(), user_id))


# ---------- password reset ----------
def create_reset_token(user_id: int, token_hash: str, ttl_seconds: int = 1800) -> None:
    expires = time.time() + ttl_seconds
    with connect() as c:
        c.execute(
            "INSERT INTO password_resets (user_id, token_hash, expires_at) VALUES (?,?,?)",
            (user_id, token_hash, expires),
        )


def consume_reset_token(token_hash: str) -> Optional[int]:
    now = time.time()
    with connect() as c:
        row = c.execute(
            "SELECT * FROM password_resets WHERE token_hash=? AND used_at IS NULL AND expires_at >= ?",
            (token_hash, now),
        ).fetchone()
        if not row:
            return None
        c.execute("UPDATE password_resets SET used_at=? WHERE id=?", (now, row["id"]))
        return int(row["user_id"])


# ---------- family accounts & messages ----------
def link_family(user_id: int, family_user_id: int, relation: str = "family") -> Dict:
    with connect() as c:
        c.execute(
            """INSERT OR IGNORE INTO family_links (user_id, family_user_id, relation, status)
               VALUES (?,?,?,'accepted')""",
            (user_id, family_user_id, relation),
        )
        row = c.execute(
            "SELECT * FROM family_links WHERE user_id=? AND family_user_id=?",
            (user_id, family_user_id),
        ).fetchone()
        return dict(row)


def unlink_family(user_id: int, peer_id: int) -> None:
    with connect() as c:
        c.execute(
            "DELETE FROM family_links WHERE (user_id=? AND family_user_id=?) OR (user_id=? AND family_user_id=?)",
            (user_id, peer_id, peer_id, user_id),
        )


def request_family_link(user_id: int, peer_id: int, relation: str) -> Dict:
    with connect() as c:
        c.execute("BEGIN IMMEDIATE")
        existing = c.execute(
            """SELECT * FROM family_links
               WHERE (user_id=? AND family_user_id=?) OR (user_id=? AND family_user_id=?)""",
            (user_id, peer_id, peer_id, user_id),
        ).fetchone()
        if existing:
            return dict(existing)
        cur = c.execute(
            "INSERT INTO family_links (user_id, family_user_id, relation, status) VALUES (?,?,?,'pending')",
            (user_id, peer_id, relation),
        )
        return dict(c.execute("SELECT * FROM family_links WHERE id=?", (cur.lastrowid,)).fetchone())


def accept_family_link(user_id: int, peer_id: int) -> bool:
    with connect() as c:
        result = c.execute(
            "UPDATE family_links SET status='accepted' WHERE user_id=? AND family_user_id=? AND status='pending'",
            (peer_id, user_id),
        )
        return result.rowcount > 0


def get_family_links(user_id: int) -> List[Dict]:
    with connect() as c:
        rows = c.execute(
            """SELECT fl.*, u1.username AS user_username, u1.role AS user_role,
                      u2.username AS family_username, u2.role AS family_role
               FROM family_links fl
               JOIN users u1 ON u1.id = fl.user_id
               JOIN users u2 ON u2.id = fl.family_user_id
               WHERE fl.user_id=? OR fl.family_user_id=?
               ORDER BY fl.created_at DESC""",
            (user_id, user_id),
        ).fetchall()
        return [dict(r) for r in rows]


def is_family_linked(user_a: int, user_b: int) -> bool:
    with connect() as c:
        row = c.execute(
            """SELECT 1 FROM family_links
               WHERE status='accepted' AND ((user_id=? AND family_user_id=?) OR (user_id=? AND family_user_id=?))""",
            (user_a, user_b, user_b, user_a),
        ).fetchone()
        return row is not None


def create_family_message(sender_id: int, recipient_id: int, text: str) -> Dict:
    with connect() as c:
        cur = c.execute(
            "INSERT INTO family_messages (sender_id, recipient_id, text) VALUES (?,?,?)",
            (sender_id, recipient_id, text),
        )
        row = c.execute(
            """SELECT fm.*, s.username AS sender_username, r.username AS recipient_username
               FROM family_messages fm
               JOIN users s ON s.id = fm.sender_id
               JOIN users r ON r.id = fm.recipient_id
               WHERE fm.id=?""",
            (cur.lastrowid,),
        ).fetchone()
        return dict(row)


def list_family_messages(user_id: int, limit: int = 30) -> List[Dict]:
    with connect() as c:
        rows = c.execute(
            """SELECT fm.*, s.username AS sender_username, r.username AS recipient_username
               FROM family_messages fm
               JOIN users s ON s.id = fm.sender_id
               JOIN users r ON r.id = fm.recipient_id
               WHERE fm.sender_id=? OR fm.recipient_id=?
               ORDER BY fm.id DESC LIMIT ?""",
            (user_id, user_id, limit),
        ).fetchall()
        return [dict(r) for r in rows]


# ---------- location persistence ----------
def record_location(user_id: int, lat: float, lng: float, accuracy: Optional[float] = None) -> None:
    with connect() as c:
        c.execute(
            "INSERT INTO location_history (user_id, lat, lng, accuracy) VALUES (?,?,?,?)",
            (user_id, lat, lng, accuracy),
        )


def latest_location(user_id: int) -> Optional[Dict]:
    with connect() as c:
        row = c.execute(
            "SELECT * FROM location_history WHERE user_id=? ORDER BY id DESC LIMIT 1",
            (user_id,),
        ).fetchone()
        return dict(row) if row else None


# ---------- assistant history ----------
def add_assistant_message(user_id: int, role: str, content: str, agent: str = "router") -> None:
    with connect() as c:
        c.execute(
            "INSERT INTO assistant_history (user_id, role, content, agent) VALUES (?,?,?,?)",
            (user_id, role, content, agent),
        )


def list_assistant_messages(user_id: int, limit: int = 40) -> List[Dict]:
    with connect() as c:
        rows = c.execute(
            "SELECT * FROM assistant_history WHERE user_id=? ORDER BY id DESC LIMIT ?",
            (user_id, limit),
        ).fetchall()
        return [dict(r) for r in reversed(rows)]


# ---------- evaluation & usability ----------
def save_evaluation_run(user_id: Optional[int], name: str, detector: str, metrics: Dict) -> Dict:
    with connect() as c:
        cur = c.execute(
            "INSERT INTO evaluation_runs (user_id, name, detector, metrics_json) VALUES (?,?,?,?)",
            (user_id, name, detector, json.dumps(metrics)),
        )
        row = c.execute("SELECT * FROM evaluation_runs WHERE id=?", (cur.lastrowid,)).fetchone()
        out = dict(row)
        out["metrics"] = json.loads(out.pop("metrics_json"))
        return out


def list_evaluation_runs(limit: int = 20) -> List[Dict]:
    with connect() as c:
        rows = c.execute("SELECT * FROM evaluation_runs ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        out = []
        for r in rows:
            item = dict(r)
            item["metrics"] = json.loads(item.pop("metrics_json"))
            out.append(item)
        return out


def save_usability_feedback(
    user_id: Optional[int],
    scenario: str,
    lighting: str,
    clarity_rating: int,
    latency_rating: int,
    safety_rating: int,
    false_alert_count: int = 0,
    notes: str = "",
) -> Dict:
    with connect() as c:
        cur = c.execute(
            """INSERT INTO usability_feedback
               (user_id, scenario, lighting, clarity_rating, latency_rating, safety_rating, false_alert_count, notes)
               VALUES (?,?,?,?,?,?,?,?)""",
            (user_id, scenario, lighting, clarity_rating, latency_rating, safety_rating, false_alert_count, notes),
        )
        row = c.execute("SELECT * FROM usability_feedback WHERE id=?", (cur.lastrowid,)).fetchone()
        return dict(row)


def list_usability_feedback(limit: int = 50) -> List[Dict]:
    with connect() as c:
        rows = c.execute("SELECT * FROM usability_feedback ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]
