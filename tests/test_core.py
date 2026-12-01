import json
import sys

import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel

from jobgambit.core import ai, data, prompts


class Ping(BaseModel):
    ok: bool


class FakeCLI(ai.Agent):
    """Answers with the queued outputs, one per call: (stdout, stderr, exit code)."""
    name = label = "fake"

    def __init__(self, *outputs):
        self.outputs = list(outputs)

    def path(self):
        return sys.executable

    def command(self, schema, step="", folder=""):
        out, err, code = self.outputs.pop(0)
        return ["-c", f"import sys; sys.stdout.write({out!r}); sys.stderr.write({err!r}); sys.exit({code})"]


def test_answer_valid():
    assert ai.answer("p", Ping, FakeCLI(('{"ok": true}', "", 0))).ok is True


def test_answer_retries_once_then_gives_up():
    assert ai.answer("p", Ping, FakeCLI(('{"ok": "maybe"}', "", 0), ('{"ok": false}', "", 0))).ok is False
    with pytest.raises(ai.AIError):
        ai.answer("p", Ping, FakeCLI(('{}', "", 0), ('{}', "", 0)))


def test_usage_limit_and_errors():
    with pytest.raises(ai.UsageLimit):
        ai.answer("p", Ping, FakeCLI(("", "Claude usage limit reached, resets 5pm", 1)))
    with pytest.raises(ai.UsageLimit):  # Claude Code's wording, 2026-10-31: 25 postings failed instead of waiting
        ai.answer("p", Ping, FakeCLI(("", "You've hit your 5-hour limit · resets 9:40pm (Europe/Berlin)", 1)))
    with pytest.raises(ai.AIError):
        ai.answer("p", Ping, FakeCLI(("not json", "", 0)))


def test_claude_extract():
    out = json.dumps({"is_error": False, "structured_output": {"ok": True}})
    assert ai.Claude().extract(out) == {"ok": True}


def test_claude_lean_call_and_main_model_tokens():
    c = ai.Claude()
    assert "--system-prompt" in c.command({}) and "stream-json" in c.command({}) and "--verbose" in c.command({})
    for step in ("Tailor", "Change", "Revision", "Review"):  # standard: Sonnet writes too (blind test 2026-11-06: 5 ties of 5)
        assert c.command({}, step)[-2:] == ["--model", "sonnet"], step  # the CLI's default never
    c.level = "premium"
    assert c.command({}, "Tailor")[-2:] == ["--model", "opus"]
    c.level = "economy"
    assert c.command({}, "Review")[-2:] == ["--model", "haiku"]
    out = json.dumps({"modelUsage": {"claude-haiku-5-5": {"inputTokens": 900, "costUSD": 0.001},
                                     "claude-opus-5-5": {"inputTokens": 100, "outputTokens": 5, "costUSD": 0.05}}})
    u = c.usage(out)
    assert {k: u[k] for k in ("model", "input", "cached", "output", "cost_usd")} == {
        "model": "claude-opus-5-5", "input": 1000, "cached": 0, "output": 5, "cost_usd": 0.051}


def test_two_calls_at_different_levels_never_share_a_model(monkeypatch):   # 0.28 P1: three writers, forced levels
    monkeypatch.setattr(ai.Claude, "path", lambda self: "x")
    a, b =ai.chosen("claude", "premium"), ai.chosen("claude", "economy")
    assert a is not b and (a.level, b.level) == ("premium", "economy") and ai.AGENTS["claude"].level == "standard"
    assert a.command({}, "Ping")[-2:] == ["--model", "opus"] and b.command({}, "Ping")[-2:] == ["--model", "haiku"]


def stream(cut=False):
    """A stream-json run: two API calls (the first arrives as two lines with one id), a tool result in between."""
    use = lambda i, cw, cr, o, th: {"input_tokens": i, "cache_creation_input_tokens": cw, "cache_read_input_tokens": cr,
                                    "output_tokens": o, "output_tokens_details": {"thinking_tokens": th}}
    first = {"id": "m1", "model": "claude-sonnet-5-5", "usage": use(10, 3000, 0, 50, 20)}
    rows = [{"type": "system", "subtype": "init"},
            {"type": "assistant", "message": {**first, "content": [{"type": "text", "text": "opening"}]}},
            {"type": "assistant", "message": {**first, "content": [{"type": "tool_use", "id": "t1", "name": "mcp__pw__browser_navigate"}]}},
            {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t1", "content": "x" * 1200}]}},
            {"type": "assistant", "message": {"id": "m2", "model": "claude-sonnet-5-5", "usage": use(5, 400, 3000, 30, 10),
                                              "content": [{"type": "text", "text": "done"}]}}]
    if not cut:
        rows.append({"type": "result", "is_error": False, "num_turns": 2, "duration_api_ms": 4200, "structured_output": {"ok": True},
                     "modelUsage": {"claude-sonnet-5-5": {"inputTokens": 15, "cacheCreationInputTokens": 3400,
                                                          "cacheReadInputTokens": 3000, "outputTokens": 80, "costUSD": 0.019},
                                    "claude-haiku-5-5": {"inputTokens": 300, "outputTokens": 10, "costUSD": 0.001}}})
    return "\n".join(json.dumps(r) for r in rows)


def test_stream_answer_extracts_structured_output():
    assert ai.Claude().extract(stream()) == {"ok": True}


def test_steps_dedupe_by_message_id():
    s = ai.Claude().steps(stream())
    assert len(s) == 2 and s[0]["tools"] == ["mcp__pw__browser_navigate"]
    assert (s[0]["result_chars"], s[1]["result_chars"]) == (0, 1200)  # the second call read the tool's 1,200 chars
    assert sum(x["thinking"] for x in s) == 30 and s[1]["cached"] == 3000


def last_call():
    with data.db() as con:
        r = dict(con.execute("select * from ai_calls order by id desc").fetchone())
        return r, [dict(x) for x in con.execute("select * from ai_steps where call_id=? order by n", (r["id"],))]


def test_record_writes_detail_parts_and_log():
    old = data.home() / "logs" / "ai" / "2000-01-01"
    old.mkdir(parents=True)
    prompts.build("rules", facts="abc")
    ai.record("Submit", "k", ai.Claude(), stream(), 3.0, prompt="the prompt", mode="submit")
    r, steps = last_call()
    assert (r["turns"], r["fresh"], r["cache_write"], r["cached"], r["output"], r["thinking"]) == (2, 315, 3400, 3000, 90, 30)
    assert r["input"] == 6715 and r["api_seconds"] == 4.2 and r["prompt_chars"] == 10
    assert json.loads(r["parts"])["facts"] == 3 and "playbook" in json.loads(r["parts"])
    assert (r["mode"], r["outcome"]) == ("submit", "ok") and "claude-haiku-5-5" in json.loads(r["models"])
    assert [s["tools"] for s in steps] == ["mcp__pw__browser_navigate", ""] and steps[1]["result_chars"] == 1200
    log = data.home() / r["log"]
    assert log.read_text(encoding="utf-8") == stream() and (log.parent / f"{r['id']}.prompt.txt").read_text(encoding="utf-8") == "the prompt"
    assert not old.exists()  # run logs are kept 30 days
    ai.record("Review", "k", ai.Claude(), stream(), 1.0)
    assert last_call()[0]["parts"] in (None, "")  # one prompt's parts never stick to the next call


def test_record_without_result_line_keeps_partial_usage():
    ai.record("Submit", "k", ai.Claude(), stream(cut=True), 3.0, error="no answer within 1800 s")
    r, steps = last_call()
    assert r["error"] and (r["output"], r["cached"], r["thinking"], r["turns"]) == (80, 3000, 30, 2) and len(steps) == 2


def test_db_migrates(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBGAMBIT_HOME", str(tmp_path))
    con = data.db()
    assert con.execute("pragma user_version").fetchone()[0] == len(data.MIGRATIONS)
    con.execute("insert into jobs(key, title) values ('a', 'Nurse')")
    assert data.db().execute("select count(*) from jobs").fetchone()[0] == 0  # uncommitted insert not visible


def test_server_needs_token_and_local_host(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBGAMBIT_HOME", str(tmp_path))
    from jobgambit.app import server
    c = TestClient(server.app, base_url="http://127.0.0.1")
    # anyone on this computer can reach 127.0.0.1 (other user accounts too): the page holds the key only with the
    # launch code, which lives in this user's own data folder
    assert server.TOKEN not in c.get("/").text and server.TOKEN not in c.get("/?k=guess").text
    assert server.TOKEN in c.get(f"/?k={server.launch_code()}").text
    assert c.get("/api/health").status_code == 403
    assert c.get("/api/health", headers={"x-token": server.TOKEN}).status_code == 200
    evil = TestClient(server.app, base_url="http://evil.example")
    assert evil.get("/api/health", headers={"x-token": server.TOKEN}).status_code == 400


def test_brand_assets_are_served(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBGAMBIT_HOME", str(tmp_path))
    from jobgambit.app import server
    c = TestClient(server.app, base_url="http://127.0.0.1")
    assert "<svg" in c.get("/static/favicon.svg").text
    for name in ("jobgambit.ico", "favicon-192.png", "favicon-512.png"):
        assert c.get(f"/static/{name}").status_code == 200
    page = c.get(f"/?k={server.launch_code()}").text
    assert 'rel="icon" href="/static/favicon.svg"' in page and page.count("#i-brand") == 3
    assert 'id="i-brand"' in c.get("/static/icons.svg").text


def test_pages_run_only_their_own_scripts(tmp_path, monkeypatch):
    """No inline scripts, no javascript: links, never inside another site's frame; links opened from the app carry no
    address (or ?t= key) with them."""
    monkeypatch.setenv("JOBGAMBIT_HOME", str(tmp_path))
    from jobgambit.app import server
    c = TestClient(server.app, base_url="http://127.0.0.1")
    page = c.get(f"/?k={server.launch_code()}")
    assert "script-src 'self' 'unsafe-eval';" in page.headers["content-security-policy"] and page.headers["x-frame-options"] == "DENY"
    assert "<script>" not in page.text and f'content="{server.TOKEN}"' in page.text
    api = c.get("/api/health", headers={"x-token": server.TOKEN})
    assert api.headers["x-content-type-options"] == "nosniff" and api.headers["referrer-policy"] == "no-referrer"
    assert "content-security-policy" not in api.headers
    assert api.json()["repo"] == "https://github.com/Joshi595/JobGambit"  # Help's feedback and star links


def test_the_page_comes_in_the_app_language(tmp_path, monkeypatch):
    """<html lang> tells app.js which texts to load: the chosen language when there's a file for it, else English."""
    monkeypatch.setenv("JOBGAMBIT_HOME", str(tmp_path))
    from jobgambit.app import server
    from jobgambit.core import profile as pf
    c = TestClient(server.app, base_url="http://127.0.0.1")
    for lang, html in (("de", 'lang="de"'), ("xx", 'lang="en"')):
        pf.write("preferences", {**pf.read("preferences"), "app_language": lang})
        assert html in c.get(f"/?k={server.launch_code()}").text


def test_every_language_has_every_text_with_its_placeholders():
    """A text missing from de.json would show in English; a lost {n} would show without its number."""
    import re
    from jobgambit.app import server
    en = json.loads((server.HERE / "i18n" / "en.json").read_text(encoding="utf-8"))

    def texts(d, p=""):
        if isinstance(d, dict):
            return {k: v for key, sub in d.items() for k, v in texts(sub, f"{p}{key}.").items()}
        if isinstance(d, list):
            return {k: v for i, sub in enumerate(d) for k, v in texts(sub, f"{p}{i}.").items()}
        return {p: sorted(re.findall(r"\{\w+\}", d))}
    for f in (server.HERE / "i18n").glob("*.json"):
        assert texts(json.loads(f.read_text(encoding="utf-8"))) == texts(en), f.name


def test_launch_code_is_kept_and_a_second_start_opens_the_running_app(tmp_path, monkeypatch):
    """The code survives a restart (an open tab reloads fine); the browser opens a file holding it, never a command line
    with it; a second start finds the running app instead of starting another server on the same data."""
    monkeypatch.setenv("JOBGAMBIT_HOME", str(tmp_path))
    from jobgambit.app import server
    code = server.launch_code()
    assert code == server.launch_code() and len(code) >= 24
    page = server.write_opener(8791)
    assert f"http://127.0.0.1:8791/?k={code}" in page.read_text(encoding="utf-8") and page.parent == tmp_path
    monkeypatch.setattr(server, "alive", lambda port: port == 8791)
    assert server.running_port() == 8791
    monkeypatch.setattr(server, "alive", lambda port: False)
    assert server.running_port() is None


def test_another_jobgambit_on_the_old_port_is_not_ours(tmp_path, monkeypatch):
    """The port in instance.json may now belong to another JobGambit (another account, a test home) or a squatter:
    only one that proves it knows this folder's launch code is this one. The code is never sent to the port."""
    import io
    import urllib.parse
    import urllib.request
    monkeypatch.setenv("JOBGAMBIT_HOME", str(tmp_path))
    from jobgambit.app import server
    code, asked = server.launch_code(), []

    class Answer(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def ports(req, timeout=0):
        asked.append(req.full_url + str(req.data))
        nonce = urllib.parse.parse_qs(urllib.parse.urlparse(req.full_url).query)["n"][0]
        ours = ":8791/" in req.full_url
        return Answer(json.dumps({"ok": True, **({"proof": server.proof(nonce)} if ours else {"proof": "guess"})}).encode())
    monkeypatch.setattr(urllib.request, "urlopen", ports)
    assert server.alive(8791) and not server.alive(8792)
    assert not any(code in a for a in asked)


def test_linux_browsers_get_the_address_not_a_hidden_file(tmp_path, monkeypatch):
    """Snap browsers (Ubuntu's Firefox) can't open files in hidden folders like ~/.local/share."""
    monkeypatch.setenv("JOBGAMBIT_HOME", str(tmp_path))
    from jobgambit.app import server
    monkeypatch.setattr(server.sys, "platform", "linux")
    assert server.opener(8791).startswith("http://127.0.0.1:8791/?k=")
    monkeypatch.setattr(server.sys, "platform", "win32")
    assert server.opener(8791).startswith("file:")


def _old_install(tmp_path, monkeypatch, store=None):
    """A computer whose app-data, Documents and password store live under tmp_path; no real tasks are touched."""
    import keyring
    from jobgambit.core import moved
    monkeypatch.delenv("JOBGAMBIT_HOME")
    monkeypatch.setattr(data, "folder", lambda name: tmp_path / "appdata" / name)
    monkeypatch.setattr(moved.Path, "home", lambda: tmp_path)
    monkeypatch.setattr(moved, "_tasks", lambda old: None)
    store = {} if store is None else store
    monkeypatch.setattr(keyring, "get_password", lambda s, n: store.get((s, n)))
    monkeypatch.setattr(keyring, "set_password", lambda s, n, v: store.__setitem__((s, n), v))
    def delete(s, n):  # like the real store: deleting what isn't there raises
        if store.pop((s, n), None) is None:
            raise keyring.errors.PasswordDeleteError(n)
    monkeypatch.setattr(keyring, "delete_password", delete)
    return moved, store


@pytest.mark.parametrize("old, db", [("CareerPilot", "careerpilot.db"), ("JobQuill", "jobquill.db")])
def test_moved_from_old_name(tmp_path, monkeypatch, old, db):
    """The first start after a rename takes the old install's data, documents and passwords along, once."""
    moved, store = _old_install(tmp_path, monkeypatch, {(old, "__index__"): '["email_password"]', (old, "email_password"): "pw-12345"})
    (tmp_path / "appdata" / old).mkdir(parents=True)
    (tmp_path / "appdata" / old / db).write_text("db")
    (tmp_path / "Documents" / old).mkdir(parents=True)
    assert data.home() == tmp_path / "appdata" / "JobGambit"  # whatever asks for the folder first
    assert (tmp_path / "appdata" / "JobGambit" / "jobgambit.db").read_text() == "db"
    assert not (tmp_path / "appdata" / old).exists() and (tmp_path / "Documents" / "JobGambit").is_dir()
    assert store == {("JobGambit", "__index__"): '["email_password"]', ("JobGambit", "email_password"): "pw-12345"}
    (tmp_path / "appdata" / old).mkdir()  # a later old folder is left alone
    moved.run()
    assert (tmp_path / "appdata" / old).is_dir()


def test_moved_prefers_newest_old_name(tmp_path, monkeypatch):
    """A computer that still has a CareerPilot folder next to its JobQuill one: the JobQuill data is the current one."""
    _old_install(tmp_path, monkeypatch)
    for old, value in (("JobQuill", "new"), ("CareerPilot", "old")):
        (tmp_path / "appdata" / old).mkdir(parents=True)
        (tmp_path / "appdata" / old / f"{old.lower()}.db").write_text(value)
    assert data.home() == tmp_path / "appdata" / "JobGambit"
    assert (tmp_path / "appdata" / "JobGambit" / "jobgambit.db").read_text() == "new"
    assert (tmp_path / "appdata" / "CareerPilot" / "careerpilot.db").read_text() == "old"


def test_moved_skips_instance_home(tmp_path, monkeypatch):
    """A test or scratch home (JOBGAMBIT_HOME) never moves the computer's real install."""
    moved, _ = _old_install(tmp_path, monkeypatch)
    monkeypatch.setenv("JOBGAMBIT_HOME", str(tmp_path / "scratch"))
    (tmp_path / "appdata" / "JobQuill").mkdir(parents=True)
    moved.run()
    assert (tmp_path / "appdata" / "JobQuill").is_dir() and not (tmp_path / "appdata" / "JobGambit").exists()




def test_tmp_home_isolated(tmp_path, monkeypatch):
    """A test or scratch home never reads or writes the real keyring service, task or browser port."""
    monkeypatch.setenv("JOBGAMBIT_HOME", str(tmp_path))
    import keyring
    from jobgambit.core import scheduler, secrets
    store, used = {}, set()
    monkeypatch.setattr(keyring, "get_password", lambda s, n: used.add(s) or store.get((s, n)))
    monkeypatch.setattr(keyring, "set_password", lambda s, n, v: used.add(s) or store.__setitem__((s, n), v))
    monkeypatch.setattr(keyring, "delete_password", lambda s, n: used.add(s) or store.pop((s, n), None))
    secrets.put("email_password", "pw-12345")
    secrets.get("email_password"), secrets.names(), secrets.redact("x"), secrets.delete("email_password"), secrets.delete_all()
    assert used == {f"JobGambit-{data.instance()}"} and len(data.instance()) == 8
    assert scheduler.name().endswith(data.instance()) and str(tmp_path.resolve()) in scheduler.command()
    assert scheduler.name("mail").startswith("JobGambit email check") and "mail" in scheduler.command("mail")


def test_counts(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBGAMBIT_HOME", str(tmp_path))
    from jobgambit.app import server
    c = TestClient(server.app, base_url="http://127.0.0.1", headers={"x-token": server.TOKEN})
    want = {"board": 0, "less": 0, "applications": 0, "needs": 0}
    assert c.get("/api/counts").json() == want
    with data.db() as con:  # an open mail counts; a filed one doesn't
        con.execute("insert into mail_items(msg_id, subject, signal, done) values ('<a>', 'Interview', 'interview', 0)")
        con.execute("insert into mail_items(msg_id, subject, signal, done, auto) values ('<b>', 'Receipt', 'acknowledgement', 1, 1)")
    assert c.get("/api/counts").json()["needs"] == 1


def _strict_ok(s, path="$"):
    """OpenAI strict mode's rules: closed objects, every property required, no free-form dicts, no defaults."""
    if isinstance(s, dict):
        assert "default" not in s, path
        if "$ref" in s:
            assert list(s) == ["$ref"], path
        if s.get("type") == "object":
            assert "properties" in s and s.get("additionalProperties") is False, path
            assert s["required"] == list(s["properties"]), path
        for k, v in s.items():
            _strict_ok(v, f"{path}.{k}")
    elif isinstance(s, list):
        for i, v in enumerate(s):
            _strict_ok(v, f"{path}[{i}]")


def app_models() -> set:
    """Every pydantic model in the app, each module imported first (app/ and core/ have no __init__.py, so
    pkgutil.walk_packages never went into them: only models other tests had imported were checked)."""
    import importlib
    from pathlib import Path
    import jobgambit
    root = Path(jobgambit.__file__).parent
    for f in root.rglob("*.py"):
        name = ".".join(f.relative_to(root.parent).with_suffix("").parts)
        if ".countries." not in name and not name.endswith("__init__"):
            importlib.import_module(name)

    def models(cls):
        for sub in cls.__subclasses__():
            yield sub
            yield from models(sub)
    return {m for m in models(BaseModel) if m.__module__.startswith("jobgambit")}


def test_codex_schemas_are_strict_and_answers_come_back():
    found = app_models()
    assert len(found) > 40
    for m in found:
        _strict_ok(ai.strict(m.model_json_schema()), m.__name__)

    from jobgambit.core.profile import Profile
    schema = Profile.model_json_schema()
    defs = ai.strict(schema)["$defs"]  # a field named "title" is not the schema's title annotation: it stays
    assert "title" in defs["Section"]["required"] and "title" in defs["Entry"]["properties"]
    answer = {"basics": {"name": "Ana", "headline": None, "email": None, "phone": None, "location": None, "address": None, "dob": None,
                         "nationality": None, "links": [{"key": "github", "value": "gh/ana"}], "photo": None},
              "summaries": [{"key": "ml", "value": "ML engineer"}], "skills": [{"key": "Languages", "value": ["Python"]}],
              "experience": [{"id": "e1", "title": "Dev", "org": None, "unit": None, "location": None, "start": None, "end": None,
                              "link": None, "bullets": [{"id": "b1", "text": "Built X", "tags": None}]}],
              **{k: None for k in ("projects", "education", "languages", "certifications", "awards", "publications",
                                   "volunteering", "courses", "interests", "custom")}}
    p = Profile.model_validate(ai.loosen(answer, schema))
    assert p.basics.links == {"github": "gh/ana"} and p.skills == {"Languages": ["Python"]} and p.summaries == {"ml": "ML engineer"}
    assert p.experience[0].org == "" and p.experience[0].bullets[0].tags == [] and p.projects == []


def test_backup_leaves_out_the_run_logs():
    import io
    import zipfile
    from jobgambit.core import system
    (data.home() / "logs" / "ai" / "2026-10-26").mkdir(parents=True)
    (data.home() / "logs" / "ai" / "2026-10-26" / "1.jsonl").write_text("{}", encoding="utf-8")
    (data.home() / "notes.txt").write_text("kept", encoding="utf-8")
    names = zipfile.ZipFile(io.BytesIO(system.backup())).namelist()
    assert "notes.txt" in names and not any(n.startswith("logs/") for n in names)


def test_no_ai_schema_has_characters_cmd_acts_on():
    """Claude and Antigravity get the schema on their command line. Started through npm's claude.cmd on Windows, cmd.exe
    reads that line again: a > | & ^ % outside its quotes ("Category -> skills") broke every CV import, while Help's
    Test (a tiny schema) passed."""
    import re
    for m in app_models():
        text = json.dumps(m.model_json_schema())
        assert not re.search(r"[<>|&^%]", text), (m.__name__, re.findall(r'"[^"]*[<>|&^%][^"]*"', text))


class Says(FakeCLI):
    """Runs the given Python code as the AI app."""

    def __init__(self, code):
        self.code = code

    def command(self, schema, step="", folder=""):
        return ["-c", self.code]


def test_ai_app_trouble_becomes_a_message(tmp_path):
    """Output that isn't valid UTF-8 is read anyway; a program that can't start, an answer of another kind: an AIError
    the page shows, never an error page."""
    raw = Says("import sys; sys.stdout.buffer.write(b'{\"ok\": true, \"note\": \"\\xff\"}')")
    assert ai.answer("p", Ping, raw).ok is True
    (tmp_path / "notes.txt").write_text("not a program", encoding="utf-8")
    gone = Says("")
    gone.path = lambda: str(tmp_path / "notes.txt")
    with pytest.raises(ai.AIError, match="couldn't be started"):
        ai.answer("p", Ping, gone)

    class Listy(ai.Antigravity):
        def path(self):
            return sys.executable

        def command(self, schema, step="", folder=""):
            return ["-c", "print('[1, 2]')"]
    with pytest.raises(ai.AIError, match="isn't the JSON asked for"):
        Listy().run("p", {})


def test_claude_reads_only_a_file_it_was_given(tmp_path):
    c = ai.Claude()
    assert c.command({}, "Profile", str(tmp_path))[c.command({}).index("--tools") + 1] == ""
    (tmp_path / "cv.png").write_bytes(b"\x89PNG")
    assert c.command({}, "Profile", str(tmp_path))[c.command({}).index("--tools") + 1] == "Read"


FAKE_CODEX = """import sys
args = sys.argv[1:]
print("codex 0.99 - reading the prompt from stdin; tokens used: 42")  # what Codex prints besides its answer
open(args[args.index("--output-last-message") + 1], "w").write(sys.stdin.read().split("ANSWER:")[1])
"""


def test_codex_answers_from_its_answer_file(tmp_path):
    """Codex's final message comes from --output-last-message, whatever else it prints; an answer that fits neither
    schema is an AIError. A photo goes in with -i, ahead of the prompt's "-" (which -i would take for a file)."""
    from jobgambit.core.profile import Profile
    (tmp_path / "codex.py").write_text(FAKE_CODEX, encoding="utf-8")

    class Fake(ai.Codex):
        def path(self):
            return sys.executable

        def command(self, schema, step="", folder=""):
            return [str(tmp_path / "codex.py"), *super().command(schema, step, folder)]
    assert ai.answer('ANSWER:{"ok": true}', Ping, Fake()).ok is True
    with pytest.raises(ai.AIError, match="can't read"):
        Fake().run('ANSWER:{"skills": [1]}', Profile.model_json_schema())
    run = tmp_path / "run"
    run.mkdir()
    (run / "cv.png").write_bytes(b"\x89PNG")
    args = ai.Codex().command({}, "Profile", str(run))
    assert args[1:3] == ["-i", str(run / "cv.png")] and args[-1] == "-" and str(run / "answer.json") in args


def test_chatgpt_is_found_where_its_vs_code_extension_keeps_it(tmp_path, monkeypatch):
    monkeypatch.setattr(ai, "find", lambda exe: None)
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(tmp_path))
    exe = "codex.exe" if sys.platform == "win32" else "codex"
    for version in ("26.1021.22027-win32-x64", "26.1106.51428-win32-x64"):
        folder = tmp_path / ".vscode" / "extensions" / f"openai.chatgpt-{version}" / "bin" / "windows-x86_64"
        folder.mkdir(parents=True)
        (folder / exe).write_bytes(b"")
    assert "26.1106" in ai.Codex().path()
    monkeypatch.setattr(ai, "find", lambda exe: "/usr/local/bin/codex")
    assert ai.Codex().path() == "/usr/local/bin/codex"   # an installed one comes first


def test_chatgpt_runs_lean_and_locked_down(tmp_path):
    from pathlib import Path
    a = ai.Codex()
    a.level = "economy"
    args = a.command({"type": "object"}, "Triage", str(tmp_path))
    assert args[0] == "exec" and args[-1] == "-"
    assert {"--json", "--ephemeral", "--ignore-user-config", "--ignore-rules", "--skip-git-repo-check"} <= set(args)
    assert args[args.index("--sandbox") + 1] == "read-only" and args[args.index("-m") + 1] == "gpt-6-luna"
    assert {"shell_tool", "unified_exec", "apps", "plugins", "multi_agent"} <= {args[i + 1] for i, x in enumerate(args) if x == "--disable"}
    assert {'model_reasoning_effort="low"', 'web_search="disabled"', "project_doc_max_bytes=0"} <= set(args)
    assert not any("dangerously" in x or "full-access" in x or "workspace-write" in x for x in args)
    line = next(x for x in args if x.startswith("model_instructions_file=")).split("=", 1)[1]
    assert Path(json.loads(line)).read_text(encoding="utf-8") == ai.Codex.LINE
    a.level = "standard"
    fill = a.command({}, "Fill", str(tmp_path))
    assert 'model_reasoning_effort="medium"' in fill and fill[fill.index("-m") + 1] == "gpt-6.1-terra"


CODEX_RUN = "\n".join(json.dumps(x) for x in (
    {"type": "thread.started", "thread_id": "t"}, {"type": "turn.started"},
    {"type": "item.completed", "item": {"id": "item_0", "type": "agent_message", "text": "{\"ok\":true}"}},
    {"type": "turn.completed", "usage": {"input_tokens": 31949, "cached_input_tokens": 24576, "cache_write_input_tokens": 0,
                                         "output_tokens": 141, "reasoning_output_tokens": 20}}))
LIMIT = "You’ve hit your usage limit. Upgrade to Pro (https://chatgpt.com/explore/pro) or try again at 3:42 PM."


def test_chatgpt_usage_reaches_the_ledger():
    u = ai.Codex().usage(CODEX_RUN)
    assert (u["input"], u["cached"], u["fresh"], u["output"], u["thinking"]) == (31949, 24576, 7373, 141, 20)
    assert u["cost_usd"] is None and u["cost_status"] == "unknown" and u["usage_status"] == "complete" and u["model"] == "gpt-6.1-terra"
    assert ai.Codex().usage("codex said something else") == {}


def test_a_chatgpt_runs_result_reaches_the_ledger():   # 13 Nov: eight runs, all recorded "ok"
    out = CODEX_RUN.replace('{\\"ok\\":true}', '{\\"status\\":\\"found\\"}')
    assert ai.Codex().status(out) == "found" and ai.Codex().status(CODEX_RUN) == ""
    ai.record("Change", "k1", ai.Codex(), out, 1.0)
    with data.db() as con:
        assert con.execute("select outcome from ai_calls where job_key='k1'").fetchone()[0] == "found"


def test_a_chatgpt_run_that_failed_says_why(tmp_path):   # Review focus 4
    failed = json.dumps({"type": "turn.failed", "error": {"message": LIMIT}})
    assert "usage limit" in ai.Codex().failed(failed)
    with pytest.raises(ai.UsageLimit):
        ai.Codex().reply(failed, str(tmp_path))
    assert ai.Codex().failed(json.dumps({"type": "error", "message": "Reconnecting... 1/5"}) + "\n" + CODEX_RUN) == ""


def test_a_chatgpt_run_reaches_the_ledger_and_its_limit_stops_the_queue(tmp_path):
    def fake(script):
        (tmp_path / "codex.py").write_text(script, encoding="utf-8")

        class Fake(ai.Codex):
            def path(self):
                return sys.executable

            def command(self, schema, step="", folder=""):
                return [str(tmp_path / "codex.py"), *super().command(schema, step, folder)]
        return Fake()
    with pytest.raises(ai.UsageLimit):
        ai.answer("p", Ping, fake(f"import sys; print({json.dumps({'type': 'turn.failed', 'error': {'message': LIMIT}})!r}); sys.exit(1)"))
    ok = fake("import sys\nargs = sys.argv[1:]\nopen(args[args.index('--output-last-message') + 1], 'w').write('{\"ok\": true}')\n"
              f"print({CODEX_RUN!r})")
    assert ai.answer("p", Ping, ok).ok is True
    with data.db() as con:
        row = con.execute("select agent, input, cost_usd, error from ai_calls order by id desc limit 1").fetchone()
    assert tuple(row) == ("codex", 31949, None, "")


@pytest.mark.parametrize("code, out, err, want", [(0, "", "Logged in using ChatGPT", True), (1, "", "Not logged in", False), (0, "", "", None)])
def test_chatgpt_says_whether_it_is_signed_in(monkeypatch, code, out, err, want):
    from types import SimpleNamespace
    monkeypatch.setattr(ai.Codex, "path", lambda self: "codex")
    monkeypatch.setattr(ai.subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=code, stdout=out, stderr=err))
    assert ai.Codex().signed_in() is want


def test_claude_says_whether_it_is_signed_in(monkeypatch):
    from types import SimpleNamespace
    monkeypatch.setattr(ai.Claude, "path", lambda self: "claude")
    monkeypatch.setattr(ai.subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=0, stdout='{"loggedIn": false}', stderr=""))
    assert ai.Claude().signed_in() is False
    monkeypatch.setattr(ai.subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=1, stdout="Unknown command auth", stderr=""))
    assert ai.Claude().signed_in() is None


def test_a_run_that_hangs_ends_on_time_with_all_it_started():
    """npm's claude.cmd starts node.exe, which keeps the pipes open after the launcher is killed: a timeout once left
    the request waiting forever. The whole tree goes."""
    import time
    hangs = Says("import subprocess, sys, time; subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)']); time.sleep(30)")
    start = time.time()
    with pytest.raises(ai.AIError, match="didn't answer within 1 seconds"):
        hangs.run("p", {}, timeout=1)
    assert time.time() - start < 15


def test_an_ai_app_installed_after_jobgambit_started_is_found(tmp_path, monkeypatch):
    """The installers start JobGambit with the PATH from before the AI app was installed: its usual folders count too."""
    from pathlib import Path
    bin_dir = tmp_path / ".local" / "bin"
    bin_dir.mkdir(parents=True)
    for name in ("agy", "agy.exe"):
        (bin_dir / name).write_text("")
        (bin_dir / name).chmod(0o755)
    monkeypatch.setenv("PATH", "")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    assert Path(ai.Antigravity().path()).parent == bin_dir


def test_chatgpts_schema_size_is_counted(tmp_path):   # 0.28 P3: Codex reads its schema from a file
    import sys
    schema = tmp_path / "schema.json"
    schema.write_text("x" * 120, encoding="utf-8")
    ai.Codex().call([sys.executable, "-c", "print('ok')", "--output-schema", str(schema)], "", 20, "Fill", "sc")
    with data.db() as con:
        assert con.execute("select schema_chars from ai_calls where job_key='sc'").fetchone()[0] == 120


# ---------------------------------------------------------------- 0.28 P4: one contract that Claude and ChatGPT both pass
def _lines(*rows):
    return "\n".join(json.dumps(r) for r in rows)


AGENT_RUNS = {
    "claude": {
        "done": _lines({"type": "assistant", "message": {"id": "m1", "model": "claude-sonnet-5-5", "content": [{"type": "tool_use", "name": "StructuredOutput"}],
                                                         "usage": {"input_tokens": 90, "output_tokens": 5}}},
                       {"type": "result", "is_error": False, "structured_output": {"status": "sent"}, "num_turns": 1, "total_cost_usd": 0.01,
                        "modelUsage": {"claude-sonnet-5-5": {"inputTokens": 90, "cacheReadInputTokens": 50, "cacheCreationInputTokens": 10,
                                                             "outputTokens": 5, "thinkingTokens": 1, "costUSD": 0.01}}}),
        "limit": _lines({"type": "result", "is_error": True, "result": "You've hit your 5-hour limit · resets 7pm (Europe/Berlin)"}),
        "signed_out": _lines({"type": "result", "is_error": True, "result": "Not logged in · Please run /login"})},
    "codex": {
        "done": CODEX_RUN.replace('{\\"ok\\":true}', '{\\"status\\":\\"sent\\"}'),
        "limit": _lines({"type": "turn.started"}, {"type": "turn.failed", "error": {"message": LIMIT}}),
        "signed_out": _lines({"type": "error", "message": "unexpected status 401 Unauthorized: token expired"})}}
STEP_KEYS = {"n", "tools", "result_chars", "fresh", "cache_write", "cached", "output", "thinking", "model", "message_id", "usage_status",
             "cache_5m", "cache_1h"}


@pytest.mark.parametrize("name", ["claude", "codex"])
def test_both_ais_report_usage_alike(name):
    u = ai.AGENTS[name].usage(AGENT_RUNS[name]["done"])
    assert {"model", "input", "fresh", "cached", "cache_write", "output", "thinking", "turns", "cost_status", "usage_status"} <= set(u)
    assert u["input"] == u["fresh"] + u["cached"] + u["cache_write"] and u["model"]


@pytest.mark.parametrize("name", ["claude", "codex"])
def test_both_ais_say_why_a_run_failed(name):
    a, runs = ai.AGENTS[name], AGENT_RUNS[name]
    assert isinstance(ai.problem(a, a.failed(runs["limit"])), ai.UsageLimit)
    out = ai.problem(a, a.failed(runs["signed_out"]))
    assert type(out) is ai.AIError and "isn't signed in" in str(out)
    assert a.failed(runs["done"]) == ""


@pytest.mark.parametrize("name", ["claude", "codex"])
def test_both_ais_report_the_runs_status(name):
    assert ai.AGENTS[name].status(AGENT_RUNS[name]["done"]) == "sent"


@pytest.mark.parametrize("name", ["claude", "codex"])
def test_both_ais_steps_fit_the_ledger(name):
    for s in ai.AGENTS[name].steps(AGENT_RUNS[name]["done"]):
        assert STEP_KEYS <= set(s), STEP_KEYS - set(s)


# ---------------------------------------------------------------- 0.30 O1: one log, secrets blanked
def test_the_log_never_holds_a_secret():   # Review focus 5
    import logging
    from jobgambit.app import server  # noqa: F401 (installs the log)
    from jobgambit.core import secrets
    secrets.put("email_password", "hunter2!X")
    log = logging.getLogger("jobgambit.test")
    log.warning("typed %s", "hunter2!X")
    try:
        raise ValueError("sign-in with hunter2!X failed")
    except ValueError:
        log.exception("a step failed")
    text = (data.home() / "app.log").read_text(encoding="utf-8")
    assert "hunter2!X" not in text and text.count("•••") >= 2 and "Traceback" in text


def test_a_failed_upkeep_step_is_in_the_log(monkeypatch):
    from jobgambit.app import server
    from jobgambit.core import alerts, mail, rescore, scheduler
    monkeypatch.setattr(alerts, "flush", lambda: (_ for _ in ()).throw(RuntimeError("the alert outbox is locked")))
    for m, name in ((scheduler, "ensure"), (mail, "watchdog"), (rescore, "migrate")):
        monkeypatch.setattr(m, name, lambda *a, **k: None)
    server.upkeep()
    text = (data.home() / "app.log").read_text(encoding="utf-8")
    assert "upkeep" in text and "the alert outbox is locked" in text


def test_a_scheduled_run_that_fails_leaves_its_traceback(monkeypatch):
    import sys
    from jobgambit.app import server
    from jobgambit.core import search
    monkeypatch.setattr(sys, "argv", ["jobgambit", "search"])
    monkeypatch.setattr(search, "run", lambda: (_ for _ in ()).throw(RuntimeError("the job board answered 500")))
    with pytest.raises(RuntimeError):
        server.main()
    text = (data.home() / "app.log").read_text(encoding="utf-8")
    assert "search run failed" in text and "the job board answered 500" in text and "Traceback" in text


def test_the_log_starts_over_past_one_megabyte():
    import logging
    from jobgambit.app import server  # noqa: F401
    (data.home() / "app.log").write_text("x" * 1_100_000, encoding="utf-8")
    logging.getLogger("jobgambit.test").warning("after the limit")
    text = (data.home() / "app.log").read_text(encoding="utf-8")
    assert len(text) < 10_000 and "after the limit" in text


def test_state_writers_go_through_atomic_write(monkeypatch):   # 0.30 O4: a crash never leaves half a file
    from jobgambit.core import search
    written = []
    real = data.atomic_write
    monkeypatch.setattr(data, "atomic_write", lambda path, content: written.append(path.name) or real(path, content))
    for module in (search, ai):
        if hasattr(module, "atomic_write"):
            monkeypatch.setattr(module, "atomic_write", data.atomic_write)
    search.save_state({"last_q": {}, "health": {}})
    ai.remember_test("claude", True)
    assert {"search_state.json", ai.TESTED} <= set(written)


def test_a_lock_is_held_once_and_freed_when_its_holder_ends(tmp_path):
    """One lock for every process (search, mail check, re-judge, alerts): held by one at a time, and freed by the
    system when its holder ends, killed or not (a PID file blocked every search once Windows reused the PID)."""
    import subprocess
    import time
    holder = subprocess.Popen([sys.executable, "-c", "import os, sys, time\nos.environ['JOBGAMBIT_HOME'] = sys.argv[1]\n"
                               "from jobgambit.core import data\nwith data.locked('job') as ok:\n    print(ok, flush=True)\n"
                               "    time.sleep(60)", str(tmp_path)], stdout=subprocess.PIPE, text=True)
    assert holder.stdout.readline().strip() == "True"
    with data.locked("job") as ok:
        assert ok is False  # held by the other process
    with data.locked("other") as ok:
        assert ok is True  # another name: its own lock
    holder.kill()
    holder.wait()
    start = time.monotonic()
    with data.locked("job", wait=5) as ok:
        assert ok is True and time.monotonic() - start < 5
        with data.locked("job") as again:
            assert again is False  # not twice, even in one process


def test_source_test_runs_the_feeds_only_some_job_types_use(monkeypatch):
    """The canary ran the PhD-only feed with no job types, so it found nothing and went red (30 Nov)."""
    from jobgambit.app import server
    seen = {}

    def phd_feed(query, ctx):
        seen.update(ctx)
        return [{"title": "Doktorand"}] if "phd" in ctx.get("job_types", []) else []
    monkeypatch.setattr(server.boards, "global_boards", lambda cc: {})
    monkeypatch.setattr(server.queries, "pack_sources", lambda cc: ({"phd feed": phd_feed}, None, None))
    server.source_test("DE", "x")  # raises SystemExit when a source found nothing
    assert "phd" in seen["job_types"]
