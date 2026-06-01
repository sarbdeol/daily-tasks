# Put Daily Tasks online & on your phone (100% free, no App Store)

You don't need to pay for anything, and you don't need to publish to the App Store
or Google Play. Daily Tasks is a **web app**: it runs at a web address, and your
phone "installs" it straight from the browser as a home-screen app.

There are two parts:
1. **Host it online** so any phone can reach it from anywhere → free on Render.
2. **Install it on the phone** → "Add to Home Screen" (already set up — see bottom).

---

## Part 1 — Host it free on Render

Render gives a free web address like `https://daily-tasks-xxxx.onrender.com`.

### Step 1 — Put the code on GitHub (free)
Render deploys from a GitHub repo.

1. Make a free account at https://github.com and create a new **empty** repository
   (e.g. `daily-tasks`). Don't add a README — you already have one.
2. On your computer, in this folder, run:
   ```bash
   git init
   git add .
   git commit -m "Daily Tasks"
   git branch -M main
   git remote add origin https://github.com/YOUR_USERNAME/daily-tasks.git
   git push -u origin main
   ```
   (`.gitignore` already keeps your `tasks.db` and `.env` private — they won't upload.)

### Step 2 — Deploy on Render (free)
1. Make a free account at https://render.com and connect your GitHub.
2. Click **New +** → **Blueprint**.
3. Pick your `daily-tasks` repo. Render reads `render.yaml` and fills everything in.
4. It will ask you to set **ADMIN_PASSWORD** — type the admin password you want.
5. Click **Apply / Create**. Wait ~2–3 minutes for the first build.
6. You'll get a URL like `https://daily-tasks-xxxx.onrender.com`. That's your app.

Log in with username **admin** and the password you set. Then open the **People**
tab to create accounts for everyone else and tap **Creds** to copy each person's
login link + username + password to send them.

> **Free-tier notes (important):**
> - The app **sleeps after ~15 min idle**; the next visit takes ~30–60s to wake up. Normal for free.
> - Free hosting storage is **temporary** — your tasks/users can reset when Render
>   redeploys or the app restarts. Fine for trying it out. For permanent data that
>   never resets, you'd attach a free cloud database (Neon/Supabase Postgres) — ask
>   me and I'll wire that up.

---

## Alternative — no hosting, just your home WiFi (free, instant)
If everyone is on the **same WiFi** and your computer can stay on:
1. Run it:  `uvicorn app:app --host 0.0.0.0 --port 8000`
2. Find your computer's local IP (e.g. `192.168.1.50`).
3. On the phone (same WiFi) open `http://192.168.1.50:8000`.

Downside: only works on that WiFi, and the computer must be running.
(Note: phone "install" + offline polish work best over the `https://` Render URL.)

---

## Part 2 — Install on the phone (already built in)

Once you open the app's web address on the phone:

**iPhone (Safari):**
Share button (□↑) → **Add to Home Screen** → Add.

**Android (Chrome):**
⋮ menu → **Install app** (or **Add to Home screen**).

You'll get a real **✅ Daily Tasks** icon that opens full-screen, no browser bars —
just like a normal app. Nothing to buy, no account needed.
