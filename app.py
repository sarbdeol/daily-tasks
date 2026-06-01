"""
Daily Tasks — FastAPI + SQLite backend
Login-based task manager. Admin creates users; users log in and manage their own
daily tasks; admin sees everyone on a dashboard.

Run:
    pip install -r requirements.txt
    uvicorn app:app --host 0.0.0.0 --port 8000

First run creates an admin account from env (defaults: admin@taskapp.local / admin123).
CHANGE THESE in production via the .env / environment variables.
"""

import os
import io
import csv
import json
from datetime import datetime, timedelta, date as date_cls
from pathlib import Path

from fastapi import FastAPI, Depends, HTTPException, status as http_status
from fastapi.responses import FileResponse, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from pydantic import BaseModel
from sqlalchemy import (
    create_engine, Column, Integer, String, DateTime, ForeignKey, UniqueConstraint
)
from sqlalchemy.orm import declarative_base, sessionmaker, Session
from passlib.context import CryptContext
import jwt

# ---------------------------------------------------------------- config
BASE_DIR = Path(__file__).parent
SECRET_KEY = os.getenv("SECRET_KEY", "CHANGE-ME-dev-secret-key-please")
ALGO = "HS256"
TOKEN_DAYS = int(os.getenv("TOKEN_DAYS", "30"))
ADMIN_USERNAME = os.getenv("ADMIN_USERNAME", "admin").lower()
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "admin123")
ADMIN_NAME = os.getenv("ADMIN_NAME", "Admin")

AVATAR_COLORS = ["#007AFF", "#34C759", "#FF9500", "#FF2D55",
                 "#AF52DE", "#5856D6", "#FF3B30", "#00C7BE"]

# pbkdf2_sha256 is pure-python: no native bcrypt build headaches on a VPS
pwd = CryptContext(schemes=["pbkdf2_sha256"], deprecated="auto")

# Use an external database when DATABASE_URL is set (e.g. a free Neon/Supabase
# Postgres so data survives Render redeploys); otherwise fall back to local SQLite.
DATABASE_URL = os.getenv("DATABASE_URL", "").strip()
if DATABASE_URL:
    # Some providers hand out "postgres://", which SQLAlchemy no longer accepts.
    if DATABASE_URL.startswith("postgres://"):
        DATABASE_URL = DATABASE_URL.replace("postgres://", "postgresql://", 1)
    engine = create_engine(DATABASE_URL, pool_pre_ping=True)
else:
    engine = create_engine(
        f"sqlite:///{BASE_DIR / 'tasks.db'}",
        connect_args={"check_same_thread": False},
    )
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
Base = declarative_base()


# ---------------------------------------------------------------- models
class User(Base):
    __tablename__ = "users"
    id = Column(Integer, primary_key=True)
    username = Column(String, unique=True, index=True, nullable=False)
    name = Column(String, nullable=False)
    password_hash = Column(String, nullable=False)
    password_plain = Column(String, default="")     # kept so admin can copy creds
    role = Column(String, default="user")          # "user" | "admin"
    color = Column(String, default="#007AFF")
    manager_id = Column(Integer, ForeignKey("users.id"), nullable=True, index=True)
    created_at = Column(DateTime, default=datetime.utcnow)


class Task(Base):
    __tablename__ = "tasks"
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    title = Column(String, nullable=False)
    type = Column(String, nullable=False)           # "recurring" | "onetime"
    days = Column(String, nullable=True)            # JSON list of ints, JS weekdays 0=Sun..6=Sat
    date = Column(String, nullable=True)            # YYYY-MM-DD for one-time
    created_at = Column(DateTime, default=datetime.utcnow)


class StatusEntry(Base):
    __tablename__ = "status_entries"
    id = Column(Integer, primary_key=True)
    task_id = Column(Integer, ForeignKey("tasks.id"), nullable=False, index=True)
    date = Column(String, nullable=False)           # YYYY-MM-DD
    status = Column(String, default="todo")         # todo | processing | done
    comment = Column(String, default="")            # optional note, e.g. when done
    __table_args__ = (UniqueConstraint("task_id", "date", name="uq_task_date"),)


class DoneEvent(Base):
    """One row per time a task is marked done on a date (so 'done' is countable)."""
    __tablename__ = "done_events"
    id = Column(Integer, primary_key=True)
    task_id = Column(Integer, ForeignKey("tasks.id"), nullable=False, index=True)
    date = Column(String, nullable=False, index=True)   # YYYY-MM-DD
    note = Column(String, default="")                   # optional note for this one
    created_at = Column(DateTime, default=datetime.utcnow)


Base.metadata.create_all(engine)


def migrate():
    """Bring an older tasks.db up to the current schema (email -> username,
    add password_plain). Safe to run on every start; only acts if needed.
    SQLite-only: a fresh Postgres gets the right schema from create_all()."""
    if engine.dialect.name != "sqlite":
        return
    from sqlalchemy import text
    with engine.begin() as conn:
        cols = [r[1] for r in conn.execute(text("PRAGMA table_info(users)"))]
        if "email" in cols and "username" not in cols:
            conn.execute(text("ALTER TABLE users RENAME COLUMN email TO username"))
            cols = [c if c != "email" else "username" for c in cols]
            # Old builds seeded the admin as an email; collapse it to the new
            # username so seed_admin() doesn't create a duplicate admin account.
            conn.execute(
                text("UPDATE users SET username=:u WHERE username='admin@taskapp.local'"),
                {"u": ADMIN_USERNAME})
        if "password_plain" not in cols:
            conn.execute(text(
                "ALTER TABLE users ADD COLUMN password_plain VARCHAR DEFAULT ''"))
            # Backfill the seeded admin's copyable password (its hash is the
            # default ADMIN_PASSWORD); others stay blank until reset.
            conn.execute(
                text("UPDATE users SET password_plain=:p "
                     "WHERE username=:u AND (password_plain IS NULL OR password_plain='')"),
                {"p": ADMIN_PASSWORD, "u": ADMIN_USERNAME})

        if "manager_id" not in cols:
            conn.execute(text("ALTER TABLE users ADD COLUMN manager_id INTEGER"))

        scols = [r[1] for r in conn.execute(text("PRAGMA table_info(status_entries)"))]
        if "comment" not in scols:
            conn.execute(text(
                "ALTER TABLE status_entries ADD COLUMN comment VARCHAR DEFAULT ''"))


migrate()


# ---------------------------------------------------------------- helpers
def js_weekday(date_str: str) -> int:
    """Return weekday using JS convention 0=Sun .. 6=Sat to match the frontend."""
    d = datetime.strptime(date_str, "%Y-%m-%d").date()
    return (d.weekday() + 1) % 7  # python Mon=0..Sun=6 -> JS Sun=0..Sat=6


def task_applies(task: Task, date_str: str) -> bool:
    if task.type == "recurring":
        days = json.loads(task.days or "[]")
        return js_weekday(date_str) in days
    return task.date == date_str


def serialize_user(u: User, include_secret: bool = False) -> dict:
    data = {"id": u.id, "username": u.username, "name": u.name,
            "role": u.role, "color": u.color, "manager_id": u.manager_id}
    if include_secret:
        data["password"] = u.password_plain or ""
    return data


def serialize_task(t: Task, status_val: str, comment: str = "", done=None) -> dict:
    done = done or []
    return {
        "id": t.id, "user_id": t.user_id, "title": t.title,
        "type": t.type, "days": json.loads(t.days) if t.days else None,
        "date": t.date, "status": status_val, "comment": comment or "",
        "done_count": len(done), "done": done,
    }


def done_list(db: Session, task_id: int, date_str: str) -> list:
    evs = (db.query(DoneEvent).filter_by(task_id=task_id, date=date_str)
             .order_by(DoneEvent.created_at, DoneEvent.id).all())
    return [{"id": e.id, "note": e.note or "",
             "at": e.created_at.strftime("%H:%M") if e.created_at else ""} for e in evs]


def status_info(db: Session, task_id: int, date_str: str):
    """Return (status, comment, done_events) for a task on a date."""
    row = db.query(StatusEntry).filter_by(task_id=task_id, date=date_str).first()
    status = row.status if row else "todo"
    comment = (row.comment or "") if row else ""
    return status, comment, done_list(db, task_id, date_str)


def create_token(user_id: int) -> str:
    payload = {"sub": str(user_id),
               "exp": datetime.utcnow() + timedelta(days=TOKEN_DAYS)}
    return jwt.encode(payload, SECRET_KEY, algorithm=ALGO)


# ---------------------------------------------------------------- app + auth deps
app = FastAPI(title="Daily Tasks")
app.add_middleware(
    CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"],
)
bearer = HTTPBearer(auto_error=False)


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def current_user(cred: HTTPAuthorizationCredentials = Depends(bearer),
                 db: Session = Depends(get_db)) -> User:
    if cred is None:
        raise HTTPException(401, "Not authenticated")
    try:
        data = jwt.decode(cred.credentials, SECRET_KEY, algorithms=[ALGO])
        uid = int(data["sub"])
    except Exception:
        raise HTTPException(401, "Invalid or expired token")
    u = db.get(User, uid)
    if not u:
        raise HTTPException(401, "User not found")
    return u


def require_admin(u: User = Depends(current_user)) -> User:
    if u.role != "admin":
        raise HTTPException(403, "Admin only")
    return u


# ---------------------------------------------------------------- schemas
class LoginIn(BaseModel):
    username: str
    password: str


class UserIn(BaseModel):
    name: str
    username: str
    password: str
    role: str = "user"


class UserEditIn(BaseModel):
    name: str | None = None
    username: str | None = None


class PasswordIn(BaseModel):
    password: str


class TaskIn(BaseModel):
    title: str
    type: str                      # recurring | onetime
    days: list[int] | None = None  # JS weekdays 0=Sun..6=Sat
    date: str | None = None        # YYYY-MM-DD for onetime
    user_id: int | None = None     # admin may assign to another user


class BulkTaskIn(BaseModel):
    titles: list[str]              # one task per title, all share the settings below
    type: str                      # recurring | onetime
    days: list[int] | None = None  # JS weekdays 0=Sun..6=Sat
    date: str | None = None        # YYYY-MM-DD for onetime
    user_id: int | None = None     # admin may assign to another user


class TaskEditIn(BaseModel):
    title: str | None = None
    type: str | None = None
    days: list[int] | None = None
    date: str | None = None


class StatusIn(BaseModel):
    task_id: int
    date: str
    status: str
    comment: str | None = None     # optional note saved with the status


class DoneIn(BaseModel):
    task_id: int
    date: str
    note: str | None = None        # optional note for this one "done"


class NoteIn(BaseModel):
    note: str | None = None


# ---------------------------------------------------------------- auth routes
@app.post("/api/auth/login")
def login(body: LoginIn, db: Session = Depends(get_db)):
    u = db.query(User).filter(User.username == body.username.lower().strip()).first()
    if not u or not pwd.verify(body.password, u.password_hash):
        raise HTTPException(401, "Wrong username or password")
    return {"token": create_token(u.id), "user": serialize_user(u)}


@app.get("/api/me")
def me(u: User = Depends(current_user)):
    return serialize_user(u)


# ---------------------------------------------------------------- user mgmt (admin)
# Each admin manages only their own users (User.manager_id == admin.id).
@app.get("/api/users")
def list_users(admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    return [serialize_user(u, include_secret=True)
            for u in db.query(User).filter(User.manager_id == admin.id)
                       .order_by(User.created_at).all()]


@app.post("/api/users")
def create_user(body: UserIn, admin: User = Depends(require_admin),
                db: Session = Depends(get_db)):
    username = body.username.lower().strip()
    if not username:
        raise HTTPException(400, "Username is required")
    if db.query(User).filter(User.username == username).first():
        raise HTTPException(400, "That username is taken")
    count = db.query(User).count()
    u = User(username=username, name=body.name.strip(),
             password_hash=pwd.hash(body.password), password_plain=body.password,
             role="admin" if body.role == "admin" else "user",
             color=AVATAR_COLORS[count % len(AVATAR_COLORS)],
             manager_id=admin.id)              # new user belongs to its creator
    db.add(u)
    db.commit()
    db.refresh(u)
    return serialize_user(u, include_secret=True)


@app.put("/api/users/{user_id}")
def edit_user(user_id: int, body: UserEditIn,
              admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    u = db.get(User, user_id)
    if not u or u.manager_id != admin.id:
        raise HTTPException(404, "User not found")
    if body.name is not None and body.name.strip():
        u.name = body.name.strip()
    if body.username is not None:
        username = body.username.lower().strip()
        if not username:
            raise HTTPException(400, "Username can't be empty")
        clash = db.query(User).filter(User.username == username, User.id != user_id).first()
        if clash:
            raise HTTPException(400, "That username is taken")
        u.username = username
    db.commit()
    db.refresh(u)
    return serialize_user(u, include_secret=True)


@app.put("/api/users/{user_id}/password")
def reset_password(user_id: int, body: PasswordIn,
                   admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    u = db.get(User, user_id)
    if not u or u.manager_id != admin.id:
        raise HTTPException(404, "User not found")
    u.password_hash = pwd.hash(body.password)
    u.password_plain = body.password
    db.commit()
    return serialize_user(u, include_secret=True)


@app.delete("/api/users/{user_id}", status_code=204)
def delete_user(user_id: int, admin: User = Depends(require_admin),
                db: Session = Depends(get_db)):
    if user_id == admin.id:
        raise HTTPException(400, "You can't delete your own account")
    u = db.get(User, user_id)
    if u and u.manager_id != admin.id:
        raise HTTPException(403, "Not one of your users")
    if not u:
        raise HTTPException(404, "User not found")
    task_ids = [t.id for t in db.query(Task).filter(Task.user_id == user_id).all()]
    if task_ids:
        db.query(StatusEntry).filter(StatusEntry.task_id.in_(task_ids)).delete(
            synchronize_session=False)
    db.query(Task).filter(Task.user_id == user_id).delete(synchronize_session=False)
    db.delete(u)
    db.commit()


# ---------------------------------------------------------------- tasks
def resolve_target(u: User, body_user_id, db: Session) -> int:
    """Whose task this is: yourself, or one of your own users if you're an admin."""
    if body_user_id and body_user_id != u.id:
        if u.role != "admin":
            raise HTTPException(403, "Only admin can assign tasks to others")
        target = db.get(User, body_user_id)
        if not target:
            raise HTTPException(404, "Target user not found")
        if target.manager_id != u.id:
            raise HTTPException(403, "Not one of your users")
        return body_user_id
    return u.id


def validate_schedule(type_, days, date):
    if type_ not in ("recurring", "onetime"):
        raise HTTPException(400, "Bad task type")
    if type_ == "recurring" and not days:
        raise HTTPException(400, "Pick at least one day")
    if type_ == "onetime" and not date:
        raise HTTPException(400, "One-time tasks need a date")


def make_task(target_id, title, type_, days, date) -> Task:
    return Task(user_id=target_id, title=title.strip(), type=type_,
                days=json.dumps(sorted(days)) if days else None, date=date)


def can_manage_task(u: User, t: Task, db: Session) -> bool:
    """A task is yours if it's your own, or you're the admin who owns its user."""
    if t.user_id == u.id:
        return True
    if u.role == "admin":
        owner = db.get(User, t.user_id)
        return bool(owner and owner.manager_id == u.id)
    return False


@app.post("/api/tasks")
def create_task(body: TaskIn, u: User = Depends(current_user),
                db: Session = Depends(get_db)):
    target_id = resolve_target(u, body.user_id, db)
    validate_schedule(body.type, body.days, body.date)
    t = make_task(target_id, body.title, body.type, body.days, body.date)
    db.add(t)
    db.commit()
    db.refresh(t)
    return serialize_task(t, "todo")


@app.post("/api/tasks/bulk")
def create_tasks_bulk(body: BulkTaskIn, u: User = Depends(current_user),
                      db: Session = Depends(get_db)):
    """Create many tasks at once — all share the same type/days/date and user."""
    target_id = resolve_target(u, body.user_id, db)
    validate_schedule(body.type, body.days, body.date)
    titles = [t.strip() for t in body.titles if t and t.strip()]
    if not titles:
        raise HTTPException(400, "Add at least one task")
    tasks = [make_task(target_id, title, body.type, body.days, body.date)
             for title in titles]
    db.add_all(tasks)
    db.commit()
    for t in tasks:
        db.refresh(t)
    return {"created": len(tasks), "tasks": [serialize_task(t, "todo") for t in tasks]}


@app.get("/api/users/{user_id}/tasks")
def list_user_tasks(user_id: int, u: User = Depends(current_user),
                    db: Session = Depends(get_db)):
    """All of a user's tasks (any date) — for the manage/edit sheet."""
    if user_id != u.id:
        if u.role != "admin":
            raise HTTPException(403, "Admin only")
        target = db.get(User, user_id)
        if not target or target.manager_id != u.id:
            raise HTTPException(404, "User not found")
    tasks = db.query(Task).filter(Task.user_id == user_id).order_by(Task.created_at).all()
    return [serialize_task(t, "todo") for t in tasks]


@app.put("/api/tasks/{task_id}")
def update_task(task_id: int, body: TaskEditIn, u: User = Depends(current_user),
                db: Session = Depends(get_db)):
    t = db.get(Task, task_id)
    if not t:
        raise HTTPException(404, "Task not found")
    if not can_manage_task(u, t, db):
        raise HTTPException(403, "Not your task")
    if body.title is not None and body.title.strip():
        t.title = body.title.strip()
    if body.type is not None or body.days is not None or body.date is not None:
        new_type = body.type or t.type
        cur_days = json.loads(t.days) if t.days else None
        new_days = body.days if body.days is not None else cur_days
        new_date = body.date if body.date is not None else t.date
        validate_schedule(new_type, new_days if new_type == "recurring" else None,
                          new_date if new_type == "onetime" else None)
        t.type = new_type
        t.days = json.dumps(sorted(new_days)) if (new_type == "recurring" and new_days) else None
        t.date = new_date if new_type == "onetime" else None
    db.commit()
    db.refresh(t)
    return serialize_task(t, "todo")


@app.delete("/api/tasks/{task_id}", status_code=204)
def delete_task(task_id: int, u: User = Depends(current_user),
                db: Session = Depends(get_db)):
    t = db.get(Task, task_id)
    if not t:
        raise HTTPException(404, "Task not found")
    if not can_manage_task(u, t, db):
        raise HTTPException(403, "Not your task")
    db.query(StatusEntry).filter(StatusEntry.task_id == task_id).delete(
        synchronize_session=False)
    db.delete(t)
    db.commit()


@app.post("/api/status")
def set_status(body: StatusIn, u: User = Depends(current_user),
               db: Session = Depends(get_db)):
    if body.status not in ("todo", "processing", "done"):
        raise HTTPException(400, "Bad status")
    t = db.get(Task, body.task_id)
    if not t:
        raise HTTPException(404, "Task not found")
    if not can_manage_task(u, t, db):
        raise HTTPException(403, "Not your task")
    row = db.query(StatusEntry).filter_by(task_id=body.task_id, date=body.date).first()
    if row:
        row.status = body.status
        if body.comment is not None:        # only touch the note when one is sent
            row.comment = body.comment.strip()
    else:
        db.add(StatusEntry(task_id=body.task_id, date=body.date, status=body.status,
                           comment=(body.comment or "").strip()))
    db.commit()
    return {"ok": True}


def _set_status_row(db, task_id, date, status):
    row = db.query(StatusEntry).filter_by(task_id=task_id, date=date).first()
    if row:
        row.status = status
    else:
        db.add(StatusEntry(task_id=task_id, date=date, status=status, comment=""))


@app.post("/api/done")
def add_done(body: DoneIn, u: User = Depends(current_user),
             db: Session = Depends(get_db)):
    """Record one 'done' for a task on a date (repeatable, optional note)."""
    t = db.get(Task, body.task_id)
    if not t:
        raise HTTPException(404, "Task not found")
    if not can_manage_task(u, t, db):
        raise HTTPException(403, "Not your task")
    db.add(DoneEvent(task_id=body.task_id, date=body.date,
                     note=(body.note or "").strip()))
    _set_status_row(db, body.task_id, body.date, "done")
    db.commit()
    done = done_list(db, body.task_id, body.date)
    return {"count": len(done), "done": done, "status": "done"}


@app.put("/api/done/{event_id}")
def edit_done_note(event_id: int, body: NoteIn, u: User = Depends(current_user),
                   db: Session = Depends(get_db)):
    e = db.get(DoneEvent, event_id)
    if not e:
        raise HTTPException(404, "Not found")
    t = db.get(Task, e.task_id)
    if not t or not can_manage_task(u, t, db):
        raise HTTPException(403, "Not your task")
    e.note = (body.note or "").strip()
    db.commit()
    return {"ok": True}


@app.delete("/api/done/{event_id}")
def remove_done(event_id: int, u: User = Depends(current_user),
                db: Session = Depends(get_db)):
    """Undo one 'done'. If none remain, the task drops back to To Do."""
    e = db.get(DoneEvent, event_id)
    if not e:
        raise HTTPException(404, "Not found")
    t = db.get(Task, e.task_id)
    if not t or not can_manage_task(u, t, db):
        raise HTTPException(403, "Not your task")
    task_id, date = e.task_id, e.date
    db.delete(e)
    db.commit()
    done = done_list(db, task_id, date)
    if not done:
        _set_status_row(db, task_id, date, "todo")
        db.commit()
    return {"count": len(done), "done": done,
            "status": "done" if done else "todo"}


@app.get("/api/my/day")
def my_day(date: str, u: User = Depends(current_user), db: Session = Depends(get_db)):
    tasks = db.query(Task).filter(Task.user_id == u.id).all()
    out = [serialize_task(t, *status_info(db, t.id, date))
           for t in tasks if task_applies(t, date)]
    return {"date": date, "tasks": out}


# ---------------------------------------------------------------- admin dashboard
@app.get("/api/admin/day")
def admin_day(date: str, admin: User = Depends(require_admin),
              db: Session = Depends(get_db)):
    users = (db.query(User).filter(User.manager_id == admin.id)
               .order_by(User.created_at).all())
    result, total, done, processing = [], 0, 0, 0
    for usr in users:
        tasks = db.query(Task).filter(Task.user_id == usr.id).all()
        applied = []
        for t in tasks:
            if task_applies(t, date):
                s, c, dn = status_info(db, t.id, date)
                applied.append(serialize_task(t, s, c, dn))
                total += 1
                if s == "done":
                    done += 1
                elif s == "processing":
                    processing += 1
        result.append({**serialize_user(usr), "tasks": applied})
    return {
        "date": date,
        "users": result,
        "totals": {"total": total, "done": done,
                   "processing": processing, "todo": total - done - processing},
    }


DAY_NAMES = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"]


@app.get("/api/admin/report")
def admin_report(date: str, admin: User = Depends(require_admin),
                 db: Session = Depends(get_db)):
    """Download a CSV of every user's tasks + status + notes for the given date."""
    users = (db.query(User).filter(User.manager_id == admin.id)
               .order_by(User.created_at).all())
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Date", "User", "Username", "Task", "Repeat", "Status",
                "Done count", "Notes"])
    status_label = {"todo": "To Do", "processing": "Processing", "done": "Done"}
    for usr in users:
        tasks = db.query(Task).filter(Task.user_id == usr.id).all()
        applied = [t for t in tasks if task_applies(t, date)]
        if not applied:
            w.writerow([date, usr.name, usr.username, "(no tasks)", "", "", "", ""])
        for t in applied:
            s, c, dn = status_info(db, t.id, date)
            if t.type == "recurring":
                repeat = " ".join(DAY_NAMES[d] for d in json.loads(t.days or "[]"))
            else:
                repeat = "One-time"
            done_notes = "; ".join(f"{i+1}. {e['note']}" if e['note'] else f"{i+1}."
                                   for i, e in enumerate(dn))
            note_cell = done_notes or c
            w.writerow([date, usr.name, usr.username, t.title, repeat,
                        status_label.get(s, s), len(dn), note_cell])
    csv_bytes = buf.getvalue()
    filename = f"task4u-report-{date}.csv"
    return Response(content=csv_bytes, media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'})


# ---------------------------------------------------------------- frontend / PWA
STATIC = BASE_DIR / "static"


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


# Served from the root path on purpose: a service worker can only control the
# pages under its own URL, so /sw.js gives it scope over the whole app.
@app.get("/sw.js")
def service_worker():
    return FileResponse(STATIC / "sw.js", media_type="application/javascript",
                        headers={"Cache-Control": "no-cache"})


@app.get("/manifest.webmanifest")
def manifest():
    return FileResponse(STATIC / "manifest.webmanifest",
                        media_type="application/manifest+json")


@app.get("/{icon}.png")
def icon(icon: str):
    # only allow the known PWA icons, not arbitrary file reads
    allowed = {"icon-192", "icon-512", "icon-maskable-512", "apple-touch-icon"}
    if icon not in allowed:
        raise HTTPException(404, "Not found")
    return FileResponse(STATIC / f"{icon}.png", media_type="image/png")


# ---------------------------------------------------------------- seed admin
def seed_admin():
    db = SessionLocal()
    try:
        if not db.query(User).filter(User.username == ADMIN_USERNAME).first():
            db.add(User(username=ADMIN_USERNAME, name=ADMIN_NAME,
                        password_hash=pwd.hash(ADMIN_PASSWORD),
                        password_plain=ADMIN_PASSWORD,
                        role="admin", color="#1C1C1E"))
            db.commit()
            print(f"[seed] Created admin: {ADMIN_USERNAME} / {ADMIN_PASSWORD}  "
                  f"(change ADMIN_PASSWORD in production!)")
    finally:
        db.close()


seed_admin()
