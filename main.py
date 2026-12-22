"""Bookfinder backend: accounts, sessions and bookmarks, stored in SQLite.

Run:  uvicorn main:app --reload      then open http://127.0.0.1:8000
"""
import hashlib
import hmac
import os
import re
import secrets
import sqlite3
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, field_validator

BASE = Path(__file__).parent
DB_PATH = os.environ.get("BOOKFINDER_DB", str(BASE / "bookfinder.db"))
COOKIE = "bf_session"
SESSION_DAYS = 30
MAX_BOOKMARKS = 1000

SCHEMA = """
PRAGMA journal_mode=WAL;

CREATE TABLE IF NOT EXISTS users (
    id            INTEGER PRIMARY KEY,
    username      TEXT NOT NULL UNIQUE COLLATE NOCASE,
    password_hash TEXT NOT NULL,
    created_at    INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at INTEGER NOT NULL,
    expires_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id);

CREATE TABLE IF NOT EXISTS bookmarks (
    id                 INTEGER PRIMARY KEY,
    user_id            INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    work_key           TEXT NOT NULL,
    title              TEXT NOT NULL,
    author             TEXT NOT NULL DEFAULT '',
    author_key         TEXT,
    cover_id           INTEGER,
    first_publish_year INTEGER,
    ia                 TEXT,
    ebook_access       TEXT,
    added_at           INTEGER NOT NULL,
    UNIQUE (user_id, work_key)
);
CREATE INDEX IF NOT EXISTS idx_bookmarks_user_added ON bookmarks(user_id, added_at);

CREATE TABLE IF NOT EXISTS bookmark_genres (
    bookmark_id INTEGER NOT NULL REFERENCES bookmarks(id) ON DELETE CASCADE,
    genre       TEXT NOT NULL,
    PRIMARY KEY (bookmark_id, genre)
);
CREATE INDEX IF NOT EXISTS idx_bookmark_genres_genre ON bookmark_genres(genre);
"""


# ---------------------------------------------------------------- database
def connect() -> sqlite3.Connection:
    # One connection per request, so sharing it across worker threads is safe.
    con = sqlite3.connect(DB_PATH, timeout=10, check_same_thread=False)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys=ON")
    return con


def get_db():
    con = connect()
    try:
        yield con
    finally:
        con.close()


@asynccontextmanager
async def lifespan(_: FastAPI):
    con = connect()
    con.executescript(SCHEMA)
    con.commit()
    con.close()
    yield


app = FastAPI(title="Bookfinder API", lifespan=lifespan)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    resp = await call_next(request)
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("X-Frame-Options", "DENY")
    resp.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    if request.url.path.startswith("/api/"):
        resp.headers["Cache-Control"] = "no-store"
    return resp


# ---------------------------------------------------------------- passwords
def hash_password(password: str) -> str:
    salt = os.urandom(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return f"scrypt${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        _, salt, digest = stored.split("$")
        calc = hashlib.scrypt(
            password.encode(), salt=bytes.fromhex(salt), n=2**14, r=8, p=1, dklen=32
        )
        return hmac.compare_digest(calc, bytes.fromhex(digest))
    except Exception:
        return False


# Verified against when the username does not exist, so timing doesn't reveal it.
DUMMY_HASH = hash_password("not-a-real-password")


# ---------------------------------------------------------------- sessions
def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def secure_cookie(request: Request) -> bool:
    return os.environ.get("BOOKFINDER_SECURE_COOKIES") == "1" or request.url.scheme == "https"


def start_session(db: sqlite3.Connection, user_id: int, request: Request, response: Response):
    now = int(time.time())
    db.execute("DELETE FROM sessions WHERE expires_at < ?", (now,))
    token = secrets.token_urlsafe(32)
    db.execute(
        "INSERT INTO sessions(token_hash, user_id, created_at, expires_at) VALUES (?,?,?,?)",
        (token_hash(token), user_id, now, now + SESSION_DAYS * 86400),
    )
    db.commit()
    response.set_cookie(
        COOKIE,
        token,
        max_age=SESSION_DAYS * 86400,
        httponly=True,
        samesite="lax",
        secure=secure_cookie(request),
        path="/",
    )


def current_user(request: Request, db: sqlite3.Connection = Depends(get_db)):
    token = request.cookies.get(COOKIE)
    if not token:
        return None
    return db.execute(
        "SELECT u.id, u.username FROM sessions s JOIN users u ON u.id = s.user_id "
        "WHERE s.token_hash = ? AND s.expires_at > ?",
        (token_hash(token), int(time.time())),
    ).fetchone()


def require_user(user=Depends(current_user)):
    if user is None:
        raise HTTPException(401, "Please log in.")
    return user


# ---------------------------------------------------------------- login throttle
FAILS: dict[str, list[float]] = {}
WINDOW, MAX_FAILS = 900, 5


def throttle_check(key: str):
    now = time.time()
    if len(FAILS) > 10000:
        FAILS.clear()
    recent = [t for t in FAILS.get(key, []) if now - t < WINDOW]
    FAILS[key] = recent
    if len(recent) >= MAX_FAILS:
        raise HTTPException(429, "Too many failed attempts. Try again in a few minutes.")


# ---------------------------------------------------------------- accounts
USERNAME_RE = re.compile(r"^[A-Za-z0-9_]{3,30}$")


class Credentials(BaseModel):
    username: str = Field(max_length=100)
    password: str = Field(max_length=200)


@app.post("/api/register", status_code=201)
def register(body: Credentials, request: Request, response: Response,
             db: sqlite3.Connection = Depends(get_db)):
    username = body.username.strip()
    if not USERNAME_RE.match(username):
        raise HTTPException(400, "Username must be 3 to 30 letters, numbers or underscores.")
    if len(body.password) < 8:
        raise HTTPException(400, "Password must be at least 8 characters.")
    try:
        cur = db.execute(
            "INSERT INTO users(username, password_hash, created_at) VALUES (?,?,?)",
            (username, hash_password(body.password), int(time.time())),
        )
        db.commit()
    except sqlite3.IntegrityError:
        raise HTTPException(409, "That username is taken. Try another one.")
    start_session(db, cur.lastrowid, request, response)
    return {"user": {"username": username}}


@app.post("/api/login")
def login(body: Credentials, request: Request, response: Response,
          db: sqlite3.Connection = Depends(get_db)):
    username = body.username.strip()
    key = f"{request.client.host if request.client else '?'}|{username.lower()}"
    throttle_check(key)
    row = db.execute(
        "SELECT id, username, password_hash FROM users WHERE username = ?", (username,)
    ).fetchone()
    ok = verify_password(body.password, row["password_hash"] if row else DUMMY_HASH)
    if not row or not ok:
        FAILS.setdefault(key, []).append(time.time())
        raise HTTPException(401, "Wrong username or password.")
    FAILS.pop(key, None)
    start_session(db, row["id"], request, response)
    return {"user": {"username": row["username"]}}


@app.post("/api/logout")
def logout(request: Request, response: Response, db: sqlite3.Connection = Depends(get_db)):
    token = request.cookies.get(COOKIE)
    if token:
        db.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash(token),))
        db.commit()
    response.delete_cookie(COOKIE, path="/")
    return {"ok": True}


@app.get("/api/me")
def me(user=Depends(current_user)):
    return {"user": {"username": user["username"]} if user else None}


# ---------------------------------------------------------------- bookmarks
class BookmarkIn(BaseModel):
    work_key: str
    title: str = Field(min_length=1, max_length=300)
    author: str = Field(default="", max_length=300)
    author_key: Optional[str] = Field(default=None, max_length=30)
    cover_id: Optional[int] = None
    first_publish_year: Optional[int] = Field(default=None, ge=-3000, le=2100)
    ia: Optional[str] = Field(default=None, max_length=200)
    ebook_access: Optional[str] = Field(default=None, max_length=30)
    genres: list[str] = Field(default_factory=list, max_length=10)

    @field_validator("work_key")
    @classmethod
    def valid_key(cls, v: str) -> str:
        if not re.fullmatch(r"/works/OL\d+W", v):
            raise ValueError("invalid work key")
        return v

    @field_validator("genres")
    @classmethod
    def clean_genres(cls, v: list[str]) -> list[str]:
        out = []
        for g in v:
            g = g.strip()
            if not 1 <= len(g) <= 40:
                raise ValueError("invalid genre")
            if g not in out:
                out.append(g)
        return out


def all_genres(db: sqlite3.Connection, user_id: int) -> dict[int, list[str]]:
    rows = db.execute(
        "SELECT g.bookmark_id, g.genre FROM bookmark_genres g "
        "JOIN bookmarks b ON b.id = g.bookmark_id WHERE b.user_id = ? ORDER BY g.genre",
        (user_id,),
    ).fetchall()
    out: dict[int, list[str]] = {}
    for r in rows:
        out.setdefault(r["bookmark_id"], []).append(r["genre"])
    return out


def serialize(row: sqlite3.Row, genres: list[str]) -> dict:
    d = {k: row[k] for k in row.keys() if k != "user_id"}
    d["genres"] = genres
    return d


@app.get("/api/bookmarks")
def list_bookmarks(
    sort: str = Query("newest", pattern="^(newest|oldest)$"),
    since_days: Optional[int] = Query(None, ge=1, le=3650),
    genre: Optional[str] = Query(None, min_length=1, max_length=40),
    user=Depends(require_user),
    db: sqlite3.Connection = Depends(get_db),
):
    where, args = ["b.user_id = ?"], [user["id"]]
    if since_days:
        where.append("b.added_at >= ?")
        args.append(int(time.time()) - since_days * 86400)
    if genre:
        where.append(
            "EXISTS (SELECT 1 FROM bookmark_genres g WHERE g.bookmark_id = b.id AND g.genre = ?)"
        )
        args.append(genre)
    direction = "DESC" if sort == "newest" else "ASC"
    rows = db.execute(
        f"SELECT b.* FROM bookmarks b WHERE {' AND '.join(where)} "
        f"ORDER BY b.added_at {direction}, b.id {direction} LIMIT {MAX_BOOKMARKS}",
        args,
    ).fetchall()

    genre_map = all_genres(db, user["id"])
    counts: dict[str, int] = {}
    for gl in genre_map.values():
        for g in gl:
            counts[g] = counts.get(g, 0) + 1
    total = db.execute(
        "SELECT COUNT(*) FROM bookmarks WHERE user_id = ?", (user["id"],)
    ).fetchone()[0]
    return {
        "items": [serialize(r, genre_map.get(r["id"], [])) for r in rows],
        "total": total,
        "genres": [{"genre": g, "count": counts[g]} for g in sorted(counts, key=str.lower)],
    }


@app.post("/api/bookmarks")
def add_bookmark(body: BookmarkIn, response: Response, user=Depends(require_user),
                 db: sqlite3.Connection = Depends(get_db)):
    def existing():
        return db.execute(
            "SELECT * FROM bookmarks WHERE user_id = ? AND work_key = ?",
            (user["id"], body.work_key),
        ).fetchone()

    row = existing()
    if row is None:
        count = db.execute(
            "SELECT COUNT(*) FROM bookmarks WHERE user_id = ?", (user["id"],)
        ).fetchone()[0]
        if count >= MAX_BOOKMARKS:
            raise HTTPException(400, f"You can save up to {MAX_BOOKMARKS} bookmarks.")
        try:
            cur = db.execute(
                "INSERT INTO bookmarks(user_id, work_key, title, author, author_key, cover_id, "
                "first_publish_year, ia, ebook_access, added_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (user["id"], body.work_key, body.title, body.author, body.author_key,
                 body.cover_id, body.first_publish_year, body.ia, body.ebook_access,
                 int(time.time())),
            )
            db.executemany(
                "INSERT INTO bookmark_genres(bookmark_id, genre) VALUES (?,?)",
                [(cur.lastrowid, g) for g in body.genres],
            )
            db.commit()
            response.status_code = 201
        except sqlite3.IntegrityError:  # double-click race: another request saved it first
            db.rollback()
        row = existing()
    genres = [r["genre"] for r in db.execute(
        "SELECT genre FROM bookmark_genres WHERE bookmark_id = ? ORDER BY genre", (row["id"],))]
    return serialize(row, genres)


@app.delete("/api/bookmarks/{bookmark_id}", status_code=204)
def delete_bookmark(bookmark_id: int, user=Depends(require_user),
                    db: sqlite3.Connection = Depends(get_db)):
    cur = db.execute(
        "DELETE FROM bookmarks WHERE id = ? AND user_id = ?", (bookmark_id, user["id"])
    )
    db.commit()
    if cur.rowcount == 0:
        raise HTTPException(404, "Bookmark not found.")
    return Response(status_code=204)


# ---------------------------------------------------------------- website
@app.get("/", include_in_schema=False)
def index():
    return FileResponse(BASE / "index.html", headers={"Cache-Control": "no-cache"})
