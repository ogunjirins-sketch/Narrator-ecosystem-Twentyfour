# Narratorcosystem — Student Portal (Flask)

A small Python web app for a class/school portal: assignments, tests,
downloadable materials (organised by Faculty > Department > Level),
course outlines, an announcement board with comments, a Socials feed
for staff write-ups with comments and emoji reactions, and sign in/out.

## Stack
- **Backend:** Python 3 + Flask
- **Database:** SQLite (file-based, created automatically on first run)
- **Frontend:** Jinja2 templates + plain CSS, a little vanilla JS for the
  test-question builder

## Setup

```bash
python -m venv venv
source venv/bin/activate      # Windows: venv\Scripts\activate
pip install -r requirements.txt
python app.py
```

Then open **http://127.0.0.1:5000** in your browser.

## Admin account

| Role    | Phone         | Password           |
|---------|---------------|---------------------|
| Admin   | 08112180958   | Ogunjirin_240707    |

This is the only admin login — the sign-up page only ever creates
student accounts.

## Demo student account

| Role    | Phone         | Password    |
|---------|---------------|-------------|
| Student | 08010000001   | student123  |

## What admins can do
- Everything below, plus:
- Manage accounts: promote a student to **Moderator** (or revert them), reset
  a forgotten password, or remove an account entirely
- Delete materials, courses, and announcements
- Pin and unpin announcements
- Create tests

## What moderators can do
Moderators get the exact same view as a regular student, with five
extra abilities:
1. Add course materials and edit their link afterward (not title/notes)
2. Create and edit the course outline (not delete)
3. Post announcements (can't pin them — pinning stays admin-only)
4. Remove any comment under an announcement or Socials post (basic moderation)
5. Post assignments and see student submissions
6. Post to Socials

They do **not** get access to Manage Students, deleting/pinning
announcements, or test creation — those stay admin-only. Admin promotes
a student to Moderator from the Manage Students page, the same way
WhatsApp makes someone a group admin.

## What students can do
- View and submit assignments
- Take tests and see their score immediately
- Browse Materials by Faculty → Department → Level and download what's there
- View the course outline
- View announcements and comment on them (can remove their own comments)
- Read Socials posts, comment on them, and react with an emoji (one
  reaction per post, click again to remove it)
- Update their own name and password from Profile (click your name in
  the sidebar)

## Password resets
There's no self-service "forgot password" email flow. Instead:
1. The student contacts admin off-platform to say they're locked out
2. Admin resets their password from **Manage Students**
3. The student logs in with that temporary password and sets their own
   from **Change password** in the sidebar

## About the Materials structure
The Faculty and Department list is fixed in `faculties_data.py` — it is
**not** editable from the website. This keeps the structure consistent
and prevents accidental duplicates or typos as more people add materials
over time. If the faculty/department list itself ever needs to change,
edit `faculties_data.py` directly and restart the server.

## Deploying on Render
Render's free web services have an ephemeral filesystem — the local
SQLite file gets wiped every time the service redeploys, restarts, or
spins down from inactivity. There are two ways to fix this; the first
is completely free.

**Start Command:** use `gunicorn --workers 2 --threads 2 --bind 0.0.0.0:$PORT app:app`,
not `python app.py`. Flask's own dev server (which `python app.py` runs)
isn't built to handle multiple students hitting the site at once —
Gunicorn runs several worker processes side by side instead, at no
extra cost, and stays comfortable within the free tier's 512 MB RAM.
`python app.py` is still the right command for running it locally.

### Option A — Turso (free, stay on Render's free tier)
[Turso](https://turso.tech) is a free, hosted, SQLite-compatible
database — no credit card required. This app already supports it out
of the box.

1. Sign up at turso.tech and create a database (via their dashboard or
   `turso db create`).
2. Grab your database URL and an auth token from the Turso dashboard.
3. On your Render service, set these **Environment Variables**:
   - `TURSO_DATABASE_URL` → your Turso database URL
   - `TURSO_AUTH_TOKEN` → your Turso auth token
   - `SECRET_KEY` → a long random string (used to sign session cookies)
   - `ADMIN_PHONE` → your real admin login phone number
   - `ADMIN_PASSWORD` → your real admin password
4. Deploy. No paid Render plan or disk needed — data now lives on
   Turso and survives every restart/redeploy, at $0.

### Option B — Render Persistent Disk (paid)
Keep SQLite local, but move to a paid Render plan with an attached disk:

1. Upgrade the service off the Free instance type (Persistent Disks
   aren't available on Free).
2. Add a **Disk**: mount path like `/var/data`, size 1 GB is plenty.
3. Set these **Environment Variables**:
   - `DB_PATH` → `/var/data/portal.db` (points the app at the disk)
   - `SECRET_KEY`, `ADMIN_PHONE`, `ADMIN_PASSWORD` as above
4. Deploy. The database now persists across restarts and redeploys.

All of these environment variables are optional for local development
— if unset, the app falls back to a local `portal.db` file and the
original demo admin credentials, so nothing extra is needed to run it
on your machine.

## Notes / next steps
- Passwords are hashed with Werkzeug's `generate_password_hash`. There's
  still no email-based password reset — add that before using this with
  a large group of real users.
- A general class-wide chat was intentionally left out of this version
  (announcements + comments cover that need); may return in a future
  version as a smaller, scoped chat (e.g. per-course) rather than one
  institution-wide room.
- If this grows past a small class portal (e.g. once monetization is
  added), consider migrating from SQLite to Render's managed Postgres —
  better suited for concurrent writes at scale.

## Project layout
```
registry_portal/
├── app.py                 # Flask routes and app logic
├── database.py             # SQLite schema + demo data seeding
├── faculties_data.py       # Fixed Faculty > Department structure
├── requirements.txt
├── templates/               # Jinja2 HTML templates
└── static/
    └── css/style.css        # ash grey background, purple sidebar, sky blue highlight
```
