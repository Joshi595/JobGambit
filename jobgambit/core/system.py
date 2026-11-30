"""Small operating-system helpers: open a folder, open a terminal for a sign-in, back up, update."""
import io
import os
import shlex
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

from jobgambit.core.data import home


def open_path(path: Path):
    if sys.platform == "win32":
        import os
        os.startfile(path)  # noqa: S606 (our own data folder)
    else:
        subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(path)])


def private(path: Path):
    """Only this user (and the system itself) may open the folder: other accounts on the computer can't read or change
    the documents in it. Best effort: a folder that can't be changed stays as it is."""
    try:
        if sys.platform == "win32":
            import os
            me = "\\".join(filter(None, [os.environ.get("USERDOMAIN"), os.environ["USERNAME"]]))
            grant = subprocess.run(["icacls", str(path), "/grant:r", f"{me}:(OI)(CI)F", "*S-1-5-18:(OI)(CI)F"],  # S-1-5-18: SYSTEM
                                   capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
            if grant.returncode == 0:  # inherited access goes only once this user's own is in place
                subprocess.run(["icacls", str(path), "/inheritance:r"], capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
        else:
            path.chmod(0o700)
    except (OSError, KeyError):
        pass


def open_terminal(cmd: list[str], env: dict | None = None):
    """A visible terminal window running cmd, for vendor sign-ins that need the person to type or click. env: its
    environment (a Mac's Terminal keeps its own)."""
    if sys.platform == "win32":
        subprocess.Popen(["cmd", "/k", subprocess.list2cmdline(cmd)], creationflags=subprocess.CREATE_NEW_CONSOLE, env=env)
    elif sys.platform == "darwin":
        line = shlex.join(cmd).replace("\\", "\\\\").replace('"', '\\"')
        subprocess.Popen(["osascript", "-e", f'tell application "Terminal" to do script "{line}"'])
    else:
        term = shutil.which("x-terminal-emulator") or shutil.which("gnome-terminal") or shutil.which("konsole") or "xterm"
        subprocess.Popen([term, "-e", shlex.join(cmd)], env=env)


def backup(destination: Path | None = None, vectors: bool = False) -> bytes:
    """Back up selected data, streaming an uncompressed ZIP when a destination is supplied. The file is written beside
    the destination and takes its name only when complete: a failure never leaves half a backup under it."""
    if destination is not None:
        part = destination.with_name(destination.name + ".part")
        try:
            _backup(part, vectors)
            with zipfile.ZipFile(part) as z:
                if (home() / "jobgambit.db").exists() and "jobgambit.db" not in z.namelist():
                    raise OSError("the backup has no database")
            os.replace(part, destination)
        finally:
            part.unlink(missing_ok=True)
        return b""
    buf = io.BytesIO()
    _backup(buf, vectors)
    return buf.getvalue()


def _backup(buf, vectors: bool):
    root = home()
    compression = zipfile.ZIP_STORED if not isinstance(buf, io.BytesIO) else zipfile.ZIP_DEFLATED
    with zipfile.ZipFile(buf, "w", compression) as z, tempfile.TemporaryDirectory() as tmp:
        if (root / "jobgambit.db").exists():
            snap = Path(tmp) / "jobgambit.db"
            with sqlite3.connect(root / "jobgambit.db", timeout=30) as con:
                con.execute("vacuum into ?", (str(snap),))
            z.write(snap, "jobgambit.db")
        allowed = {"profile", "applications", "jobs", "sites", "designs", "playbooks", "portals", "work", "Current application", "current.json",
                   "notes.txt", "mail_state.json"}  # mail_state: without it a restore reads two weeks of mail and alerts again
        resolved_root = root.resolve()
        for name in sorted(allowed):
            entry = root / name
            if entry.is_symlink() or resolved_root not in entry.resolve().parents:
                continue
            for f in entry.rglob("*") if entry.is_dir() else [entry]:
                if f.is_file() and not f.is_symlink() and resolved_root in f.resolve().parents:
                    z.write(f, f.relative_to(root).as_posix())


def restore(backup_zip: Path) -> str:
    """A backup becomes the data folder again (jobgambit restore <zip>; never automatic). The folder it replaces is kept
    beside it as <name>.before-restore-<time>; what a backup leaves out (browser sign-ins, uploads, run logs) is carried
    over from it. Refused while a search or re-judge runs, and for a backup made by a newer version."""
    from datetime import datetime
    from jobgambit.core import data
    root = home()
    for name in ("search", "rescore", "mail"):
        with data.locked(name) as free:
            if not free:
                raise SystemExit("A search, re-judge or email check is running: wait for it to finish, then restore.")
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    new = root.with_name(f"{root.name}.restoring-{stamp}")
    with zipfile.ZipFile(backup_zip) as z:
        if "jobgambit.db" not in z.namelist():
            raise SystemExit(f"{backup_zip} is not a JobGambit backup (no database in it).")
        z.extractall(new)
    con = sqlite3.connect(new / "jobgambit.db")
    version = con.execute("pragma user_version").fetchone()[0]
    con.close()
    if version > len(data.MIGRATIONS):
        shutil.rmtree(new, ignore_errors=True)
        raise SystemExit("This backup was made by a newer JobGambit: update JobGambit first, then restore.")
    old = root.with_name(f"{root.name}.before-restore-{stamp}")
    try:
        os.replace(root, old)
    except OSError:  # a file in it is open (the app, a scheduled run, an open folder window): nothing changed
        shutil.rmtree(new, ignore_errors=True)
        raise SystemExit(f"{root} is in use: quit JobGambit (and close windows showing that folder), then restore.")
    os.replace(new, root)
    for name in ("browser", "uploads", "logs"):  # not in a backup: the ones of the folder it replaces
        if (old / name).exists() and not (root / name).exists():
            shutil.move(str(old / name), str(root / name))
    return (f"Restored {backup_zip.name}. The folder it replaced is kept as {old}.\nMatch vectors are not in a backup: "
            "they are made again at the next re-judge (hours of graphics-card time, once).")


REPO = "Joshi595/JobGambit"  # ponytail: GitHub release tags; PyPI (jobgambit==<version>) once the repo is public


def latest_tag() -> str:
    """The newest released version's tag (v1.2.3), from the repository's tags. Raises when it can't be read."""
    import re
    from jobgambit.core import net
    tags = [t["name"] for t in net.get_json(f"https://api.github.com/repos/{REPO}/tags?per_page=100")
            if re.fullmatch(r"v\d+(\.\d+)*", t.get("name", ""))]
    if not tags:
        raise RuntimeError("no released version found")
    return max(tags, key=lambda t: tuple(int(x) for x in t[1:].split(".")))


def update() -> str:
    """Install the newest released version: a tag, never whatever is on main (one bad push there would reach everyone
    on their next update). The data folder is separate, so nothing personal is touched. Restart afterwards."""
    from pathlib import Path as P
    uv = shutil.which("uv") or str(P.home() / ".local" / "bin" / ("uv.exe" if sys.platform == "win32" else "uv"))
    if not P(uv).exists():
        return "uv was not found. Run the installer again to update."
    try:
        tag = latest_tag()
    except Exception as e:  # offline, or the repository can't be read
        return f"Couldn't find the newest version ({e}). Nothing was changed."
    source = f"jobgambit @ https://github.com/{REPO}/archive/refs/tags/{tag}.zip"
    try:  # a stalled download never hangs the app's request for good
        r = subprocess.run([uv, "tool", "install", "--force", "--reinstall", source], capture_output=True, text=True, encoding="utf-8",
                           timeout=600)
    except subprocess.TimeoutExpired:
        return "The update took more than 10 minutes and was stopped. Nothing was changed; try again later."
    return ((r.stdout + r.stderr).strip()[-400:] or f"Updated to {tag[1:]}.") + " Close JobGambit and start it again."
