"""
database.py
Handles SQLite connection, schema creation, and demo data seeding
for the Narrecosystem student portal.

All content here is placeholder/demo data invented for this build —
none of it is copied from any real roster or source.
"""

import os
import sqlite3
import time
from pathlib import Path
from werkzeug.security import generate_password_hash

# On Render's free tier, the local filesystem is wiped on every restart or
# spin-down, so the database resets constantly. Fix: attach a Persistent
# Disk in the Render dashboard (e.g. mounted at /var/data), then set the
# DB_PATH environment variable to /var/data/portal.db for that service.
# Locally, DB_PATH is unset, so this just falls back to a file next to
# this script, same as before — no setup needed for local development.
DB_PATH = Path(os.environ.get("DB_PATH", Path(__file__).parent / "portal.db"))

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    phone TEXT UNIQUE NOT NULL,
    password_hash TEXT NOT NULL,
    name TEXT NOT NULL,
    role TEXT NOT NULL CHECK(role IN ('admin','moderator','student')),
    reg_code TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS courses (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tag TEXT NOT NULL,
    code TEXT NOT NULL,
    title TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS topics (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    course_id INTEGER NOT NULL REFERENCES courses(id),
    position INTEGER NOT NULL,
    text TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS assignments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tag TEXT NOT NULL,
    title TEXT NOT NULL,
    description TEXT NOT NULL,
    course_tag TEXT NOT NULL,
    due_date INTEGER NOT NULL,
    created_by TEXT NOT NULL,
    created_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS submissions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    assignment_id INTEGER NOT NULL REFERENCES assignments(id),
    student_id INTEGER NOT NULL REFERENCES users(id),
    text TEXT NOT NULL,
    submitted_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS tests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tag TEXT NOT NULL,
    title TEXT NOT NULL,
    course_tag TEXT NOT NULL,
    due_date INTEGER NOT NULL,
    created_by TEXT NOT NULL,
    created_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS questions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    test_id INTEGER NOT NULL REFERENCES tests(id),
    position INTEGER NOT NULL,
    text TEXT NOT NULL,
    option_a TEXT NOT NULL,
    option_b TEXT NOT NULL,
    option_c TEXT,
    option_d TEXT,
    correct_index INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS attempts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    test_id INTEGER NOT NULL REFERENCES tests(id),
    student_id INTEGER NOT NULL REFERENCES users(id),
    score REAL NOT NULL,
    submitted_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS attempt_answers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    attempt_id INTEGER NOT NULL REFERENCES attempts(id),
    question_id INTEGER NOT NULL REFERENCES questions(id),
    selected_index INTEGER
);

-- Faculty/Department/Level are hardcoded in faculties_data.py, not
-- stored here. Materials reference them by slug (e.g. "arts",
-- "department-of-english") so admin manages materials within that
-- fixed structure, not the structure itself.
CREATE TABLE IF NOT EXISTS materials (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    faculty_slug TEXT NOT NULL,
    department_slug TEXT NOT NULL,
    level INTEGER NOT NULL,
    title TEXT NOT NULL,
    link TEXT,
    notes TEXT,
    uploaded_by TEXT NOT NULL,
    uploaded_at INTEGER NOT NULL,
    updated_by TEXT,
    updated_at INTEGER
);

CREATE TABLE IF NOT EXISTS announcements (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    body TEXT NOT NULL,
    pinned INTEGER NOT NULL DEFAULT 0,
    posted_by TEXT NOT NULL,
    posted_by_role TEXT NOT NULL DEFAULT 'admin',
    posted_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS announcement_comments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    announcement_id INTEGER NOT NULL REFERENCES announcements(id),
    user_id INTEGER NOT NULL REFERENCES users(id),
    name TEXT NOT NULL,
    role TEXT NOT NULL,
    text TEXT NOT NULL,
    ts INTEGER NOT NULL,
    parent_id INTEGER REFERENCES announcement_comments(id)
);

CREATE TABLE IF NOT EXISTS announcement_comment_reactions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    comment_id INTEGER NOT NULL REFERENCES announcement_comments(id),
    user_id INTEGER NOT NULL REFERENCES users(id),
    reaction TEXT NOT NULL,
    ts INTEGER NOT NULL,
    UNIQUE(comment_id, user_id)
);

-- Socials: personal write-ups any logged-in user can post, with
-- comments and lightweight emoji reactions (one reaction per user
-- per post — picking a new one replaces the old one).
CREATE TABLE IF NOT EXISTS posts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id),
    name TEXT NOT NULL,
    role TEXT NOT NULL,
    title TEXT NOT NULL,
    body TEXT NOT NULL,
    posted_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS post_comments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    post_id INTEGER NOT NULL REFERENCES posts(id),
    user_id INTEGER NOT NULL REFERENCES users(id),
    name TEXT NOT NULL,
    role TEXT NOT NULL,
    text TEXT NOT NULL,
    ts INTEGER NOT NULL,
    parent_id INTEGER REFERENCES post_comments(id)
);

CREATE TABLE IF NOT EXISTS post_comment_reactions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    comment_id INTEGER NOT NULL REFERENCES post_comments(id),
    user_id INTEGER NOT NULL REFERENCES users(id),
    reaction TEXT NOT NULL,
    ts INTEGER NOT NULL,
    UNIQUE(comment_id, user_id)
);

CREATE TABLE IF NOT EXISTS post_reactions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    post_id INTEGER NOT NULL REFERENCES posts(id),
    user_id INTEGER NOT NULL REFERENCES users(id),
    reaction TEXT NOT NULL,
    ts INTEGER NOT NULL,
    UNIQUE(post_id, user_id)
);
"""

# Generic, invented demo data only — no names/IDs sourced from any real roster.
DEMO_STUDENTS = [
    ("Student One", "08010000001"),
    ("Student Two", "08010000002"),
    ("Student Three", "08010000003"),
    ("Student Four", "08010000004"),
    ("Student Five", "08010000005"),
    ("Student Six", "08010000006"),
]

DEMO_COURSES = [
    {
        "code": "GEN 101",
        "title": "Foundations of Web Science",
        "topics": [
            "Introduction to the web and browsers",
            "HTML structure and semantics",
            "CSS layout and styling",
            "Basic JavaScript",
            "Forms and accessibility",
        ],
    },
    {
        "code": "GEN 114",
        "title": "Data and Statistics I",
        "topics": [
            "Descriptive statistics",
            "Probability basics",
            "Sampling methods",
            "Introduction to distributions",
        ],
    },
]


class Row:
    """A minimal read-only row object supporting both row['col'] and
    row[0] access — a drop-in stand-in for sqlite3.Row that works
    regardless of which underlying driver produced the row. Needed
    because libsql's Connection object doesn't support row_factory."""

    __slots__ = ("_cols", "_vals")

    def __init__(self, cols, vals):
        self._cols = cols
        self._vals = vals

    def __getitem__(self, key):
        if isinstance(key, str):
            return self._vals[self._cols.index(key)]
        return self._vals[key]

    def keys(self):
        return list(self._cols)

    def __iter__(self):
        return iter(self._vals)

    def __len__(self):
        return len(self._vals)

    def __repr__(self):
        return f"<Row {dict(zip(self._cols, self._vals))}>"


class _WrappedCursor:
    """Wraps a raw DB-API cursor so fetchone()/fetchall() always return
    Row objects with column-name access, on both sqlite3 and libsql."""

    def __init__(self, cursor):
        self._cursor = cursor

    def _columns(self):
        return [d[0] for d in self._cursor.description] if self._cursor.description else []

    def fetchone(self):
        row = self._cursor.fetchone()
        return None if row is None else Row(self._columns(), row)

    def fetchall(self):
        cols = self._columns()
        return [Row(cols, r) for r in self._cursor.fetchall()]

    def __getattr__(self, name):
        # lastrowid, rowcount, etc. pass straight through to the real cursor
        return getattr(self._cursor, name)


class _WrappedConnection:
    """Wraps a raw sqlite3/libsql connection so g.db.execute(...) always
    returns rows with column-name access, without depending on
    row_factory (which libsql's Connection doesn't support)."""

    def __init__(self, conn):
        self._conn = conn

    def execute(self, *args, **kwargs):
        return _WrappedCursor(self._conn.execute(*args, **kwargs))

    def __getattr__(self, name):
        # commit, close, executescript, etc. pass straight through
        return getattr(self._conn, name)


def get_db():
    """Connects to Turso (a free hosted SQLite-compatible database) when
    TURSO_DATABASE_URL is set — this is how the app avoids Render's
    ephemeral filesystem entirely, at $0 cost. Falls back to a plain local
    SQLite file otherwise, so local development needs zero setup."""
    turso_url = os.environ.get("TURSO_DATABASE_URL")
    if turso_url:
        import libsql  # only required when actually using Turso
        conn = libsql.connect(database=turso_url, auth_token=os.environ.get("TURSO_AUTH_TOKEN"))
    else:
        conn = sqlite3.connect(DB_PATH)
        conn.execute("PRAGMA foreign_keys = ON")
    return _WrappedConnection(conn)


def _run_schema(conn):
    """Runs the full CREATE TABLE script. Uses executescript when available
    (plain sqlite3); some remote-database drivers don't support running
    multiple statements in one call, so this falls back to running each
    statement separately in that case."""
    try:
        conn.executescript(SCHEMA)
    except AttributeError:
        for statement in SCHEMA.split(";"):
            statement = statement.strip()
            if statement:
                conn.execute(statement)
    conn.commit()


def init_db():
    first_time = not DB_PATH.exists() and not os.environ.get("TURSO_DATABASE_URL")
    conn = get_db()
    _run_schema(conn)
    _migrate(conn)

    if first_time or conn.execute("SELECT COUNT(*) AS c FROM users").fetchone()["c"] == 0:
        _seed(conn)

    conn.close()


def _migrate(conn):
    """Lightweight migration for databases created before the
    posted_by_role column / comments / removed chat table / comment
    replies & reactions existed. Safe to run every startup — each step
    is guarded."""
    cols = [row["name"] for row in conn.execute("PRAGMA table_info(announcements)").fetchall()]
    if "posted_by_role" not in cols:
        conn.execute("ALTER TABLE announcements ADD COLUMN posted_by_role TEXT NOT NULL DEFAULT 'admin'")

    for table in ("announcement_comments", "post_comments"):
        cols = [row["name"] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()]
        if cols and "parent_id" not in cols:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN parent_id INTEGER")

    # Drop the old class-chat table if it exists from a previous version.
    conn.execute("DROP TABLE IF EXISTS messages")
    conn.commit()


def _seed(conn):
    now = int(time.time())

    # Admin account — the only admin login for this portal. Reads from
    # ADMIN_PHONE / ADMIN_PASSWORD environment variables when set (use this
    # on Render, so the real password never sits in your GitHub history),
    # falling back to the original dev values for local development.
    admin_phone = os.environ.get("ADMIN_PHONE", "08112180958")
    admin_password = os.environ.get("ADMIN_PASSWORD", "Ogunjirin_240707")
    conn.execute(
        "INSERT INTO users (phone, password_hash, name, role, reg_code) VALUES (?,?,?,?,?)",
        (admin_phone, generate_password_hash(admin_password), "Portal Admin", "admin", "ADM/26/0001"),
    )

    for i, (name, phone) in enumerate(DEMO_STUDENTS, start=1):
        reg_code = f"STU/26/{i:04d}"
        conn.execute(
            "INSERT INTO users (phone, password_hash, name, role, reg_code) VALUES (?,?,?,?,?)",
            (phone, generate_password_hash("student123"), name, "student", reg_code),
        )

    for i, c in enumerate(DEMO_COURSES, start=1):
        cur = conn.execute(
            "INSERT INTO courses (tag, code, title) VALUES (?,?,?)",
            (f"CRS/26/{i:04d}", c["code"], c["title"]),
        )
        course_id = cur.lastrowid
        for pos, topic in enumerate(c["topics"], start=1):
            conn.execute(
                "INSERT INTO topics (course_id, position, text) VALUES (?,?,?)",
                (course_id, pos, topic),
            )

    conn.execute(
        "INSERT INTO announcements (title, body, pinned, posted_by, posted_by_role, posted_at) VALUES (?,?,?,?,?,?)",
        (
            "Welcome to the portal",
            "This is a demo announcement. Admins and moderators can post real ones from the Announcements page.",
            1,
            "Portal Admin",
            "admin",
            now,
        ),
    )

    conn.commit()
