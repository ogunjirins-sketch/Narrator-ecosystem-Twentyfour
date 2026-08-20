"""
app.py
A small Flask student portal: assignments, tests, downloadable materials
(organised by a fixed Faculty > Department > Level structure), course
outlines, an announcement board with comments, and sign in/out.

Run with:
    pip install flask
    python app.py
Then open http://127.0.0.1:5000
"""

import os
import random
import time
from datetime import datetime
from functools import wraps
from zoneinfo import ZoneInfo

from flask import (
    Flask, render_template, request, redirect, url_for,
    session, flash, g, jsonify, abort
)
from werkzeug.security import generate_password_hash, check_password_hash

from database import init_db, get_db
from faculties_data import FACULTIES, LEVELS, get_faculty, get_department

app = Flask(__name__)
# In production (Render), set the SECRET_KEY environment variable to a long
# random string — this signs session cookies, so it must stay private.
# Locally, it falls back to a fixed dev value so nothing extra is needed.
app.secret_key = os.environ.get("SECRET_KEY", "dev-secret-key-change-me")

# All timestamps in the portal are shown in Nigeria time (WAT, UTC+1), no
# matter what timezone the actual server is running in — Render's servers
# run in UTC, which would otherwise show every time 1 hour behind.
NIGERIA_TZ = ZoneInfo("Africa/Lagos")


def parse_date_nigeria(date_str):
    """Parses a 'YYYY-MM-DD' string (e.g. a due date typed into a form) as
    midnight in Nigeria time, returning a Unix timestamp. Using time.mktime
    here instead would anchor it to the server's own timezone (UTC on
    Render), silently shifting due dates by an hour from what whoever
    typed the date actually meant."""
    naive = datetime.strptime(date_str, "%Y-%m-%d")
    return int(naive.replace(tzinfo=NIGERIA_TZ).timestamp())


# ---------------------------------------------------------------------------
# Database connection per-request
# ---------------------------------------------------------------------------

@app.before_request
def open_db():
    g.db = get_db()


@app.teardown_appcontext
def close_db(exception=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


@app.after_request
def prevent_stale_pages(response):
    """Mobile browsers are aggressive about caching pages and reusing them
    on back-navigation/reopen, which can show a snapshot from before an
    admin change — this tells every browser to always re-check with the
    server instead of showing a stale copy. Static assets (CSS/JS/images)
    are excluded so they keep caching normally, since they don't go stale
    the same way."""
    if not request.path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        response.headers["Pragma"] = "no-cache"
        response.headers["Expires"] = "0"
    return response


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def current_user():
    uid = session.get("user_id")
    if not uid:
        return None
    return g.db.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()


STAFF_ROLES = ("admin", "moderator")


def is_staff(user):
    """Admin or Moderator — both get elevated management access."""
    return bool(user) and user["role"] in STAFF_ROLES


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not current_user():
            return redirect(url_for("login"))
        return view(*args, **kwargs)
    return wrapped


def admin_required(view):
    """Admin-only. Used for anything moderators should NOT be able to do:
    managing accounts, deleting courses/materials, and all announcement
    and test management."""
    @wraps(view)
    def wrapped(*args, **kwargs):
        user = current_user()
        if not user:
            return redirect(url_for("login"))
        if user["role"] != "admin":
            flash("That action is only available to admins.", "error")
            return redirect(url_for("home"))
        return view(*args, **kwargs)
    return wrapped


def staff_required(view):
    """Admin or Moderator. Used for materials, assignments, course-outline
    editing, and posting announcements — things moderators are allowed to help with."""
    @wraps(view)
    def wrapped(*args, **kwargs):
        user = current_user()
        if not user:
            return redirect(url_for("login"))
        if user["role"] not in STAFF_ROLES:
            flash("That action is only available to admins and moderators.", "error")
            return redirect(url_for("home"))
        return view(*args, **kwargs)
    return wrapped


def new_tag(prefix):
    """Generate a registry-style tag, e.g. ASG/26/0483."""
    return f"{prefix}/26/{random.randint(100, 9999):04d}"


NAV_ACTIVE_MAP = {
    "home": "home",
    "assignments": "assignments",
    "tests": "tests",
    "take_test": "tests",
    "materials": "materials",
    "materials_faculty": "materials",
    "materials_department": "materials",
    "materials_level": "materials",
    "courses": "courses",
    "announcements": "announcements",
    "socials": "socials",
    "profile": "profile",
    "admin_students": "admin_students",
}

REACTIONS = {
    "like": "👍",
    "love": "❤️",
    "laugh": "😂",
    "wow": "😮",
    "sad": "😢",
}

# ---------------------------------------------------------------------------
# Shared comment system — used by both Announcements and Socials, so they
# get replies, reactions, and no-reload updates without duplicating the
# same logic twice. "kind" selects which set of tables to hit.
# ---------------------------------------------------------------------------

COMMENT_KINDS = {
    "announcement": {
        "parent_table": "announcements",
        "comments_table": "announcement_comments",
        "reactions_table": "announcement_comment_reactions",
        "fk": "announcement_id",
        "view_endpoint": "announcements",
    },
    "post": {
        "parent_table": "posts",
        "comments_table": "post_comments",
        "reactions_table": "post_comment_reactions",
        "fk": "post_id",
        "view_endpoint": "socials",
    },
}


def _comment_cfg(kind):
    cfg = COMMENT_KINDS.get(kind)
    if not cfg:
        abort(404)
    return cfg


def build_comment_thread(kind, parent_id):
    """Returns (top_level_comments, reaction_counts_by_comment,
    my_reaction_by_comment) for one announcement/post. Each top-level
    comment gets a 'replies' list attached (one level of nesting —
    replies-to-replies just attach to the same top-level thread, same
    as most social apps)."""
    cfg = _comment_cfg(kind)
    user = current_user()

    all_comments = g.db.execute(
        f"SELECT * FROM {cfg['comments_table']} WHERE {cfg['fk']} = ? ORDER BY ts ASC",
        (parent_id,),
    ).fetchall()

    reaction_counts = {}
    my_reaction = {}
    if all_comments:
        ids = [c["id"] for c in all_comments]
        placeholders = ",".join("?" for _ in ids)
        for r in g.db.execute(
            f"SELECT comment_id, reaction, COUNT(*) AS n FROM {cfg['reactions_table']} "
            f"WHERE comment_id IN ({placeholders}) GROUP BY comment_id, reaction", ids
        ).fetchall():
            reaction_counts.setdefault(r["comment_id"], {})[r["reaction"]] = r["n"]

        if user:
            for r in g.db.execute(
                f"SELECT comment_id, reaction FROM {cfg['reactions_table']} "
                f"WHERE comment_id IN ({placeholders}) AND user_id = ?", ids + [user["id"]]
            ).fetchall():
                my_reaction[r["comment_id"]] = r["reaction"]

    top_level = [dict(c) | {"replies": []} for c in all_comments if not c["parent_id"]]
    by_id = {c["id"]: c for c in top_level}
    for c in all_comments:
        if c["parent_id"] and c["parent_id"] in by_id:
            by_id[c["parent_id"]]["replies"].append(dict(c))

    total_count = len(all_comments)
    return top_level, reaction_counts, my_reaction, total_count


def wants_fragment():
    """True when our own JS made this request (fetch, not a plain form
    submit) — used to decide whether to return a swappable HTML fragment
    or fall back to the classic flash+redirect for non-JS clients."""
    return request.headers.get("X-Requested-With") == "fetch"


def render_comment_thread(kind, parent_id):
    cfg = _comment_cfg(kind)
    comments, reaction_counts, my_reaction, total_count = build_comment_thread(kind, parent_id)
    return render_template(
        "_comment_thread.html",
        kind=kind,
        parent_id=parent_id,
        comments=comments,
        reaction_counts=reaction_counts,
        my_reaction=my_reaction,
        total_count=total_count,
        reactions=REACTIONS,
    )


@app.route("/comments/<kind>/<int:parent_id>/partial")
@login_required
def comments_partial(kind, parent_id):
    """Returns just the comment thread HTML for one announcement/post —
    used both right after posting/reacting/deleting (so the section never
    has to reload or collapse) and by periodic polling, so new comments
    from other people show up without the person refreshing."""
    return render_comment_thread(kind, parent_id)


@app.route("/comments/<kind>/<int:parent_id>/create", methods=["POST"])
@login_required
def comment_create(kind, parent_id):
    cfg = _comment_cfg(kind)
    user = current_user()
    text = request.form.get("text", "").strip()
    raw_parent_comment_id = request.form.get("parent_comment_id", "").strip()
    parent_comment_id = int(raw_parent_comment_id) if raw_parent_comment_id.isdigit() else None

    parent = g.db.execute(f"SELECT id FROM {cfg['parent_table']} WHERE id = ?", (parent_id,)).fetchone()
    if not parent:
        if wants_fragment():
            return "Not found.", 404
        flash("Not found.", "error")
        return redirect(url_for(cfg["view_endpoint"]))

    if not text:
        if wants_fragment():
            return render_comment_thread(kind, parent_id)
        flash("Comment can't be empty.", "error")
        return redirect(url_for(cfg["view_endpoint"]) + f"#{kind[0]}-{parent_id}")

    g.db.execute(
        f"INSERT INTO {cfg['comments_table']} ({cfg['fk']}, user_id, name, role, text, ts, parent_id) "
        f"VALUES (?,?,?,?,?,?,?)",
        (parent_id, user["id"], user["name"], user["role"], text, int(time.time()), parent_comment_id),
    )
    g.db.commit()

    if wants_fragment():
        return render_comment_thread(kind, parent_id)
    return redirect(url_for(cfg["view_endpoint"]) + f"#{kind[0]}-{parent_id}")


@app.route("/comments/<kind>/<int:comment_id>/delete", methods=["POST"])
@login_required
def comment_delete(kind, comment_id):
    cfg = _comment_cfg(kind)
    user = current_user()

    c = g.db.execute(f"SELECT * FROM {cfg['comments_table']} WHERE id = ?", (comment_id,)).fetchone()
    if not c:
        if wants_fragment():
            return "Not found.", 404
        flash("Comment not found.", "error")
        return redirect(url_for(cfg["view_endpoint"]))

    if c["user_id"] != user["id"] and not is_staff(user):
        if wants_fragment():
            return "Not allowed.", 403
        flash("You can only remove your own comments.", "error")
        return redirect(url_for(cfg["view_endpoint"]))

    parent_id = c[cfg["fk"]]
    # Replies attached to this comment go too — otherwise they'd be
    # orphaned with a parent_id pointing at nothing.
    g.db.execute(f"DELETE FROM {cfg['comments_table']} WHERE parent_id = ?", (comment_id,))
    g.db.execute(f"DELETE FROM {cfg['reactions_table']} WHERE comment_id = ?", (comment_id,))
    g.db.execute(f"DELETE FROM {cfg['comments_table']} WHERE id = ?", (comment_id,))
    g.db.commit()

    if wants_fragment():
        return render_comment_thread(kind, parent_id)
    return redirect(url_for(cfg["view_endpoint"]) + f"#{kind[0]}-{parent_id}")


@app.route("/comments/<kind>/<int:comment_id>/react", methods=["POST"])
@login_required
def comment_react(kind, comment_id):
    """Same one-reaction-per-person toggle behaviour as post-level
    reactions: click again to remove, click a different one to swap."""
    cfg = _comment_cfg(kind)
    user = current_user()
    reaction = request.form.get("reaction", "")

    c = g.db.execute(f"SELECT * FROM {cfg['comments_table']} WHERE id = ?", (comment_id,)).fetchone()
    if not c:
        if wants_fragment():
            return "Not found.", 404
        flash("Comment not found.", "error")
        return redirect(url_for(cfg["view_endpoint"]))

    if reaction not in REACTIONS:
        if wants_fragment():
            return "Unknown reaction.", 400
        flash("Unknown reaction.", "error")
        return redirect(url_for(cfg["view_endpoint"]))

    existing = g.db.execute(
        f"SELECT * FROM {cfg['reactions_table']} WHERE comment_id = ? AND user_id = ?",
        (comment_id, user["id"]),
    ).fetchone()

    if existing and existing["reaction"] == reaction:
        g.db.execute(f"DELETE FROM {cfg['reactions_table']} WHERE id = ?", (existing["id"],))
    elif existing:
        g.db.execute(
            f"UPDATE {cfg['reactions_table']} SET reaction = ?, ts = ? WHERE id = ?",
            (reaction, int(time.time()), existing["id"]),
        )
    else:
        g.db.execute(
            f"INSERT INTO {cfg['reactions_table']} (comment_id, user_id, reaction, ts) VALUES (?,?,?,?)",
            (comment_id, user["id"], reaction, int(time.time())),
        )
    g.db.commit()

    parent_id = c[cfg["fk"]]
    if wants_fragment():
        return render_comment_thread(kind, parent_id)
    return redirect(url_for(cfg["view_endpoint"]) + f"#{kind[0]}-{parent_id}")


@app.context_processor
def inject_globals():
    user = current_user()
    return {
        "user": user,
        "is_staff": is_staff(user),
        "now": int(time.time()),
        "active": NAV_ACTIVE_MAP.get(request.endpoint),
        "current_year": datetime.now(NIGERIA_TZ).year,
    }


@app.template_filter("ts")
def format_timestamp(value):
    """Format a unix timestamp as e.g. 'Aug 11 · 14:03', always in Nigeria time."""
    return datetime.fromtimestamp(value, tz=NIGERIA_TZ).strftime("%b %d · %H:%M")


@app.template_filter("dt")
def format_date(value):
    """Format a unix timestamp as e.g. 'Aug 11, 2026', always in Nigeria time."""
    return datetime.fromtimestamp(value, tz=NIGERIA_TZ).strftime("%b %d, %Y")


# ---------------------------------------------------------------------------
# Auth
# ---------------------------------------------------------------------------

@app.route("/login", methods=["GET", "POST"])
def login():
    if current_user():
        return redirect(url_for("home"))

    if request.method == "POST":
        phone = request.form.get("phone", "").strip()
        password = request.form.get("password", "")
        user = g.db.execute("SELECT * FROM users WHERE phone = ?", (phone,)).fetchone()
        if user and check_password_hash(user["password_hash"], password):
            session["user_id"] = user["id"]
            return redirect(url_for("home"))
        flash("No match for that phone number and password.", "error")

    return render_template("login.html")


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


@app.route("/signup", methods=["GET", "POST"])
def signup():
    if current_user():
        return redirect(url_for("home"))

    form_values = {"name": "", "phone": ""}

    if request.method == "POST":
        name = request.form.get("name", "").strip()
        phone = request.form.get("phone", "").strip()
        password = request.form.get("password", "")
        confirm = request.form.get("confirm", "")
        form_values = {"name": name, "phone": phone}

        error = None
        if not name:
            error = "Enter your full name."
        elif not phone:
            error = "Enter a phone number."
        elif not phone.isdigit():
            error = "Phone number should contain digits only."
        elif len(password) < 6:
            error = "Password should be at least 6 characters."
        elif password != confirm:
            error = "Passwords don't match."
        else:
            existing = g.db.execute(
                "SELECT id FROM users WHERE phone = ?", (phone,)
            ).fetchone()
            if existing:
                error = "That phone number is already registered — try signing in instead."

        if error:
            flash(error, "error")
            return render_template("signup.html", form_values=form_values)

        # New accounts are students only — admin accounts are seeded, not self-served.
        student_count = g.db.execute(
            "SELECT COUNT(*) c FROM users WHERE role = 'student'"
        ).fetchone()["c"]
        reg_code = f"STU/26/{student_count + 1:04d}"

        g.db.execute(
            "INSERT INTO users (phone, password_hash, name, role, reg_code) VALUES (?,?,?,?,?)",
            (phone, generate_password_hash(password), name, "student", reg_code),
        )
        g.db.commit()
        flash("Account created — sign in to continue.", "ok")
        return redirect(url_for("login"))

    return render_template("signup.html", form_values=form_values)


@app.route("/profile/name", methods=["POST"])
@login_required
def update_profile_name():
    """Any user, including admin, can update their own display name.
    Login identity (phone) is left alone here — it's what ties the
    account to submissions/attempts/comments, so changing it stays a
    deliberate admin action rather than a casual self-edit."""
    user = current_user()
    new_name = request.form.get("name", "").strip()

    if not new_name:
        flash("Name can't be empty.", "error")
    else:
        g.db.execute("UPDATE users SET name = ? WHERE id = ?", (new_name, user["id"]))
        g.db.commit()
        flash("Name updated.", "ok")

    return redirect(url_for("profile"))


@app.route("/profile", methods=["GET", "POST"])
@login_required
def profile():
    """Profile management: account details, self-service name edit and
    password change, and sign out — reached by clicking your name in the
    sidebar rather than living as loose buttons in the nav."""
    user = current_user()

    if request.method == "POST":
        current_password = request.form.get("current_password", "")
        new_password = request.form.get("new_password", "")
        confirm = request.form.get("confirm", "")

        error = None
        if not check_password_hash(user["password_hash"], current_password):
            error = "Current password is incorrect."
        elif len(new_password) < 6:
            error = "New password should be at least 6 characters."
        elif new_password != confirm:
            error = "New passwords don't match."

        if error:
            flash(error, "error")
            return render_template("profile.html")

        g.db.execute(
            "UPDATE users SET password_hash = ? WHERE id = ?",
            (generate_password_hash(new_password), user["id"]),
        )
        g.db.commit()
        flash("Password updated.", "ok")
        return redirect(url_for("profile"))

    return render_template("profile.html")


# ---------------------------------------------------------------------------
# Home
# ---------------------------------------------------------------------------

@app.route("/")
@login_required
def home():
    db = g.db
    assignments = db.execute(
        "SELECT * FROM assignments ORDER BY due_date ASC LIMIT 4"
    ).fetchall()
    announcements = db.execute(
        "SELECT * FROM announcements ORDER BY pinned DESC, posted_at DESC LIMIT 3"
    ).fetchall()
    counts = {
        "assignments": db.execute("SELECT COUNT(*) c FROM assignments").fetchone()["c"],
        "tests": db.execute("SELECT COUNT(*) c FROM tests").fetchone()["c"],
        "materials": db.execute("SELECT COUNT(*) c FROM materials").fetchone()["c"],
        "courses": db.execute("SELECT COUNT(*) c FROM courses").fetchone()["c"],
    }
    return render_template(
        "home.html", assignments=assignments, announcements=announcements, counts=counts
    )


# ---------------------------------------------------------------------------
# Assignments
# ---------------------------------------------------------------------------

@app.route("/assignments")
@login_required
def assignments():
    db = g.db
    user = current_user()
    rows = db.execute("SELECT * FROM assignments ORDER BY created_at DESC").fetchall()

    items = []
    for a in rows:
        if is_staff(user):
            subs = db.execute(
                "SELECT s.*, u.name AS student_name FROM submissions s "
                "JOIN users u ON u.id = s.student_id WHERE assignment_id = ? "
                "ORDER BY submitted_at DESC",
                (a["id"],),
            ).fetchall()
            items.append({"assignment": a, "submissions": subs, "mine": None})
        else:
            mine = db.execute(
                "SELECT * FROM submissions WHERE assignment_id = ? AND student_id = ?",
                (a["id"], user["id"]),
            ).fetchone()
            items.append({"assignment": a, "submissions": None, "mine": mine})

    return render_template("assignments.html", items=items)


@app.route("/assignments/create", methods=["POST"])
@staff_required
def create_assignment():
    title = request.form.get("title", "").strip()
    description = request.form.get("description", "").strip()
    course_tag = request.form.get("course_tag", "").strip() or "General"
    due_date_str = request.form.get("due_date", "")

    if not title:
        flash("Give the assignment a title.", "error")
        return redirect(url_for("assignments"))

    if due_date_str:
        due_ts = parse_date_nigeria(due_date_str)
    else:
        due_ts = int(time.time()) + 7 * 86400

    g.db.execute(
        "INSERT INTO assignments (tag, title, description, course_tag, due_date, created_by, created_at) "
        "VALUES (?,?,?,?,?,?,?)",
        (new_tag("ASG"), title, description, course_tag, due_ts, current_user()["name"], int(time.time())),
    )
    g.db.commit()
    flash("Assignment posted.", "ok")
    return redirect(url_for("assignments"))


@app.route("/assignments/<int:assignment_id>/submit", methods=["POST"])
@login_required
def submit_assignment(assignment_id):
    user = current_user()
    if user["role"] != "student":
        flash("Only students can submit assignments.", "error")
        return redirect(url_for("assignments"))

    text = request.form.get("text", "").strip()
    if not text:
        flash("Write or paste something before submitting.", "error")
        return redirect(url_for("assignments"))

    existing = g.db.execute(
        "SELECT id FROM submissions WHERE assignment_id = ? AND student_id = ?",
        (assignment_id, user["id"]),
    ).fetchone()
    if existing:
        flash("You've already submitted this assignment.", "error")
        return redirect(url_for("assignments"))

    g.db.execute(
        "INSERT INTO submissions (assignment_id, student_id, text, submitted_at) VALUES (?,?,?,?)",
        (assignment_id, user["id"], text, int(time.time())),
    )
    g.db.commit()
    flash("Submitted.", "ok")
    return redirect(url_for("assignments"))


@app.route("/assignments/<int:assignment_id>/delete", methods=["POST"])
@admin_required
def delete_assignment(assignment_id):
    a = g.db.execute("SELECT * FROM assignments WHERE id = ?", (assignment_id,)).fetchone()
    if not a:
        flash("Assignment not found.", "error")
    else:
        g.db.execute("DELETE FROM submissions WHERE assignment_id = ?", (assignment_id,))
        g.db.execute("DELETE FROM assignments WHERE id = ?", (assignment_id,))
        g.db.commit()
        flash(f"Removed {a['title']}.", "ok")
    return redirect(url_for("assignments"))


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

@app.route("/tests")
@login_required
def tests():
    db = g.db
    user = current_user()
    rows = db.execute("SELECT * FROM tests ORDER BY created_at DESC").fetchall()

    items = []
    for t in rows:
        q_count = db.execute(
            "SELECT COUNT(*) c FROM questions WHERE test_id = ?", (t["id"],)
        ).fetchone()["c"]
        if user["role"] == "admin":
            attempts = db.execute(
                "SELECT a.*, u.name AS student_name FROM attempts a "
                "JOIN users u ON u.id = a.student_id WHERE test_id = ?",
                (t["id"],),
            ).fetchall()
            avg = round(sum(a["score"] for a in attempts) / len(attempts) * 100) if attempts else None
            items.append({"test": t, "q_count": q_count, "attempts": attempts, "avg": avg, "mine": None})
        else:
            mine = db.execute(
                "SELECT * FROM attempts WHERE test_id = ? AND student_id = ?",
                (t["id"], user["id"]),
            ).fetchone()
            items.append({"test": t, "q_count": q_count, "attempts": None, "avg": None, "mine": mine})

    return render_template("tests.html", items=items)


@app.route("/tests/create", methods=["POST"])
@admin_required
def create_test():
    title = request.form.get("title", "").strip()
    course_tag = request.form.get("course_tag", "").strip() or "General"
    due_date_str = request.form.get("due_date", "")

    if not title:
        flash("Give the test a title.", "error")
        return redirect(url_for("tests"))

    q_texts = request.form.getlist("q_text")
    opt_a = request.form.getlist("opt_a")
    opt_b = request.form.getlist("opt_b")
    opt_c = request.form.getlist("opt_c")
    opt_d = request.form.getlist("opt_d")
    corrects = request.form.getlist("correct")

    questions = []
    for i in range(len(q_texts)):
        qtext = q_texts[i].strip()
        if not qtext:
            continue
        options = [opt_a[i].strip(), opt_b[i].strip()]
        if i < len(opt_c) and opt_c[i].strip():
            options.append(opt_c[i].strip())
        if i < len(opt_d) and opt_d[i].strip():
            options.append(opt_d[i].strip())
        try:
            correct_index = int(corrects[i]) - 1
        except (ValueError, IndexError):
            correct_index = 0
        correct_index = max(0, min(len(options) - 1, correct_index))
        if len(options) >= 2:
            questions.append((qtext, options, correct_index))

    if not questions:
        flash("Add at least one complete question.", "error")
        return redirect(url_for("tests"))

    if due_date_str:
        due_ts = parse_date_nigeria(due_date_str)
    else:
        due_ts = int(time.time()) + 7 * 86400

    cur = g.db.execute(
        "INSERT INTO tests (tag, title, course_tag, due_date, created_by, created_at) VALUES (?,?,?,?,?,?)",
        (new_tag("TST"), title, course_tag, due_ts, current_user()["name"], int(time.time())),
    )
    test_id = cur.lastrowid

    for pos, (qtext, options, correct_index) in enumerate(questions, start=1):
        padded = options + [None] * (4 - len(options))
        g.db.execute(
            "INSERT INTO questions (test_id, position, text, option_a, option_b, option_c, option_d, correct_index) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (test_id, pos, qtext, padded[0], padded[1], padded[2], padded[3], correct_index),
        )

    g.db.commit()
    flash("Test posted.", "ok")
    return redirect(url_for("tests"))


@app.route("/tests/<int:test_id>/take")
@login_required
def take_test(test_id):
    user = current_user()
    if user["role"] != "student":
        return redirect(url_for("tests"))

    test = g.db.execute("SELECT * FROM tests WHERE id = ?", (test_id,)).fetchone()
    if not test:
        flash("That test doesn't exist.", "error")
        return redirect(url_for("tests"))

    already = g.db.execute(
        "SELECT id FROM attempts WHERE test_id = ? AND student_id = ?", (test_id, user["id"])
    ).fetchone()
    if already:
        flash("You've already completed this test.", "error")
        return redirect(url_for("tests"))

    questions = g.db.execute(
        "SELECT * FROM questions WHERE test_id = ? ORDER BY position ASC", (test_id,)
    ).fetchall()
    return render_template("test_take.html", test=test, questions=questions)


@app.route("/tests/<int:test_id>/submit", methods=["POST"])
@login_required
def submit_test(test_id):
    user = current_user()
    if user["role"] != "student":
        return redirect(url_for("tests"))

    questions = g.db.execute(
        "SELECT * FROM questions WHERE test_id = ? ORDER BY position ASC", (test_id,)
    ).fetchall()

    correct = 0
    answers = []  # (question_id, selected_index) — selected_index may be None if left blank
    for q in questions:
        raw = request.form.get(f"q_{q['id']}")
        selected = int(raw) if raw is not None else None
        if selected is not None and selected == q["correct_index"]:
            correct += 1
        answers.append((q["id"], selected))

    score = correct / len(questions) if questions else 0

    cur = g.db.execute(
        "INSERT INTO attempts (test_id, student_id, score, submitted_at) VALUES (?,?,?,?)",
        (test_id, user["id"], score, int(time.time())),
    )
    attempt_id = cur.lastrowid
    for question_id, selected in answers:
        g.db.execute(
            "INSERT INTO attempt_answers (attempt_id, question_id, selected_index) VALUES (?,?,?)",
            (attempt_id, question_id, selected),
        )
    g.db.commit()
    flash(f"Test submitted — you scored {round(score * 100)}%.", "ok")
    return redirect(url_for("tests"))


@app.route("/tests/<int:test_id>/review")
@login_required
def review_test(test_id):
    """Shows a student their own completed attempt: which questions they
    got right, which they missed, and the correct answer for anything
    they missed — so they can see their actual strengths/weaknesses,
    not just a final percentage."""
    user = current_user()
    if user["role"] != "student":
        flash("Test review is for students who've taken the test.", "error")
        return redirect(url_for("tests"))

    test = g.db.execute("SELECT * FROM tests WHERE id = ?", (test_id,)).fetchone()
    if not test:
        flash("That test doesn't exist.", "error")
        return redirect(url_for("tests"))

    attempt = g.db.execute(
        "SELECT * FROM attempts WHERE test_id = ? AND student_id = ?", (test_id, user["id"])
    ).fetchone()
    if not attempt:
        flash("You haven't taken this test yet.", "error")
        return redirect(url_for("tests"))

    questions = g.db.execute(
        "SELECT * FROM questions WHERE test_id = ? ORDER BY position ASC", (test_id,)
    ).fetchall()
    answers_by_question = {
        row["question_id"]: row["selected_index"]
        for row in g.db.execute(
            "SELECT * FROM attempt_answers WHERE attempt_id = ?", (attempt["id"],)
        ).fetchall()
    }

    review_items = []
    for q in questions:
        options = [q["option_a"], q["option_b"]]
        if q["option_c"]:
            options.append(q["option_c"])
        if q["option_d"]:
            options.append(q["option_d"])
        selected = answers_by_question.get(q["id"])
        review_items.append({
            "question": q,
            "options": options,
            "selected": selected,
            "is_correct": selected is not None and selected == q["correct_index"],
        })

    correct_count = sum(1 for item in review_items if item["is_correct"])
    return render_template(
        "test_review.html",
        test=test,
        attempt=attempt,
        review_items=review_items,
        correct_count=correct_count,
    )


@app.route("/tests/<int:test_id>/delete", methods=["POST"])
@admin_required
def delete_test(test_id):
    t = g.db.execute("SELECT * FROM tests WHERE id = ?", (test_id,)).fetchone()
    if not t:
        flash("Test not found.", "error")
    else:
        attempt_ids = [
            row["id"] for row in g.db.execute(
                "SELECT id FROM attempts WHERE test_id = ?", (test_id,)
            ).fetchall()
        ]
        if attempt_ids:
            placeholders = ",".join("?" for _ in attempt_ids)
            g.db.execute(f"DELETE FROM attempt_answers WHERE attempt_id IN ({placeholders})", attempt_ids)
        g.db.execute("DELETE FROM attempts WHERE test_id = ?", (test_id,))
        g.db.execute("DELETE FROM questions WHERE test_id = ?", (test_id,))
        g.db.execute("DELETE FROM tests WHERE id = ?", (test_id,))
        g.db.commit()
        flash(f"Removed {t['title']}.", "ok")
    return redirect(url_for("tests"))


# ---------------------------------------------------------------------------
# Materials — Faculty > Department > Level > Course materials
#
# The faculty/department structure is hardcoded in faculties_data.py and
# is NOT editable from the admin UI. Admin can add materials under any
# existing faculty/department/level, and after a material is created,
# admin can only edit its link — not the title or notes.
# ---------------------------------------------------------------------------

@app.route("/materials")
@login_required
def materials():
    return render_template("materials_faculties.html", faculties=FACULTIES)


@app.route("/materials/faculty/<faculty_slug>")
@login_required
def materials_faculty(faculty_slug):
    faculty = get_faculty(faculty_slug)
    if not faculty:
        flash("Faculty not found.", "error")
        return redirect(url_for("materials"))
    return render_template("materials_departments.html", faculty=faculty)


@app.route("/materials/faculty/<faculty_slug>/department/<department_slug>")
@login_required
def materials_department(faculty_slug, department_slug):
    faculty, department = get_department(faculty_slug, department_slug)
    if not faculty or not department:
        flash("Department not found.", "error")
        return redirect(url_for("materials"))
    return render_template(
        "materials_levels.html", faculty=faculty, department=department, levels=LEVELS
    )


@app.route("/materials/faculty/<faculty_slug>/department/<department_slug>/level/<int:level>")
@login_required
def materials_level(faculty_slug, department_slug, level):
    faculty, department = get_department(faculty_slug, department_slug)
    if not faculty or not department or level not in LEVELS:
        flash("Not found.", "error")
        return redirect(url_for("materials"))

    rows = g.db.execute(
        "SELECT * FROM materials WHERE faculty_slug = ? AND department_slug = ? AND level = ? "
        "ORDER BY uploaded_at DESC",
        (faculty_slug, department_slug, level),
    ).fetchall()
    return render_template(
        "materials_list.html", faculty=faculty, department=department, level=level, materials=rows
    )


@app.route(
    "/materials/faculty/<faculty_slug>/department/<department_slug>/level/<int:level>/create",
    methods=["POST"],
)
@staff_required
def create_material(faculty_slug, department_slug, level):
    faculty, department = get_department(faculty_slug, department_slug)
    if not faculty or not department or level not in LEVELS:
        flash("Not found.", "error")
        return redirect(url_for("materials"))

    title = request.form.get("title", "").strip()
    link = request.form.get("link", "").strip()
    notes = request.form.get("notes", "").strip()

    if not title:
        flash("Give the material a title.", "error")
    else:
        g.db.execute(
            "INSERT INTO materials "
            "(faculty_slug, department_slug, level, title, link, notes, uploaded_by, uploaded_at) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (faculty_slug, department_slug, level, title, link, notes,
             current_user()["name"], int(time.time())),
        )
        g.db.commit()
        flash("Material added.", "ok")
    return redirect(
        url_for("materials_level", faculty_slug=faculty_slug, department_slug=department_slug, level=level)
    )


@app.route("/materials/<int:material_id>/edit-link", methods=["POST"])
@staff_required
def edit_material_link(material_id):
    """Staff can only update a material's link after creation — not its title or notes."""
    m = g.db.execute("SELECT * FROM materials WHERE id = ?", (material_id,)).fetchone()
    if not m:
        flash("Material not found.", "error")
        return redirect(url_for("materials"))

    new_link = request.form.get("link", "").strip()
    g.db.execute(
        "UPDATE materials SET link = ?, updated_by = ?, updated_at = ? WHERE id = ?",
        (new_link, current_user()["name"], int(time.time()), material_id),
    )
    g.db.commit()
    flash("Link updated.", "ok")
    return redirect(
        url_for(
            "materials_level",
            faculty_slug=m["faculty_slug"],
            department_slug=m["department_slug"],
            level=m["level"],
        )
    )


@app.route("/materials/<int:material_id>/delete", methods=["POST"])
@admin_required
def delete_material(material_id):
    m = g.db.execute("SELECT * FROM materials WHERE id = ?", (material_id,)).fetchone()
    if not m:
        flash("Material not found.", "error")
        return redirect(url_for("materials"))

    g.db.execute("DELETE FROM materials WHERE id = ?", (material_id,))
    g.db.commit()
    flash("Material removed.", "ok")
    return redirect(
        url_for(
            "materials_level",
            faculty_slug=m["faculty_slug"],
            department_slug=m["department_slug"],
            level=m["level"],
        )
    )


# ---------------------------------------------------------------------------
# Courses
# ---------------------------------------------------------------------------

@app.route("/courses")
@login_required
def courses():
    db = g.db
    rows = db.execute("SELECT * FROM courses ORDER BY id ASC").fetchall()
    items = []
    for c in rows:
        topics = db.execute(
            "SELECT * FROM topics WHERE course_id = ? ORDER BY position ASC", (c["id"],)
        ).fetchall()
        items.append({"course": c, "topics": topics})
    return render_template("courses.html", items=items)


@app.route("/courses/create", methods=["POST"])
@staff_required
def create_course():
    code = request.form.get("code", "").strip()
    title = request.form.get("title", "").strip()
    topics_raw = request.form.get("topics", "")
    topics = [t.strip() for t in topics_raw.splitlines() if t.strip()]

    if not code or not title or not topics:
        flash("Fill in a course code, title, and at least one topic.", "error")
        return redirect(url_for("courses"))

    cur = g.db.execute(
        "INSERT INTO courses (tag, code, title) VALUES (?,?,?)",
        (new_tag("CRS"), code, title),
    )
    course_id = cur.lastrowid
    for pos, topic in enumerate(topics, start=1):
        g.db.execute(
            "INSERT INTO topics (course_id, position, text) VALUES (?,?,?)",
            (course_id, pos, topic),
        )
    g.db.commit()
    flash("Course added.", "ok")
    return redirect(url_for("courses"))


@app.route("/courses/<int:course_id>/edit", methods=["POST"])
@staff_required
def edit_course(course_id):
    course = g.db.execute("SELECT * FROM courses WHERE id = ?", (course_id,)).fetchone()
    if not course:
        flash("Course not found.", "error")
        return redirect(url_for("courses"))

    code = request.form.get("code", "").strip()
    title = request.form.get("title", "").strip()
    topics_raw = request.form.get("topics", "")
    topics = [t.strip() for t in topics_raw.splitlines() if t.strip()]

    if not code or not title or not topics:
        flash("Fill in a course code, title, and at least one topic.", "error")
        return redirect(url_for("courses"))

    g.db.execute("UPDATE courses SET code = ?, title = ? WHERE id = ?", (code, title, course_id))
    g.db.execute("DELETE FROM topics WHERE course_id = ?", (course_id,))
    for pos, topic in enumerate(topics, start=1):
        g.db.execute(
            "INSERT INTO topics (course_id, position, text) VALUES (?,?,?)",
            (course_id, pos, topic),
        )
    g.db.commit()
    flash("Course updated.", "ok")
    return redirect(url_for("courses"))


@app.route("/courses/<int:course_id>/delete", methods=["POST"])
@admin_required
def delete_course(course_id):
    course = g.db.execute("SELECT * FROM courses WHERE id = ?", (course_id,)).fetchone()
    if not course:
        flash("Course not found.", "error")
    else:
        g.db.execute("DELETE FROM topics WHERE course_id = ?", (course_id,))
        g.db.execute("DELETE FROM courses WHERE id = ?", (course_id,))
        g.db.commit()
        flash(f"Removed {course['title']}.", "ok")
    return redirect(url_for("courses"))


# ---------------------------------------------------------------------------
# Announcements
# ---------------------------------------------------------------------------

@app.route("/announcements")
@login_required
def announcements():
    rows = g.db.execute(
        "SELECT * FROM announcements ORDER BY pinned DESC, posted_at DESC"
    ).fetchall()

    threads = {}
    for a in rows:
        comments, reaction_counts, my_reaction, total_count = build_comment_thread("announcement", a["id"])
        threads[a["id"]] = {
            "comments": comments,
            "reaction_counts": reaction_counts,
            "my_reaction": my_reaction,
            "total_count": total_count,
        }

    return render_template(
        "announcements.html", announcements=rows, threads=threads, reactions=REACTIONS
    )


@app.route("/announcements/create", methods=["POST"])
@staff_required
def create_announcement():
    title = request.form.get("title", "").strip()
    body = request.form.get("body", "").strip()
    pinned = 1 if request.form.get("pinned") else 0
    user = current_user()

    if not title or not body:
        flash("Fill in a title and message.", "error")
        return redirect(url_for("announcements"))

    # Only admins may pin — moderators can post, but pinning stays admin-only.
    if pinned and user["role"] != "admin":
        pinned = 0

    g.db.execute(
        "INSERT INTO announcements (title, body, pinned, posted_by, posted_by_role, posted_at) VALUES (?,?,?,?,?,?)",
        (title, body, pinned, user["name"], user["role"], int(time.time())),
    )
    g.db.commit()
    flash("Announcement posted.", "ok")
    return redirect(url_for("announcements"))


@app.route("/announcements/<int:announcement_id>/delete", methods=["POST"])
@admin_required
def delete_announcement(announcement_id):
    a = g.db.execute("SELECT * FROM announcements WHERE id = ?", (announcement_id,)).fetchone()
    if not a:
        flash("Announcement not found.", "error")
    else:
        ids = [c["id"] for c in g.db.execute(
            "SELECT id FROM announcement_comments WHERE announcement_id = ?", (announcement_id,)
        ).fetchall()]
        if ids:
            placeholders = ",".join("?" for _ in ids)
            g.db.execute(f"DELETE FROM announcement_comment_reactions WHERE comment_id IN ({placeholders})", ids)
        g.db.execute("DELETE FROM announcement_comments WHERE announcement_id = ?", (announcement_id,))
        g.db.execute("DELETE FROM announcements WHERE id = ?", (announcement_id,))
        g.db.commit()
        flash("Announcement removed.", "ok")
    return redirect(url_for("announcements"))


@app.route("/announcements/<int:announcement_id>/toggle-pin", methods=["POST"])
@admin_required
def toggle_pin_announcement(announcement_id):
    a = g.db.execute("SELECT * FROM announcements WHERE id = ?", (announcement_id,)).fetchone()
    if not a:
        flash("Announcement not found.", "error")
    else:
        new_val = 0 if a["pinned"] else 1
        g.db.execute("UPDATE announcements SET pinned = ? WHERE id = ?", (new_val, announcement_id))
        g.db.commit()
        flash(("Pinned." if new_val else "Unpinned."), "ok")
    return redirect(url_for("announcements"))


# ---------------------------------------------------------------------------
# Socials — write-ups staff post; anyone can comment and react
# ---------------------------------------------------------------------------

@app.route("/socials")
@login_required
def socials():
    user = current_user()
    posts = g.db.execute("SELECT * FROM posts ORDER BY posted_at DESC").fetchall()

    reaction_counts_by_post = {}
    my_reaction_by_post = {}
    threads = {}

    if posts:
        ids = [p["id"] for p in posts]
        placeholders = ",".join("?" for _ in ids)

        for r in g.db.execute(
            f"SELECT post_id, reaction, COUNT(*) AS n FROM post_reactions "
            f"WHERE post_id IN ({placeholders}) GROUP BY post_id, reaction", ids
        ).fetchall():
            reaction_counts_by_post.setdefault(r["post_id"], {})[r["reaction"]] = r["n"]

        for r in g.db.execute(
            f"SELECT post_id, reaction FROM post_reactions WHERE post_id IN ({placeholders}) AND user_id = ?",
            ids + [user["id"]],
        ).fetchall():
            my_reaction_by_post[r["post_id"]] = r["reaction"]

        for p in posts:
            comments, reaction_counts, my_reaction, total_count = build_comment_thread("post", p["id"])
            threads[p["id"]] = {
                "comments": comments,
                "reaction_counts": reaction_counts,
                "my_reaction": my_reaction,
                "total_count": total_count,
            }

    return render_template(
        "socials.html",
        posts=posts,
        threads=threads,
        reaction_counts_by_post=reaction_counts_by_post,
        my_reaction_by_post=my_reaction_by_post,
        reactions=REACTIONS,
    )


@app.route("/socials/create", methods=["POST"])
@staff_required
def create_post():
    title = request.form.get("title", "").strip()
    body = request.form.get("body", "").strip()
    user = current_user()

    if not title or not body:
        flash("Fill in a title and something to say.", "error")
        return redirect(url_for("socials"))

    g.db.execute(
        "INSERT INTO posts (user_id, name, role, title, body, posted_at) VALUES (?,?,?,?,?,?)",
        (user["id"], user["name"], user["role"], title, body, int(time.time())),
    )
    g.db.commit()
    flash("Posted.", "ok")
    return redirect(url_for("socials"))


@app.route("/socials/<int:post_id>/delete", methods=["POST"])
@login_required
def delete_post(post_id):
    user = current_user()
    p = g.db.execute("SELECT * FROM posts WHERE id = ?", (post_id,)).fetchone()

    if not p:
        flash("Post not found.", "error")
        return redirect(url_for("socials"))

    if p["user_id"] != user["id"] and user["role"] != "admin":
        flash("You can only remove your own posts.", "error")
        return redirect(url_for("socials"))

    ids = [c["id"] for c in g.db.execute("SELECT id FROM post_comments WHERE post_id = ?", (post_id,)).fetchall()]
    if ids:
        placeholders = ",".join("?" for _ in ids)
        g.db.execute(f"DELETE FROM post_comment_reactions WHERE comment_id IN ({placeholders})", ids)
    g.db.execute("DELETE FROM post_comments WHERE post_id = ?", (post_id,))
    g.db.execute("DELETE FROM post_reactions WHERE post_id = ?", (post_id,))
    g.db.execute("DELETE FROM posts WHERE id = ?", (post_id,))
    g.db.commit()
    flash("Post removed.", "ok")
    return redirect(url_for("socials"))


@app.route("/socials/<int:post_id>/react", methods=["POST"])
@login_required
def react_to_post(post_id):
    """One reaction per user per post. Clicking the same reaction again
    removes it (toggle off); clicking a different one swaps it."""
    user = current_user()
    reaction = request.form.get("reaction", "")

    if reaction not in REACTIONS:
        flash("Unknown reaction.", "error")
        return redirect(url_for("socials"))

    existing = g.db.execute(
        "SELECT * FROM post_reactions WHERE post_id = ? AND user_id = ?", (post_id, user["id"])
    ).fetchone()

    if existing and existing["reaction"] == reaction:
        g.db.execute("DELETE FROM post_reactions WHERE id = ?", (existing["id"],))
    elif existing:
        g.db.execute(
            "UPDATE post_reactions SET reaction = ?, ts = ? WHERE id = ?",
            (reaction, int(time.time()), existing["id"]),
        )
    else:
        g.db.execute(
            "INSERT INTO post_reactions (post_id, user_id, reaction, ts) VALUES (?,?,?,?)",
            (post_id, user["id"], reaction, int(time.time())),
        )
    g.db.commit()
    return redirect(url_for("socials") + f"#p-{post_id}")


# ---------------------------------------------------------------------------
# Admin — manage student accounts
# ---------------------------------------------------------------------------

@app.route("/admin/students")
@admin_required
def admin_students():
    students = g.db.execute(
        "SELECT * FROM users WHERE role IN ('student', 'moderator') ORDER BY id ASC"
    ).fetchall()
    admins = g.db.execute(
        "SELECT * FROM users WHERE role = 'admin' ORDER BY id ASC"
    ).fetchall()
    return render_template("admin_students.html", students=students, admins=admins)


@app.route("/admin/students/<int:student_id>/toggle-moderator", methods=["POST"])
@admin_required
def admin_toggle_moderator(student_id):
    target = g.db.execute(
        "SELECT * FROM users WHERE id = ? AND role IN ('student', 'moderator')", (student_id,)
    ).fetchone()
    if not target:
        flash("Account not found.", "error")
        return redirect(url_for("admin_students"))

    new_role = "student" if target["role"] == "moderator" else "moderator"
    g.db.execute("UPDATE users SET role = ? WHERE id = ?", (new_role, student_id))
    g.db.commit()
    verb = "made a Moderator" if new_role == "moderator" else "reverted to Student"
    flash(f"{target['name']} {verb}.", "ok")
    return redirect(url_for("admin_students"))


@app.route("/admin/students/<int:student_id>/make-admin", methods=["POST"])
@admin_required
def admin_make_admin(student_id):
    """Promotes an existing student or moderator to full Admin. Admin is
    the highest permission level, so this only ever moves someone up to
    it — stepping an admin back down happens through the separate
    'Demote' action below, which has its own safety checks."""
    target = g.db.execute(
        "SELECT * FROM users WHERE id = ? AND role IN ('student', 'moderator')", (student_id,)
    ).fetchone()
    if not target:
        flash("Account not found.", "error")
        return redirect(url_for("admin_students"))

    g.db.execute("UPDATE users SET role = 'admin' WHERE id = ?", (student_id,))
    g.db.commit()
    flash(f"{target['name']} made an Admin.", "ok")
    return redirect(url_for("admin_students"))


@app.route("/admin/admins/<int:admin_id>/demote", methods=["POST"])
@admin_required
def admin_demote_admin(admin_id):
    """Steps an admin back down to Moderator. Blocked for two safety
    reasons: an admin can't demote themselves out of a session they're
    currently using, and the portal always needs at least one admin
    left standing so nobody gets permanently locked out of admin tools."""
    current = current_user()
    if admin_id == current["id"]:
        flash("You can't demote your own account. Ask another admin to do this.", "error")
        return redirect(url_for("admin_students"))

    admin_count = g.db.execute("SELECT COUNT(*) c FROM users WHERE role = 'admin'").fetchone()["c"]
    if admin_count <= 1:
        flash("Can't remove the last remaining admin.", "error")
        return redirect(url_for("admin_students"))

    target = g.db.execute("SELECT * FROM users WHERE id = ? AND role = 'admin'", (admin_id,)).fetchone()
    if not target:
        flash("Account not found.", "error")
        return redirect(url_for("admin_students"))

    g.db.execute("UPDATE users SET role = 'moderator' WHERE id = ?", (admin_id,))
    g.db.commit()
    flash(f"{target['name']} reverted to Moderator.", "ok")
    return redirect(url_for("admin_students"))


@app.route("/admin/students/<int:student_id>/reset-password", methods=["POST"])
@admin_required
def admin_reset_password(student_id):
    new_password = request.form.get("new_password", "")
    student = g.db.execute(
        "SELECT * FROM users WHERE id = ? AND role IN ('student', 'moderator')", (student_id,)
    ).fetchone()

    if not student:
        flash("Account not found.", "error")
    elif len(new_password) < 6:
        flash("New password should be at least 6 characters.", "error")
    else:
        g.db.execute(
            "UPDATE users SET password_hash = ? WHERE id = ?",
            (generate_password_hash(new_password), student_id),
        )
        g.db.commit()
        flash(f"Password reset for {student['name']}.", "ok")

    return redirect(url_for("admin_students"))


@app.route("/admin/students/<int:student_id>/delete", methods=["POST"])
@admin_required
def admin_delete_student(student_id):
    student = g.db.execute(
        "SELECT * FROM users WHERE id = ? AND role IN ('student', 'moderator')", (student_id,)
    ).fetchone()

    if not student:
        flash("Account not found.", "error")
        return redirect(url_for("admin_students"))

    # Remove their related records first so we don't leave dangling references.
    g.db.execute("DELETE FROM submissions WHERE student_id = ?", (student_id,))
    attempt_ids = [
        row["id"] for row in g.db.execute(
            "SELECT id FROM attempts WHERE student_id = ?", (student_id,)
        ).fetchall()
    ]
    if attempt_ids:
        placeholders = ",".join("?" for _ in attempt_ids)
        g.db.execute(f"DELETE FROM attempt_answers WHERE attempt_id IN ({placeholders})", attempt_ids)
    g.db.execute("DELETE FROM attempts WHERE student_id = ?", (student_id,))
    g.db.execute("DELETE FROM announcement_comments WHERE user_id = ?", (student_id,))
    g.db.execute("DELETE FROM users WHERE id = ?", (student_id,))
    g.db.commit()
    flash(f"Removed {student['name']} from the roster.", "ok")
    return redirect(url_for("admin_students"))


# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# Called at import time (not just under __main__) so the database is
# always initialized — this matters once Gunicorn imports this module
# directly instead of running it as a script.
# ---------------------------------------------------------------------------
init_db()

if __name__ == "__main__":
    # 0.0.0.0 + the PORT env var are required for Render (or any host) to
    # reach this app — 127.0.0.1 only accepts connections from the same
    # machine. Locally, PORT is unset, so this still defaults to 5000.
    # This block only runs when developing locally with `python app.py` —
    # in production, Gunicorn starts the app instead (see Procfile /
    # Render's Start Command), and it never hits this block at all.
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port, debug=True)
