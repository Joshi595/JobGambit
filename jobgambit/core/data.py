"""The person's data folder and database. Never inside the code folder or a git repo."""
import contextlib
import hashlib
import os
import sqlite3
import sys
import tempfile
import time
from pathlib import Path

# Each entry upgrades the database by one version (PRAGMA user_version). Append only, never edit.
MIGRATIONS = [
    """
    create table jobs (
        key text primary key, title text, company text, location text, country text,
        url text, source text, posted text, first_seen text, deadline text,
        type text, status text default 'new', score real, why text, note text, data text
    );
    create table applications (
        id integer primary key, job_key text, company text, role text, date_applied text,
        status text, method text, folder text, follow_up text, note text, data text
    );
    create table runs (
        id integer primary key, kind text, job_key text, agent text, status text,
        created text default current_timestamp, finished text, error text
    );
    """,
    """
    create table needs (
        id integer primary key, job_key text, kind text, message text, link text, question text,
        created text default current_timestamp, done integer default 0
    );
    """,
    "update jobs set status='expired' where status='filtered' and why like '[expired]%';",  # past the deadline: not less relevant
    """
    create table if not exists sites (kind text, ref text, company text, origin text, found text, last_scan text,
                        last_count integer default 0, fails integer default 0, error text,
                        off integer default 0, primary key (kind, ref));
    """,
    """
    create table if not exists ai_calls (id integer primary key, at text default current_timestamp, step text, job_key text, agent text,
                           model text, input integer, cached integer, output integer, cost_usd real, seconds real, error text);
    create index if not exists ai_calls_key on ai_calls(job_key);
    """,
    # zeros: scans in a row with no jobs on a site that had some; empty_since: the day that reached EMPTY_AFTER
    "alter table sites add column zeros integer default 0;",
    "alter table sites add column empty_since text;",
    # links that aren't web links (javascript:, file:…) came from other people's pages: never shown or opened
    "update jobs set url='' where coalesce(url, '') != '' and lower(url) not like 'http://%' and lower(url) not like 'https://%';",
    # Mail to check: replies the email check couldn't pin to one application or read for sure. Never dropped silently.
    """
    create table if not exists mail_items (id integer primary key, msg_id text unique, date text, frm text, subject text,
                           thread text, signal text, snippet text, app_id integer, candidates text, at text, done integer default 0);
    """,
    # mail_items becomes the log of every application mail: its text (read it in the app, any provider), the AI's
    # summary, auto=1 for what JobGambit settled without asking and note for what it did (Needs you › Filed by itself)
    "alter table mail_items add column body text;",
    "alter table mail_items add column summary text;",
    "alter table mail_items add column auto integer default 0;",
    "alter table mail_items add column note text;",
    # Alerts are written first and sent after: one that didn't arrive is tried again, an interview alert is never lost
    """
    create table if not exists alerts_out (id integer primary key, at text default current_timestamp, event text,
                           title text, body text, key text, tries integer default 0, sent_at text, error text,
                           fallback integer default 0);
    """,
    # The AI ledger in detail, to see where tokens go: fresh input / cache writes / cache reads / output / thinking,
    # API calls in the run, prompt size per part, every model the CLI used, the mode and outcome, the run and its log
    "alter table ai_calls add column fresh integer default 0;",
    "alter table ai_calls add column cache_write integer default 0;",
    "alter table ai_calls add column thinking integer default 0;",
    "alter table ai_calls add column turns integer default 0;",
    "alter table ai_calls add column api_seconds real default 0;",
    "alter table ai_calls add column prompt_chars integer default 0;",
    "alter table ai_calls add column parts text;",
    "alter table ai_calls add column models text;",
    "alter table ai_calls add column mode text default '';",
    "alter table ai_calls add column outcome text default '';",
    "alter table ai_calls add column batch text default '';",
    "alter table ai_calls add column log text default '';",
    """
    create table if not exists ai_steps (call_id integer, n integer, tools text, result_chars integer, fresh integer,
                           cache_write integer, cached integer, output integer, thinking integer, primary key (call_id, n));
    """,
    "alter table ai_calls add column usage_status text default 'unknown';",
    "alter table ai_calls add column cost_status text default 'unknown';",
    "alter table ai_calls add column cache_5m integer default 0;",
    "alter table ai_calls add column cache_1h integer default 0;",
    "alter table ai_calls add column system_chars integer default 0;",
    "alter table ai_calls add column user_chars integer default 0;",
    "alter table ai_calls add column schema_chars integer default 0;",
    "alter table ai_calls add column api_calls integer default 0;",
    "alter table ai_calls add column repair_reason text default '';",
    "alter table ai_steps add column model text default '';",
    "alter table ai_steps add column message_id text default '';",
    "alter table ai_steps add column usage_status text default 'partial';",
    "alter table ai_steps add column cache_5m integer default 0;",
    "alter table ai_steps add column cache_1h integer default 0;",
    "alter table needs add column detail text default '';",  # a card's last steps (JSON), from its send's trace
    "alter table needs add column draft text default '';",  # a question card's suggested answer (never typed in)
    # every count, Board load and audit draw scanned the table (70-170 ms each, many times a minute; 98,000 postings)
    "create index if not exists jobs_status_seen on jobs(status, first_seen);",
    # the lookups of a send scanned all 110,000 postings' JSON (45-100 ms each, several per send, 26 Nov): only the few
    # postings that hold a tab or a send attempt are in these
    "create index if not exists jobs_tab on jobs(json_extract(data, '$.target_id')) where json_extract(data, '$.target_id') is not null;",
    "create index if not exists jobs_attempt on jobs(json_extract(data, '$.direct_attempt.state')) "
    "where json_extract(data, '$.direct_attempt.state') is not null;",
    "create index if not exists jobs_company on jobs(company);",
    "create index if not exists needs_job on needs(job_key, done);",
    "create index if not exists jobs_url on jobs(url);",
]


def folder(name: str) -> Path:
    """Where this system keeps an app's local data (not cloud-synced)."""
    if sys.platform == "win32":
        return Path(os.environ["LOCALAPPDATA"]) / name
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / name
    return Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")) / name.lower()




def home() -> Path:
    """Local app-data folder. JOBGAMBIT_HOME overrides it, e.g. for tests."""
    path = Path(os.environ["JOBGAMBIT_HOME"]) if os.environ.get("JOBGAMBIT_HOME") else folder("JobGambit")
    if not path.exists():
        from jobgambit.core import moved
        moved.run()  # the first start after the rename from CareerPilot takes its folder along
    path.mkdir(parents=True, exist_ok=True)
    return path


def instance() -> str:
    """Short id of a JOBGAMBIT_HOME ("" for the normal install). A test or scratch home gets its own keyring
    service, scheduled task and browser port with it, so it never touches the person's real ones."""
    h = os.environ.get("JOBGAMBIT_HOME")
    return hashlib.sha1(str(Path(h).resolve()).encode()).hexdigest()[:8] if h else ""


def db() -> sqlite3.Connection:
    con = sqlite3.connect(home() / "jobgambit.db", timeout=30)
    con.row_factory = sqlite3.Row
    con.execute("pragma journal_mode=wal")  # the scheduler and the app may write at the same time
    version = con.execute("pragma user_version").fetchone()[0]
    for i, sql in enumerate(MIGRATIONS[version:], start=version + 1):
        with con:
            try:
                con.executescript(sql)
            except sqlite3.OperationalError as e:  # a column added again (a database set back to an older version)
                if "duplicate column" not in str(e):
                    raise
            con.execute(f"pragma user_version={i}")
    return con


@contextlib.contextmanager
def locked(name: str, wait: float = 0, folder: Path | None = None):
    """with locked("mail") as ok: one holder at a time across processes (the app, the daily search, the hourly check).
    ok is False when another holds it for longer than wait seconds. The system frees the lock when its holder ends,
    killed or not, so it can never go stale (a PID file did once Windows reused the PID); the file itself stays."""
    path = (folder or home()) / "locks" / f"{name}.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    f, got, until = open(path, "a+b"), False, time.monotonic() + wait
    try:
        while True:
            try:
                if sys.platform == "win32":
                    import msvcrt
                    f.seek(0)
                    msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                got = True
                break
            except OSError:
                if time.monotonic() >= until:
                    break
                time.sleep(0.2)
        yield got
    finally:
        if got and sys.platform == "win32":
            try:
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
            except OSError:
                pass
        f.close()  # (flock is freed with the file)


def atomic_write(path: Path, content: str | bytes):
    """Replace a complete file, keeping its old contents if writing/replacing fails."""
    path = Path(path)
    fd, name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(content.encode("utf-8") if isinstance(content, str) else content)
            stream.flush()
            os.fsync(stream.fileno())
        for n in range(4):
            try:
                os.replace(name, path)
                break
            except PermissionError:
                if n == 3:
                    raise
                time.sleep((0.05, 0.15, 0.35)[n])
    finally:
        Path(name).unlink(missing_ok=True)
