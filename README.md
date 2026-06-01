# Daily Tasks

A clean, iOS-style, **login-based** daily task manager for a non-technical team.

- Each user logs in with their **own username + password** and sees only their own tasks.
- Tasks can be **one-time** or **repeat on chosen weekdays** (e.g. "Take 5 calls with Client X" every Mon/Wed/Fri).
- Each task moves through **To Do → Processing → Done**.
- The **Admin** logs in and gets a dashboard across everyone, plus a People tab to create/remove accounts.

Stack: **FastAPI + SQLite** backend, single-file React frontend (served by the backend). No build step, no separate database server.

---

## Run locally

```bash
cd taskapp
python3 -m venv venv && source venv/bin/activate
pip install -r requirements.txt
uvicorn app:app --host 0.0.0.0 --port 8000
```

Open http://localhost:8000

On first run an admin account is created (printed in the console):
```
admin / admin123
```
Log in as admin → **People** tab → add your team members (each gets a username + password you set).
Use the **Creds** button to copy a member's login link + username + password to send them.
Team members then log in and manage their own day.

> **Want it on phones?** See [DEPLOY.md](DEPLOY.md) for free hosting (Render) plus
> "Add to Home Screen" so it installs as an app icon on iPhone & Android.

---

## Configure (important for production)

Set these before first run (the admin is seeded only once):

```bash
export SECRET_KEY="a-long-random-string"
export ADMIN_USERNAME="admin"
export ADMIN_PASSWORD="a-strong-password"
export ADMIN_NAME="Your Name"
```

Or copy `.env.example` to `.env` and load it. See that file for all options.

> If you already ran it once with defaults and want to change the seeded admin,
> either change that admin's password from the People tab, or delete `tasks.db`
> and start fresh.

---

## Deploy on your VPS (behind Cloudflare Tunnel)

Run it as a service (example with systemd):

```ini
# /etc/systemd/system/taskapp.service
[Unit]
Description=Daily Tasks
After=network.target

[Service]
WorkingDirectory=/opt/taskapp
EnvironmentFile=/opt/taskapp/.env
ExecStart=/opt/taskapp/venv/bin/uvicorn app:app --host 127.0.0.1 --port 8000
Restart=always

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl enable --now taskapp
```

Then point a Cloudflare Tunnel public hostname (e.g. tasks.yourdomain.com) at
`http://127.0.0.1:8000`, same as your other tools.

---

## Data

Everything lives in `tasks.db` (SQLite) next to `app.py`. Back that file up to keep
your data. To move to PostgreSQL later, change the `create_engine(...)` line in `app.py`.

## Notes / next steps

- Passwords are stored hashed (pbkdf2_sha256) **and** in plain text (`password_plain`)
  so the admin can copy a user's credentials at any time. This is convenient for an
  internal tool but means anyone with database/admin access can read passwords —
  don't reuse these passwords for anything sensitive.
- Admin can reset any user's password from the **People** tab (or via the API,
  `PUT /api/users/{id}/password`), which also refreshes the copyable plaintext.
- Installable on phones as a PWA (manifest + service worker); see [DEPLOY.md](DEPLOY.md).
- Possible additions: editing tasks, per-task notes, weekly/monthly reports, CSV export, reminders.
