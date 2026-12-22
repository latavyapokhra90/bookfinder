# Bookfinder

Search any book, see whether you can read it for free or need to buy it, and get suggestions for what to read next. Log in to bookmark books and filter your saved list by genre or by when you added them.

<!-- After you deploy, add your live link here, for example: **Live demo:** https://your-app-url -->

![Bookfinder home page](docs/screenshot.png)

![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)
![SQLite](https://img.shields.io/badge/SQLite-003B57?logo=sqlite&logoColor=white)
![JavaScript](https://img.shields.io/badge/JavaScript-vanilla-F7DF1E?logo=javascript&logoColor=black)

## What it does

**Find books**
- Search by title, author or topic, and narrow results by genre, language or "free to read only".
- Open any book for its description, the author's biography, cover and publication year.
- See where to read it: free copies on Internet Archive and Project Gutenberg, and paid copies on Google Books with the price.
- Get "You might also like" suggestions based on the book's subjects and author.

**Browse**
- A **Trending** page with sideways-scrolling rows of popular books for each genre.
- A **Genres** menu, listed alphabetically. Each genre shows its books from most famous to least famous.
- A home page with this week's top 10 trending books.

**Your library (needs an account)**
- Create an account and log in. You stay logged in for 30 days.
- Bookmark any book from its page.
- On the Bookmarks page, sort by time added, filter by when you added a book (last 24 hours, 7 days, 30 days, year), or filter by genre.

**Works like a normal website**
- Back, Forward and refresh behave as expected, and every page has its own address, for example `#/genre/Fantasy`, `#/search?q=dune` or `#/book/OL45883W`. Copy the address to share a book or genre page.

## Quick start

You need Python 3.10 or newer.

```bash
git clone https://github.com/latavyapokhra90/bookfinder.git
cd bookfinder

python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt

uvicorn main:app --reload
```

Open <http://127.0.0.1:8000>. The database file `bookfinder.db` is created automatically on first run. You need an internet connection, because book data loads live from public APIs.

You can also open `index.html` directly, or host it on GitHub Pages. Searching and browsing still work, but the login and bookmark buttons stay hidden because there is no backend.

## How it works

```
Browser (index.html)
   │  book data: search, trending, covers, descriptions
   ├──────────────► Open Library · Gutendex · Google Books · Wikipedia
   │
   │  accounts and bookmarks
   └──────────────► FastAPI (main.py) ──► SQLite (bookfinder.db)
```

- The page talks to the public book APIs directly. Each section of a book page loads on its own with a 9-second timeout, so one slow service can't block the rest.
- Only accounts and bookmarks go through the backend, which keeps them in SQLite.
- FastAPI also serves `index.html` at `/`, so the app is one process with no CORS setup.

### Data sources

| Source | Used for |
|---|---|
| [Open Library](https://openlibrary.org/developers/api) | Search, trending, descriptions, author bios, covers, subjects, Internet Archive availability |
| [Internet Archive](https://archive.org) | Free reading and borrowing links |
| [Project Gutenberg](https://www.gutenberg.org) via [Gutendex](https://gutendex.com) | Free public-domain ebooks |
| [Google Books](https://developers.google.com/books) | Fallback descriptions, free-preview and buy links, prices |
| [Wikipedia](https://en.wikipedia.org/api/rest_v1/) | Fallback author summaries |

None of them needs an API key.

### Database

SQLite fits this project because the data is relational (users have bookmarks, and bookmarks have genres), the main features are filters and sorting that SQL handles natively, and it needs no separate server. The schema is standard SQL, so moving to PostgreSQL later is straightforward.

| Table | Purpose |
|---|---|
| `users` | Username (unique, case-insensitive), scrypt password hash |
| `sessions` | Hash of each login token, its user and expiry. Deleting a row logs that device out |
| `bookmarks` | One row per saved book. A unique `(user_id, work_key)` pair means a book can only be saved once per user |
| `bookmark_genres` | Links each bookmark to its genres, so the genre filter is an indexed lookup |

### API

| Endpoint | Purpose |
|---|---|
| `POST /api/register` | Create an account and log in |
| `POST /api/login` | Log in |
| `POST /api/logout` | Log out |
| `GET /api/me` | Who is logged in |
| `GET /api/bookmarks?sort=newest\|oldest&since_days=7&genre=Fantasy` | List your bookmarks, with optional filters |
| `POST /api/bookmarks` | Save a book (saving it twice is harmless) |
| `DELETE /api/bookmarks/{id}` | Remove a bookmark |

Interactive API docs are available at `/docs` while the server is running.

## Security

- Passwords are hashed with scrypt and a random salt.
- The login cookie is `HttpOnly` and `SameSite=Lax`, and `Secure` over HTTPS. Only a hash of the token is stored.
- Five failed logins for the same username and address within 15 minutes lock that pair out for a while.
- Database queries are parameterised, and text from outside sources is HTML-escaped before it is shown.
- Every bookmark query is scoped to the logged-in user, so nobody can read or delete another person's bookmarks.

## Project structure

```
index.html          the whole frontend (HTML, CSS and JavaScript)
main.py             FastAPI app: accounts, sessions, bookmarks, serves index.html
requirements.txt    Python dependencies
bookfinder.db       created on first run (not committed)
```

## Deployment

GitHub Pages can host the static site, but it can't run Python, so accounts and bookmarks need a host that does, such as Render, Railway, Fly.io or PythonAnywhere. Use this start command:

```bash
uvicorn main:app --host 0.0.0.0 --port $PORT
```

Two things to set up:
1. **A persistent disk for the database.** Some free tiers wipe the disk on every restart, which would delete all accounts. Point `BOOKFINDER_DB` at a persistent location, for example `BOOKFINDER_DB=/data/bookfinder.db`, and back the file up.
2. **HTTPS cookies.** Set `BOOKFINDER_SECURE_COOKIES=1` if the host terminates HTTPS in front of the app.

## Limitations

- There is no password reset or email verification.
- The app depends on free public APIs, which can be slow or rate-limited. Descriptions and author bios are crowd-sourced, so they can contain typos.
- Genres on a bookmark are guessed from the book's subjects. Books that match none of the app's genres are filed under "Other".
- SQLite allows a single writer on a single server, which is fine for a personal project but not for heavy traffic.

## Roadmap

- "Want to read" and "finished" shelves
- Password reset by email
- Automated tests and a split into separate CSS and JavaScript files
- More free sources, such as Standard Ebooks and Wikisource

## Credits

Book data comes from Open Library, the Internet Archive, Project Gutenberg, Google Books and Wikipedia. Please follow each service's terms of use. The title font is Chic Avenue from FontSpace.
