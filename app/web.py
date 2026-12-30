#!/usr/bin/env python3
"""Cowriter Desk web app. Listens on this computer only; Tailscale Serve publishes it.

It never writes to novels/ or review/. The author always comes from the login."""
import datetime as dt
import contextlib, difflib, hashlib, io, json, os, re, secrets, shutil, socket, sqlite3, subprocess, threading, time
from pathlib import Path
from flask import Flask, g, jsonify, request, send_file, send_from_directory
import common as c

STATE = Path(os.environ.get("STATE_DIRECTORY", "/var/lib/rewind-web")); USERS = Path(os.environ.get("REWIND_USERS", "/etc/rewind/web-users.json"))
HOST = os.environ.get("REWIND_HOST", "rewind.example.ts.net"); ORIGIN = os.environ.get("REWIND_ORIGIN", f"https://{HOST}"); EDITOR = os.environ.get("REWIND_SOCKET", "/run/rewind-editor/socket")
VOICE = os.environ.get("REWIND_VOICE_STATE", "/var/lib/rewind-voice-")
LIFE, IDLE, QUOTA, SPARE = 30 * 86400, 14 * 86400, 20 << 30, 10 << 30
app = Flask(__name__, static_folder=None); app.config["MAX_CONTENT_LENGTH"] = c.MAX_AUDIO + 1024
POLICY = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; connect-src 'self'; media-src 'self' blob:; "
          "manifest-src 'self'; worker-src 'self'; form-action 'none'; frame-ancestors 'none'; base-uri 'none'")
TRIES = {}


class Stop(Exception):
    def __init__(self, code, text): self.code, self.text = code, text


def db():
    if "db" not in g:
        g.db = sqlite3.connect(STATE / "app.db", timeout=10); g.db.row_factory = sqlite3.Row
        g.db.execute("CREATE TABLE IF NOT EXISTS session(id TEXT PRIMARY KEY, key TEXT UNIQUE, user TEXT, device TEXT, made REAL, seen REAL, stamp TEXT)")
    return g.db


@app.teardown_appcontext
def shut(_):
    if "db" in g: g.db.commit(); g.db.close()


@app.errorhandler(Exception)
def failed(e):
    if isinstance(e, Stop): return jsonify(error=e.text), e.code
    code = getattr(e, "code", 500)
    if isinstance(e, (PermissionError, FileNotFoundError, NotADirectoryError, IsADirectoryError)): code = 404
    if code == 500: print(f"problem: {type(e).__name__} at {request.path[:60]!r}", flush=True)
    return jsonify(error={404: "Not found", 413: "That file is too large"}.get(code, "Something went wrong")), code


@app.after_request
def headers(r):
    r.headers.update({"Content-Security-Policy": POLICY, "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer", "Cross-Origin-Opener-Policy": "same-origin",
                      "Cross-Origin-Resource-Policy": "same-origin", "Permissions-Policy": "microphone=(self), camera=(), geolocation=()", "Strict-Transport-Security": "max-age=31536000"})
    r.headers["Cache-Control"] = "no-store" if request.path.startswith("/api/") else "no-cache"
    return r


def own():
    try: return json.loads((STATE / "own-passwords.json").read_text())
    except FileNotFoundError: return {}


def users():
    """Who may sign in. /etc/rewind decides that; a password someone chose in the app counts only for the exact record it replaced,
    so a new password or a cut-off set by the owner always wins. A starter password is a record with an end time."""
    try: known = json.loads(USERS.read_text())
    except FileNotFoundError: known = {}
    mine = own(); out = {}; g.starter = {}
    for name, record in known.items():
        if name not in c.P.active: continue
        base = record["hash"] if isinstance(record, dict) else record
        if mine.get(name, {}).get("for") == stamp(base): out[name] = mine[name]["hash"]
        else:
            out[name] = base
            if isinstance(record, dict): g.starter[name] = record["expires"]
    return out


def stamp(record): return hashlib.sha256(record.encode()).hexdigest()[:16]     # a new password signs every device out


@app.before_request
def gate():
    if request.host.split(":")[0] != HOST: raise Stop(421, "Wrong address")
    if request.method not in ("GET", "HEAD") and request.headers.get("Origin") != ORIGIN: raise Stop(403, "Refused")
    g.user = None; c.refresh()
    token = request.cookies.get("__Host-rewind")
    if token:
        row = db().execute("SELECT * FROM session WHERE key=?", (hashlib.sha256(token.encode()).hexdigest(),)).fetchone(); now = time.time(); known = users()
        if row and row["user"] in known and row["stamp"] == stamp(known[row["user"]]) and now - row["made"] < LIFE and now - row["seen"] < IDLE and now < g.starter.get(row["user"], now + 1):
            g.user, g.session = row["user"], row["id"]
            if now - row["seen"] > 300: db().execute("UPDATE session SET seen=? WHERE id=?", (now, row["id"]))
    if request.path.startswith("/api/") and request.path != "/api/login" and not g.user: raise Stop(401, "Please sign in")
    if g.user and g.user in g.starter and request.path.startswith("/api/") and request.path not in ("/api/login", "/api/logout", "/api/me", "/api/password"): raise Stop(403, "Please choose your own password first")
    if g.user and g.user not in c.P.writing and request.method == "POST" and request.path.startswith(("/api/upload", "/api/submit-text", "/api/decide", "/api/desk")): raise Stop(403, "You can read this project, but not change it")


@app.post("/api/login")
def login():
    from argon2 import PasswordHasher
    from argon2.exceptions import Argon2Error, InvalidHashError
    data = request.get_json(); user, password = str(data.get("user", ""))[:40].lower(), str(data.get("password", ""))[:1000]
    # Counted per person and per device address, so nobody can lock the other person out.
    key = (user if user in c.WRITERS else "?", (request.remote_addr or "local")[:60]); now = time.time()
    for old in [k for k, v in TRIES.items() if v[1] < now - 3600]: TRIES.pop(old)
    count, until = TRIES.get(key, (0, 0))
    if count >= 5 and now < until: raise Stop(429, "Too many tries. Please wait a few minutes.")
    record = users().get(user)
    try: PasswordHasher().verify(record or DUMMY, password); good = record is not None
    except (Argon2Error, InvalidHashError): good = False
    if not good:
        TRIES[key] = (count + 1, now + min(900, 30 * 2 ** max(0, count - 4))); print(f"failed login for {key[0]}", flush=True)
        raise Stop(403, "That name or password is not right")
    if now >= g.starter.get(user, now + 1): raise Stop(403, f"This starter password has run out. Please ask {c.P.short[c.OWNER]} for a new one.")
    TRIES.pop(key, None); return begin(user, record)


def begin(user, record):
    now = time.time(); token = secrets.token_urlsafe(32)
    device = re.sub(r"[^\w .;()/-]", "", request.headers.get("User-Agent", ""))[:120]
    fresh = not db().execute("SELECT 1 FROM session WHERE user=? AND device=?", (user, device)).fetchone()
    db().execute("DELETE FROM session WHERE made<? OR seen<?", (now - LIFE, now - IDLE))
    db().execute("INSERT INTO session VALUES(?,?,?,?,?,?,?)", (secrets.token_hex(8), hashlib.sha256(token.encode()).hexdigest(), user, device, now, now, stamp(record)))
    if fresh: print(f"login from a new device: {user}", flush=True)
    r = jsonify(user=user); r.set_cookie("__Host-rewind", token, max_age=LIFE, secure=True, httponly=True, samesite="Strict", path="/"); return r


@app.post("/api/logout")
def logout():
    db().execute("DELETE FROM session WHERE id=?", (g.session,)); r = jsonify(ok=True)
    r.set_cookie("__Host-rewind", "", max_age=0, secure=True, httponly=True, samesite="Strict", path="/"); return r


SAVING = threading.Lock()


@app.post("/api/password")
def password():
    """Choose your own app password, or the file-transfer password if you have that account. Neither is ever stored or logged as text."""
    from argon2 import PasswordHasher
    from argon2.exceptions import Argon2Error, InvalidHashError
    d = request.get_json(); new, current, kind = str(d.get("new", "")), str(d.get("current", ""))[:1000], d.get("kind"); record = users()[g.user]; first = g.user in g.starter
    if kind not in ("app", "transfer") or (kind == "transfer" and (g.user != c.P.transfer or first)): raise Stop(400, "Not possible")
    key = (g.user + " password", (request.remote_addr or "local")[:60]); now = time.time(); count, until = TRIES.get(key, (0, 0))
    if count >= 5 and now < until: raise Stop(429, "Too many tries. Please wait a few minutes.")
    def fits(text):
        try: return PasswordHasher().verify(record, text)
        except (Argon2Error, InvalidHashError): return False
    if not first and not fits(current): TRIES[key] = (count + 1, now + 900); raise Stop(403, "Your current app password is not right")
    if not 14 <= len(new) <= 128: raise Stop(400, "Please use 14 to 128 characters")
    if not new.isprintable() or new != new.strip(): raise Stop(400, "Please leave out line breaks, and spaces at the start or end")
    if fits(new): raise Stop(400, "Please choose a password you are not using yet")
    TRIES.pop(key, None)
    if kind == "app":
        with SAVING:
            known = json.loads(USERS.read_text())[g.user]; mine = own(); made = PasswordHasher().hash(new)
            mine[g.user] = {"for": stamp(known["hash"] if isinstance(known, dict) else known), "hash": made}
            part = STATE / "own-passwords.new"; part.touch(0o600); part.write_text(json.dumps(mine)); os.replace(part, STATE / "own-passwords.json")
        print(f"app password changed: {g.user}", flush=True); return begin(g.user, made)
    # Only a scrambled form leaves this program. A small root service, which can do nothing else, puts it on that writer's account.
    made = subprocess.run(["openssl", "passwd", "-6", "-stdin"], input=new + "\n", capture_output=True, text=True, timeout=10, check=True).stdout.strip()
    ask_file = STATE / "transfer-password"; part = STATE / "transfer-password.new"; part.touch(0o600); part.write_text(made); os.replace(part, ask_file)
    for _ in range(40):
        if not ask_file.exists(): print(f"file-transfer password changed: {g.user}", flush=True); return jsonify(ok=True)
        time.sleep(.25)
    raise Stop(503, "Cowriter Desk has not set it yet. Please try again in a minute.")


@app.get("/api/guide/<name>")
def guide(name):
    if name not in ("start-here", "claude-prompt"): raise Stop(404, "Not found")
    text = (Path(__file__).parent / "guides" / {"start-here": "start-here.md", "claude-prompt": "writing-prompt.md"}[name]).read_text()
    return jsonify(text=text.replace("[STARTER PASSWORD]", "(only in your private copy)").replace("[EXPIRES]", "(only in your private copy)"))


@app.get("/api/me")
def me():
    return jsonify(user=g.user, name=c.WRITERS[g.user], owner=g.user == c.OWNER, starter=g.user in g.starter, transfer=g.user == c.P.transfer, types=c.TYPES, parts=list(c.PARTS), role=c.P.people[g.user]["role"],
                   approvals=c.P.mode, needed=c.P.need, people=[{"id": w, "name": p["name"], "short": c.P.short[w], "role": p["role"], "parts": p.get("parts", []), "types": p.get("types", [])} for w, p in c.P.people.items()])


@app.get("/api/devices")
def devices():
    rows = db().execute("SELECT id,user,device,made,seen FROM session ORDER BY seen DESC").fetchall()
    return jsonify([{**dict(r), "this": r["id"] == g.session} for r in rows if g.user == c.OWNER or r["user"] == g.user])


@app.post("/api/devices/end")
def end_device():
    sql, args = "DELETE FROM session WHERE id=?", [str(request.get_json().get("id"))]
    if g.user != c.OWNER: sql += " AND user=?"; args.append(g.user)
    return jsonify(ended=db().execute(sql, args).rowcount)


def named(suffix):
    kind, part, title = (request.args.get(k, "") for k in ("type", "part", "title"))
    if request.args.get("loose") and (fits := c.parse_name(request.args.get("name", ""))): kind, part, title = fits
    title = c.slug(title)
    if kind not in (*c.TYPES, "book") or part not in c.PARTS or not title: raise Stop(400, "Please choose a type, a part and a title")      # book: a whole manuscript, split into chapters
    return f"{kind}_{part}_{title}{suffix}"


def room(size):
    folder = c.ROOT / g.user / "submit"; used = sum(e.stat(follow_symlinks=False).st_size for e in os.scandir(folder))
    if used + size > QUOTA or shutil.disk_usage(folder).free - size < SPARE: raise Stop(507, "Cowriter Desk is short of space. Your file is still on your device.")
    if len(os.listdir(folder)) > 500: raise Stop(429, "Too many files are waiting. Please try again later.")
    return folder


@app.post("/api/upload")
def upload():
    suffix = Path(request.args.get("name", "")).suffix.lower(); audio = suffix in c.AUDIO
    if not audio and suffix not in c.DOCS: raise Stop(415, "Only .md, .txt, .docx, .pdf and sound files are accepted")
    size = request.content_length or 0
    if not 0 < size <= (c.MAX_AUDIO if audio else c.MAX_DOC): raise Stop(413, "That file is empty or too large")
    token = request.headers.get("X-Upload-Id", "")
    if not re.fullmatch(r"[0-9a-f]{16,64}", token): raise Stop(400, "Bad upload")
    loose = request.args.get("loose") and not audio and not c.parse_name(request.args["name"])      # attached in the chat: it goes to the sorting list
    folder = room(size); name = (c.slug(Path(request.args["name"]).stem) or "document") + suffix if loose else named(suffix); seen = STATE / "uploads"; seen.mkdir(exist_ok=True); mark = seen / f"{g.user}-{token}"
    if mark.exists(): return jsonify(saved=mark.read_text(), again=True)
    part = folder / f".{token[:32]}.part"; got = 0
    try:
        with open(part, "wb") as out:
            while block := request.stream.read(1 << 20): got += len(block); out.write(block)
            out.flush(); os.fsync(out.fileno())
        if got != size: raise Stop(400, "The upload was cut off. Please try again.")
        stem = name[:-len(suffix)]
        for n in range(1, 1000):
            final = folder / (name if n == 1 else f"{stem}-{n}{suffix}")
            try: os.link(part, final); break
            except FileExistsError: continue
        else: raise Stop(409, "Please choose another title")
    finally: part.unlink(missing_ok=True)
    mark.write_text(final.name)
    for old in seen.iterdir():
        if old.stat().st_mtime < time.time() - 30 * 86400: old.unlink(missing_ok=True)
    return jsonify(saved=final.name)


@app.post("/api/submit-text")
def submit_text():
    text = str(request.get_json().get("text", "")).strip()
    if not text or len(text.encode()) > c.MAX_TEXT: raise Stop(400, "There is no text, or it is too long")
    folder = room(len(text)); name = named(".md")
    for n in range(1, 1000):
        path = folder / (name if n == 1 else f"{name[:-3]}-{n}.md")
        try: c.write_new(path, text + "\n"); return jsonify(saved=path.name)
        except FileExistsError: continue
    raise Stop(409, "Please choose another title")


SNIPPET = "note_series_chat-"  # Words dictated into one text box: a desk scene, a Scratchpad note, an idea or a Review note. They belong to that box, so they are never shared.


def areas():
    mine = {"transcripts": f"{g.user}/transcripts", "novels": "novels"}
    mine["feedback"] = f"{g.user}/feedback"; mine["drafts"] = f"{g.user}/drafts"
    if g.user == c.OWNER: mine.update({f"{w}-transcripts": f"{w}/transcripts" for w in sorted(c.P.active) if w != g.user and c.P.people[w].get("share_transcripts")})
    return mine


@app.get("/api/files")
def files():
    out = {}
    for area, base in areas().items():
        rows = []
        for folder, dirs, names in os.walk(c.ROOT / base):
            dirs[:] = sorted(d for d in dirs if not d.startswith("."))
            for n in names:
                p = Path(folder) / n
                if area.endswith("-transcripts") and n.startswith(SNIPPET): continue
                if n.endswith((".md", ".txt")) and not n.startswith(".") and not p.is_symlink(): rows.append({"path": str(p.relative_to(c.ROOT / base)), "time": p.stat().st_mtime})
        out[area] = sorted(rows, key=lambda r: r["path"] if area == "novels" else -r["time"])[:2000]
    waiting = [e.name for e in os.scandir(c.ROOT / g.user / "submit") if not e.name.startswith(".")]
    return jsonify(areas=out, waiting=sorted(waiting)[:200])


@app.get("/api/text")
def text():
    area = request.args.get("area", ""); base = areas().get(area)
    if not base or area.endswith("-transcripts") and Path(request.args.get("path", "")).name.startswith(SNIPPET): raise Stop(404, "Not found")
    return jsonify(text=c.read_text(c.ROOT / base, request.args.get("path", "")))


@app.post("/api/book")
def make_book():
    """A Word or EPUB file of one part of the story, from its approved chapters in the order the writer chose. It only reads the story."""
    import book
    d = request.get_json(); kind, part, order = d.get("format"), d.get("part"), d.get("order")
    if kind not in ("docx", "epub") or part not in c.PARTS: raise Stop(400, "Bad request")
    if not isinstance(order, list) or not 0 < len(order) <= 500: raise Stop(400, "There are no approved chapters in this part yet")
    home = c.target("chapter", part, "x").parent; chapters = []
    for path in map(str, order):
        if Path(path).parent != home or not path.endswith(".md") or not c.slug(Path(path).stem): raise Stop(400, "Only approved chapters can go in the book")
        chapters.append((Path(path).stem, c.read_text(c.ROOT / "novels", path)))
    title, author = (" ".join(str(d.get(k) or "").split())[:200] for k in ("title", "author")); title = title or "Untitled"
    data = book.docx(title, author, chapters) if kind == "docx" else book.epub(title, author, chapters)
    return send_file(io.BytesIO(data), as_attachment=True, download_name=f"{c.slug(title) or 'book'}.{kind}",
                     mimetype="application/vnd.openxmlformats-officedocument.wordprocessingml.document" if kind == "docx" else "application/epub+zip")


def item(name):
    if not re.fullmatch(c.ITEM, name): raise Stop(404, "Not found")
    return ask({"action": "item", "id": name})


@app.get("/api/review")
def review(): file_waiting(); return jsonify(ask({"action": "list"}))


@app.get("/api/review/<name>")
def review_one(name):
    d = item(name); m = d["meta"]; old = None
    if m["type"] not in c.ATLAS and not m["undo"]:
        try: old = c.read_text(c.ROOT / "novels", str(c.target(m["type"], m["part"], m["title"])))
        except OSError: pass
    d["diff"] = None if old is None else list(difflib.unified_diff(old.splitlines(), d["text"].splitlines(), "in the story now", "this version", lineterm="", n=2))[:4000]
    return jsonify({**d, "sha256": m["sha256"], "replaces": old is not None})


def sections(text):
    """Plain spoken text in pieces, so a small change only needs one new piece of sound."""
    text = re.sub(r"\A---\n.*?\n---\n", "", text, flags=re.S); out = []
    for block in re.split(r"\n\s*\n", text):
        block = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", block); block = re.sub(r"(?m)^\s*(#{1,6}|>|[-*+]|\d+\.)\s+", "", block)
        block = " ".join(re.sub(r"[*_`~|<>#]+", " ", block).split())
        if not re.search(r"\w", block): continue
        if len(re.findall(r"[\u3040-\u30ff\u4e00-\u9fff]", block)) > len(block) * 0.2: continue      # Jenny only speaks English
        piece = ""
        for sentence in re.split(r"(?<=[.!?\u2026][\"\u201d\u2019 ])\s*", block):
            while len(sentence) > 1200: cut = sentence.rfind(" ", 1, 1200) + 1 or 1200; out.append(sentence[:cut]); sentence = sentence[cut:]
            if len(piece) + len(sentence) > 1200: out.append(piece); piece = ""
            piece += (" " if piece and not piece.endswith(" ") else "") + sentence
        if piece.strip(): out.append(piece)
    return [p.strip() for p in out if p.strip()]


@app.post("/api/listen")
def listen():
    d = request.get_json(); area, path = str(d.get("area", "")), str(d.get("path", ""))
    if area == "review": body = item(path)["text"]
    elif area == "say": body = str(d.get("text", ""))[:20000]
    else:
        base = areas().get(area)
        if not base: raise Stop(404, "Not found")
        body = c.read_text(c.ROOT / base, path)
    parts = sections(body); mine = Path(VOICE + g.user); keys = []
    if not parts: raise Stop(400, "There is no English text to read aloud")
    if len(parts) > 3000 or len(os.listdir(mine / "queue")) > 3000: raise Stop(429, "Too much is waiting to be read aloud")
    for p in parts:
        key = c.sha("jenny-1\0" + p); keys.append(key); sound = mine / "sound" / f"{key}.mp3"
        bad = mine / "sound" / f"{key}.failed"
        if sound.exists() or (bad.exists() and time.time() - bad.stat().st_mtime < 3600): continue        # try a failed piece again after an hour
        try: c.write_new(mine / "queue" / f"{key}.txt", p)
        except FileExistsError: pass
    return jsonify(keys=keys)


@app.get("/api/sound/<key>")
def sound(key):
    if not re.fullmatch(r"[0-9a-f]{64}", key): raise Stop(404, "Not found")
    mine = Path(VOICE + g.user)
    if (mine / "sound" / f"{key}.mp3").exists(): return send_from_directory(mine / "sound", f"{key}.mp3", mimetype="audio/mpeg", conditional=True)
    if (mine / "queue" / f"{key}.txt").exists(): return jsonify(waiting=True), 202
    raise Stop(410, "This part could not be read aloud")


def ask(message):
    with socket.socket(socket.AF_UNIX) as s:
        s.settimeout(60)
        try: s.connect(EDITOR)
        except OSError: raise Stop(503, "The review service is not running")
        s.sendall(json.dumps({**message, "user": g.user}).encode() + b"\n"); data = b""
        while block := s.recv(1 << 16): data += block
    answer = json.loads(data)
    if not answer.pop("done"): raise Stop(409, answer["error"])
    return answer


@app.post("/api/decide")
def decide():
    d = request.get_json()
    if d.get("action") not in ("approve", "cancel", "return", "reject", "undo", "add", "sort", "split", "people"): raise Stop(400, "Not a known action")
    return jsonify(ask({k: d.get(k) for k in ("action", "id", "sha256", "note", "text", "commit", "password", "type", "part", "title", "heading", "builds_on", "replaces", "skip", "sorting", "origin", "people", "approvals", "approvals_needed")}))


@app.get("/api/history")
def history(): return jsonify(ask({"action": "history"}))


# --- Ask Cowriter Desk. It only ever shows what is written, with its source. The search itself decides what each writer may see. ---

INDEX = {}
def scopes():
    mine = [("in the story", "novels"), ("your drafts", f"{g.user}/drafts"), ("your transcripts", f"{g.user}/transcripts")]
    return mine


def index():
    """One small search table per writer, rebuilt when a file changes."""
    found = []
    for label, base in scopes():
        for folder, dirs, names in os.walk(c.ROOT / base):
            dirs[:] = sorted(d for d in dirs if not d.startswith("."))
            for n in sorted(names):
                p = Path(folder) / n
                if n.startswith((".", "note_series_chat-")) or p.is_symlink() or n in ("README.md", "CLAUDE.md"): continue
                if p.suffix == ".json" and base == "novels" and "atlas" in p.parts or p.suffix in (".md", ".txt") and not (base == "novels" and p.with_suffix(".json").exists()): found.append((label, base, p, p.stat().st_mtime_ns))
    mark = hash(tuple((str(p), t) for _, _, p, t in found)); old = INDEX.get(g.user)
    if old and old[0] == mark: return old[1]
    base_db = sqlite3.connect(":memory:", check_same_thread=False); base_db.execute("CREATE VIRTUAL TABLE t USING fts5(name, body, label UNINDEXED, area UNINDEXED, path UNINDEXED, number UNINDEXED, author UNINDEXED, time UNINDEXED, tokenize='porter unicode61')")
    for label, base, p, t in found:
        rel = str(p.relative_to(c.ROOT / base)); when = dt.datetime.fromtimestamp(t / 1e9, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        try: body = c.read_text(c.ROOT / base, rel)
        except (OSError, ValueError): continue
        if p.suffix == ".json":
            try: rec = json.loads(body)
            except ValueError: continue
            rows = [(f"{rec['name']} {' '.join(rec['aliases'])} {e.get('heading') or ''}", e["text"], label, "novels", rel[:-5] + ".md", e["id"], e["author"], e["created"]) for e in rec["entries"] if e["status"] == "approved"]
        else:
            body = re.sub(r"\A---\n.*?\n---\n", "", body, flags=re.S); area = {"novels": "novels", f"{g.user}/transcripts": "transcripts"}.get(base, "drafts"); rows, piece = [], ""
            for para in re.split(r"\n\s*\n", body) + [None]:
                if para is None or len(piece) + len(para) > 700:
                    if piece.strip(): rows.append((p.stem.replace("-", " ").replace("_", " "), piece.strip()[:4000], label, area, rel, "", "" if base == "novels" else g.user, when))
                    piece = ""
                piece += (para or "") + "\n\n"
        base_db.executemany("INSERT INTO t VALUES(?,?,?,?,?,?,?,?)", rows)
    INDEX[g.user] = (mark, base_db); return base_db


PLAIN = set("a an and are about any as at be been but by can could did do does for from had has have he her him his how i in is it its just know list me my of on or our please rewind say she show so tell than that the their them there they this to up us was we were what when where which who whom whose why will with would you your story archive everything".split())
def search(question):
    words = [w for w in re.findall(r"\w+", question.lower()) if w not in PLAIN and len(w) > 1][:12]
    if not words: return [], words
    base, rows = index(), []
    for joiner in (" AND ", " OR "):
        rows = base.execute("SELECT *, bm25(t, 6.0, 1.0) AS s FROM t WHERE t MATCH ? ORDER BY label!='in the story', s LIMIT 12", (joiner.join(f'"{w}"' for w in words),)).fetchall()
        if rows: return [dict(zip(("name", "text", "label", "area", "path", "number", "author", "time"), r)) | {"all_words": joiner == " AND "} for r in rows], words
    return [], words


def chat_table():
    db().execute("CREATE TABLE IF NOT EXISTS chat(id INTEGER PRIMARY KEY, user TEXT, time REAL, question TEXT, answer TEXT)")


@app.post("/api/ask")
def ask_rewind():
    question = " ".join(str(request.get_json().get("text", "")).split())[:1000]
    if not question: raise Stop(400, "Please type or say a question")
    low = question.lower(); chat_table()
    if re.search(r"\b(what'?s new|what is new|anything new|recent changes|latest changes)\b", low):
        rows = ask({"action": "history"})["history"][:12]; out = {"say": "The latest changes to the story:" if rows else "Nothing has been added to the story yet.", "found": [], "lines": [f"{h['when'][:10]}, {h['who']}: {h['what']}" for h in rows]}
    elif re.search(r"\b(waiting|to approve|need(s)? (my )?approval)\b", low):
        rows = ask({"action": "list"})["items"]; mine = [x for x in rows if g.user not in x["ok"] and x["can"]]; out = {"say": f"{len(mine)} items are waiting for you. {len(rows) - len(mine)} are waiting for someone else.", "found": [], "lines": [f"R-{x['number']:04d}, {x['type']}: {x['heading'] or x['title']}" for x in mine[:30]]}
    else:
        found, words = search(question); exact = [f for f in found if f["all_words"]]; story = [f for f in found if f["label"] == "in the story"]
        if exact and story: say = "Here is what the story says:"
        elif exact: say = "That isn't in the archive yet. These are only in your own drafts and transcripts:"
        elif found: say = "That isn't in the archive yet. The closest records are:"
        else: say = "That isn't in the archive yet."
        out = {"say": say, "found": found, "lines": []}
    db().execute("INSERT INTO chat(user,time,question,answer) VALUES(?,?,?,?)", (g.user, time.time(), question, json.dumps(out)))
    return jsonify(out)


@app.get("/api/chat")
def chat():
    chat_table(); rows = db().execute("SELECT time,question,answer FROM chat WHERE user=? ORDER BY id DESC LIMIT 20", (g.user,)).fetchall()
    return jsonify([{"time": r["time"], "question": r["question"], **json.loads(r["answer"])} for r in reversed(rows)])


@app.post("/api/chat/clear")
def chat_clear(): chat_table(); return jsonify(cleared=db().execute("DELETE FROM chat WHERE user=?", (g.user,)).rowcount)


# --- The writing desk. Each writer's own scenes, which the other writer cannot see. It never touches the story:
# a finished chapter goes to Review like everything else. Its own file, so the nightly backup can take it without the sign-ins. ---

SCENE, SCENES, DESK_ROOM, BREAK = 400_000, 2000, 200 << 20, "\n\n* * *\n\n"
def desk():
    if "desk" not in g:
        g.desk = sqlite3.connect(STATE / "desk.db", timeout=10); g.desk.row_factory = sqlite3.Row
        g.desk.executescript("""CREATE TABLE IF NOT EXISTS scene(id INTEGER PRIMARY KEY AUTOINCREMENT, user TEXT, part TEXT, chapter TEXT, title TEXT, place REAL, text TEXT, words INTEGER, version INTEGER, saved REAL, binned INTEGER DEFAULT 0);
            CREATE TABLE IF NOT EXISTS earlier(id INTEGER PRIMARY KEY AUTOINCREMENT, scene INTEGER, time REAL, words INTEGER, text TEXT); CREATE INDEX IF NOT EXISTS earlier_scene ON earlier(scene);
            CREATE TABLE IF NOT EXISTS help(id INTEGER PRIMARY KEY AUTOINCREMENT, user TEXT, scene INTEGER, kind TEXT, ask TEXT, status TEXT, answer TEXT, made REAL); CREATE TABLE IF NOT EXISTS helper(id INTEGER PRIMARY KEY CHECK(id=1), seen REAL);
            CREATE TABLE IF NOT EXISTS found(help INTEGER PRIMARY KEY, user TEXT, target TEXT, part TEXT, source TEXT, filed INTEGER, said TEXT);
            CREATE TABLE IF NOT EXISTS scratch(id INTEGER PRIMARY KEY AUTOINCREMENT, user TEXT, title TEXT, text TEXT, version INTEGER, saved REAL)""")
    return g.desk


@app.teardown_appcontext
def shut_desk(e):
    if "desk" in g: (g.desk.rollback if e else g.desk.commit)(); g.desk.close()


def words(text): return len(re.findall(r"[^\W_]+(?:['\u2019-][^\W_]+)*", text))
def line(value, what):
    value = " ".join(str(value or "").split())[:80]
    if not value: raise Stop(400, f"Please add a {what}")
    return value


def body():
    if (request.content_length or 0) > 4 * SCENE: raise Stop(413, "This scene is too long. Please split it into two.")
    d = request.get_json()
    if not isinstance(d, dict): raise Stop(400, "Bad request")
    return d


def scene(number):
    row = desk().execute("SELECT * FROM scene WHERE id=? AND user=?", (number if type(number) is int else -1, g.user)).fetchone()
    if not row: raise Stop(404, "That scene is not on your desk")
    return row


def new_scene(part, chapter, title, text="", place=None):
    if part not in c.PARTS: raise Stop(400, "Please choose a part of the story")
    chapter = line(chapter, "chapter name")
    if not c.slug(chapter): raise Stop(400, "Please use letters or numbers in the chapter name")
    count, last = desk().execute("SELECT count(*), max(place) FROM scene WHERE user=?", (g.user,)).fetchone()
    if count >= SCENES: raise Stop(429, "Your desk is full")
    return desk().execute("INSERT INTO scene(user,part,chapter,title,place,text,words,version,saved) VALUES(?,?,?,?,?,?,?,1,?)", (g.user, part, chapter, line(title, "scene name"), place if place is not None else (last or 0) + 1, text, words(text), time.time())).lastrowid


@app.get("/api/desk")
def desk_list(): return jsonify(scenes=[dict(r) for r in desk().execute("SELECT id,part,chapter,title,words,saved,binned FROM scene WHERE user=? ORDER BY place,id", (g.user,))])


@app.get("/api/desk/<int:number>")
def desk_scene(number):
    row = dict(scene(number)); row.pop("user")
    return jsonify(**row, earlier=[dict(r) for r in desk().execute("SELECT id,time,words FROM earlier WHERE scene=? ORDER BY id DESC", (number,))])


@app.get("/api/desk/<int:number>/earlier/<int:old>")
def desk_earlier(number, old):
    row = desk().execute("SELECT text FROM earlier WHERE id=? AND scene=?", (old, scene(number)["id"])).fetchone()
    if not row: raise Stop(404, "Not found")
    return jsonify(text=row["text"])


@app.post("/api/desk/new")
def desk_new(): d = body(); return jsonify(id=new_scene(d.get("part"), d.get("chapter"), d.get("title")))


@app.post("/api/desk/save")
def desk_save():
    d = body(); text = str(d.get("text", "")).replace("\r\n", "\n"); title = line(d.get("title"), "scene name"); now = time.time()
    if len(text) > SCENE: raise Stop(413, "This scene is too long. Please split it into two.")
    desk().execute("BEGIN IMMEDIATE"); row = scene(d.get("id"))
    if row["version"] != d.get("version"):
        if (row["text"], row["title"]) == (text, title): return jsonify(id=row["id"], version=row["version"])       # the same save, sent twice
        made = new_scene(row["part"], row["chapter"], title[:60] + " (other copy)", text, row["place"] + .0001)         # changed on two devices: keep both
        return jsonify(id=made, version=1, copy=True)
    if row["text"] != text:
        used = desk().execute("SELECT (SELECT coalesce(sum(length(text)),0) FROM scene WHERE user=?1) + (SELECT coalesce(sum(length(e.text)),0) FROM earlier e JOIN scene s ON s.id=e.scene WHERE s.user=?1)", (g.user,)).fetchone()[0]
        if used + len(text) > DESK_ROOM or shutil.disk_usage(STATE).free < SPARE: raise Stop(507, "Cowriter Desk is short of space. Please copy this text somewhere safe.")
        # An earlier version every ten minutes, and always before a large cut.
        last = desk().execute("SELECT max(time) FROM earlier WHERE scene=?", (row["id"],)).fetchone()[0] or 0
        if row["text"].strip() and (now - last > 600 or len(text) < len(row["text"]) * .7):
            desk().execute("INSERT INTO earlier(scene,time,words,text) VALUES(?,?,?,?)", (row["id"], row["saved"], row["words"], row["text"]))
            desk().execute("DELETE FROM earlier WHERE scene=? AND id NOT IN (SELECT id FROM earlier WHERE scene=? ORDER BY id DESC LIMIT 40)", (row["id"], row["id"]))
    desk().execute("UPDATE scene SET title=?,text=?,words=?,version=version+1,saved=? WHERE id=?", (title, text, words(text), now, row["id"]))
    return jsonify(id=row["id"], version=row["version"] + 1)


@app.post("/api/desk/bin")
def desk_bin():
    d = body(); row = scene(d.get("id")); desk().execute("UPDATE scene SET binned=? WHERE id=?", (int(bool(d.get("binned"))), row["id"])); return jsonify(ok=True)


@app.post("/api/desk/move")
def desk_move():
    d = body(); desk().execute("BEGIN IMMEDIATE"); row = scene(d.get("id")); up = bool(d.get("up"))
    near = desk().execute(f"SELECT id,place FROM scene WHERE user=? AND part=? AND chapter=? AND binned=0 AND place{'<' if up else '>'}? ORDER BY place {'DESC' if up else 'ASC'} LIMIT 1", (g.user, row["part"], row["chapter"], row["place"])).fetchone()
    if near: desk().executemany("UPDATE scene SET place=? WHERE id=?", ((near["place"], row["id"]), (row["place"], near["id"])))
    return jsonify(moved=bool(near))


@app.post("/api/desk/rename")
def desk_rename():
    d = body(); to = line(d.get("to"), "chapter name")
    if d.get("to_part") not in c.PARTS or not c.slug(to): raise Stop(400, "Please choose a part and a name with letters or numbers")
    return jsonify(renamed=desk().execute("UPDATE scene SET chapter=?,part=? WHERE user=? AND part=? AND chapter=?", (to, d["to_part"], g.user, str(d.get("part")), str(d.get("chapter")))).rowcount)


@app.post("/api/desk/copy")
def desk_copy():
    """Bring a chapter of the story to the desk, to work on a new version. The story itself stays as it is."""
    path = str(body().get("path", "")); bits = Path(path).parts; part = next((k for k, v in c.PARTS.items() if v and bits[1:2] == (v,)), "series"); stem = Path(path).stem
    if bits != ("series", *([c.PARTS[part]] if c.PARTS[part] else []), "chapters", f"{stem}.md"): raise Stop(400, "Only chapters can be copied to the desk")
    text = c.read_text(c.ROOT / "novels", path); head = re.match(r"\s*# (.+)\n", text); chapter = stem
    if head and c.slug(head[1]) == stem: chapter = line(head[1], "chapter name"); text = text[head.end():]
    if desk().execute("SELECT 1 FROM scene WHERE user=? AND part=? AND chapter=? AND binned=0", (g.user, part, chapter)).fetchone(): raise Stop(409, "This chapter is already on your desk")
    pieces = [p.strip() for p in text.split(BREAK) if p.strip()] or [""]
    if any(len(p) > SCENE for p in pieces): raise Stop(413, "This chapter is too long to copy as one scene")
    return jsonify(id=[new_scene(part, chapter, f"Scene {n}", p) for n, p in enumerate(pieces, 1)][0])


# The scratchpad: each writer's own notes, kept beside the desk. They are not part of the story; a note becomes an idea only when its writer sends it to Review.
NOTE, NOTES = 100_000, 500
def scratch_row(number):
    row = desk().execute("SELECT * FROM scratch WHERE id=? AND user=?", (number if type(number) is int else -1, g.user)).fetchone()
    if not row: raise Stop(404, "That note is not on your scratchpad")
    return row


def new_note(title, text):
    if desk().execute("SELECT count(*) FROM scratch WHERE user=?", (g.user,)).fetchone()[0] >= NOTES: raise Stop(429, "Your scratchpad is full")
    return desk().execute("INSERT INTO scratch(user,title,text,version,saved) VALUES(?,?,?,1,?)", (g.user, title, text, time.time())).lastrowid


@app.get("/api/desk/scratch")
def scratch_list(): return jsonify(notes=[dict(r) for r in desk().execute("SELECT id,title,substr(text,1,120) AS start,saved FROM scratch WHERE user=? ORDER BY saved DESC, id DESC", (g.user,))])


@app.get("/api/desk/scratch/<int:number>")
def scratch_one(number): row = scratch_row(number); return jsonify(id=row["id"], title=row["title"], text=row["text"], version=row["version"])


@app.post("/api/desk/scratch/save")
def scratch_save():
    d = body(); text = str(d.get("text", "")).replace("\r\n", "\n"); title = " ".join(str(d.get("title") or "").split())[:80] or "Untitled note"
    if len(text) > NOTE: raise Stop(413, "This note is too long. Please split it into two.")
    desk().execute("BEGIN IMMEDIATE")
    if d.get("id") is None: return jsonify(id=new_note(title, text), version=1)
    row = scratch_row(d.get("id"))
    if row["version"] != d.get("version"):
        if (row["title"], row["text"]) == (title, text): return jsonify(id=row["id"], version=row["version"])        # the same save, sent twice
        return jsonify(id=new_note(title[:60] + " (other copy)", text), version=1, copy=True)                        # changed on two devices: keep both
    desk().execute("UPDATE scratch SET title=?,text=?,version=version+1,saved=? WHERE id=?", (title, text, time.time(), row["id"]))
    return jsonify(id=row["id"], version=row["version"] + 1)


@app.post("/api/desk/scratch/delete")
def scratch_delete(): row = scratch_row(body().get("id")); desk().execute("DELETE FROM scratch WHERE id=?", (row["id"],)); return jsonify(deleted=True)


# the local model looks after the approved story: it compares text with it. Cowriter Desk only leaves the question here; helper.py hands it over. An answer never changes any text.
READS = 12000
def facts_for(text):
    """The approved facts closest to this scene: first those whose name is in it, then by shared words."""
    pick = lambda s: {w for w in re.findall(r"[^\W\d_]{4,}", s.lower())} - PLAIN; mine = pick(text); out = []
    for name, fact, number in index().execute("SELECT name, body, number FROM t WHERE label='in the story' AND number!=''"):
        named_here = len(pick(name) & mine); shared = len(pick(fact) & mine)
        if named_here or shared >= 3: out.append((named_here * 5 + shared, number, {"number": number, "name": name.strip()[:100], "text": fact[:600]}))
    return [f for _, _, f in sorted(out, key=lambda x: (-x[0], x[1]))[:8]]


def helper_ready():
    row = desk().execute("SELECT seen FROM helper WHERE id=1").fetchone(); return bool(row and time.time() - row["seen"] < 60)


@app.get("/api/desk/helper")
def helper_state():
    """The desk asks this when it opens, so the model is loaded before the first question."""
    ready = helper_ready()
    if ready and not desk().execute("SELECT 1 FROM help WHERE kind='wake' AND made>?", (time.time() - 600,)).fetchone(): desk().execute("INSERT INTO help(user,kind,ask,status,made) VALUES('','wake','{}','queued',?)", (time.time(),))
    return jsonify(ready=ready)


@app.post("/api/desk/help")
def help_ask():
    """Compare text with the approved story, or turn it into short notes. The text is a scene on the writer's own desk, a piece on Review, or their own transcript."""
    d = body(); kind = d.get("kind", "continuity"); number = 0
    if kind not in ("continuity", "notes", "facts"): raise Stop(400, "Not a known question")
    target = {k: d[k] for k in ("review", "transcript") if d.get(k)} or {"id": d.get("id")}; text, part, source = source_of(target)
    if target.get("id") is not None: number = target["id"]
    if not text.strip(): raise Stop(400, "This scene is still empty")
    if not helper_ready(): raise Stop(503, "the local model is not reachable right now. Your writing is safe.")
    if desk().execute("SELECT count(*) FROM help WHERE user=? AND status IN ('queued','running')", (g.user,)).fetchone()[0] >= 2: raise Stop(429, "the local model is still working on your last question")
    question = {"scene": text[:READS], "facts": facts_for(text[:READS]) if kind == "continuity" else [], **({"names": atlas_names()} if kind == "facts" else {})}
    made = desk().execute("INSERT INTO help(user,scene,kind,ask,status,made) VALUES(?,?,?,?,'queued',?)", (g.user, number, kind, json.dumps(question), time.time())).lastrowid
    if kind == "facts": desk().execute("INSERT INTO found(help,user,target,part,source) VALUES(?,?,?,?,?)", (made, g.user, json.dumps(target), part, source))
    return jsonify(id=made, cut=len(text) > READS)


def source_of(target):
    """The text a question is about, the part of the story it belongs to, and how Review names it: a piece on Review, the writer's own transcript, or a scene on their desk."""
    if target.get("review"): d = item(str(target["review"])); m = d["meta"]; return d["text"], m["part"], f"R-{m['number']:04d} {m.get('heading') or m['title']}"
    if target.get("transcript"): path = str(target["transcript"]); return re.sub(r"\A---\n.*?\n---\n", "", c.read_text(c.ROOT / g.user / "transcripts", path), flags=re.S), "series", f"the transcript {path}"
    row = scene(target.get("id")); return row["text"], row["part"], f"the desk scene \u201c{row['title']}\u201d in {row['chapter']}"


def atlas_names():
    """The names in the Story Atlas, so the local model spells them the same way."""
    out = []
    for p in sorted((c.ROOT / "novels" / "atlas").glob("*/*/*.json")):
        try: rec = json.loads(c.read_text(c.ROOT / "novels", str(p.relative_to(c.ROOT / "novels"))))
        except (OSError, ValueError): continue
        out.append(str(rec.get("name") or p.stem)[:80] + (f" (also called {', '.join(map(str, rec['aliases'][:5]))})" if rec.get("aliases") else ""))
    return out[:150]


def flat(text): return " ".join(re.sub(r"[\u2018\u2019]", "'", re.sub(r"[\u201c\u201d]", '"', str(text))).split()).lower().strip(" .\"'")
def file_found(row):
    """Send what the local model found to Review, once. Only quotes that really are in the text go; each waits for approval like any import."""
    f = desk().execute("SELECT * FROM found WHERE help=? AND user=?", (row["id"], g.user)).fetchone()
    if not f: return {"answer": row["answer"], "filed": 0}
    if f["said"] is not None: return {"answer": f["said"], "filed": f["filed"]}
    try: d = json.loads(row["answer"]); got = d["facts"]; assert isinstance(got, list)
    except (ValueError, TypeError, KeyError, AssertionError): got = None
    if got is None: said, filed = "The local model\u2019s answer could not be read. Please try again.", 0
    else:
        try: whole = flat(source_of(json.loads(f["target"]))[0][:READS])
        except (Stop, OSError, ValueError): whole = ""
        rows, dropped = [], int(d.get("dropped") or 0) if str(d.get("dropped", 0)).isdigit() else 0
        for x in got[:60]:
            x = x if isinstance(x, dict) else {}; quote = " ".join(str(x.get("quote", "")).split())
            if x.get("type") not in c.ATLAS or not c.slug(x.get("subject", "")) or len(flat(quote)) < 4 or flat(quote) not in whole: dropped += 1; continue
            rows.append({"type": x["type"], "title": " ".join(str(x["subject"]).split())[:80], "heading": " ".join(str(x.get("heading") or x["subject"]).split())[:100], "text": quote[:1200]})
        filed = len(ask({"action": "found", "rows": rows, "part": f["part"], "source": f["source"], "model": str(d.get("model", ""))[:60]})["ids"]) if rows else 0
        count = lambda k: int(d.get(k) or 0) if str(d.get(k, 0)).isdigit() else 0; more, missed = count("more"), count("missed")
        said = (f"Found {filed} story fact{'s' * (filed != 1)}. {'They are' if filed != 1 else 'It is'} waiting for you on Review, marked \u201cfound by the local model\u201d. Nothing joins the story until it is approved." if filed else "No new story facts were found.") \
            + (f" {left} left out, because {'its' if left == 1 else 'their'} words are not in the text, or {'it is' if left == 1 else 'they are'} already on Review or in the Story Atlas." if (left := dropped + len(rows) - filed) else "") \
            + (f" {more} more did not fit in one answer." if more else "") + (" The local model could not read part of the text, so please try again later." if missed else "")
    desk().execute("UPDATE found SET filed=?, said=? WHERE help=?", (filed, said, row["id"])); return {"answer": said, "filed": filed}


def file_waiting():
    """Answers that came back after the writer closed the page are sent to Review when they next open it."""
    desk().execute("DELETE FROM found WHERE help NOT IN (SELECT id FROM help)")
    for row in desk().execute("SELECT help.* FROM help JOIN found ON found.help=help.id WHERE help.user=? AND help.kind='facts' AND help.status='done' AND found.said IS NULL", (g.user,)).fetchall():
        with contextlib.suppress(Stop): file_found(row)


@app.post("/api/desk/facts")
def desk_facts():
    """The few approved facts that belong with this text, for the prompt a writer takes to their own AI."""
    return jsonify(facts=facts_for(str(body().get("text", ""))[:SCENE]))


@app.get("/api/desk/checks")
def checks():
    """The writer's continuity checks from the last week, newest first, with the desk scene each one was about. Answers are kept a week, then the helper clears them."""
    rows = desk().execute("SELECT h.id, h.scene, h.status, h.answer, h.made, s.title, s.chapter, s.part FROM help h LEFT JOIN scene s ON s.id=h.scene AND s.user=h.user WHERE h.user=? AND h.kind='continuity' ORDER BY h.id DESC LIMIT 300", (g.user,))
    return jsonify(checks=[dict(r) for r in rows])


@app.get("/api/desk/help/<int:number>")
def help_answer(number):
    row = desk().execute("SELECT id,kind,status,answer FROM help WHERE id=? AND user=?", (number, g.user)).fetchone()
    if not row: raise Stop(404, "Not found")
    if row["kind"] == "facts" and row["status"] == "done": return jsonify(status="done", **file_found(row))
    return jsonify(status=row["status"], answer=row["answer"])


@app.get("/api/overview")
def overview():
    """Plain counts for the first page."""
    out = {"words": 0, "chapters": 0, "records": {}}; base = c.ROOT / "novels"
    for folder, dirs, names in os.walk(base):
        dirs[:] = [d for d in dirs if not d.startswith(".")]; bits = Path(folder).relative_to(base).parts
        for n in names:
            rel = str(Path(folder, n).relative_to(base))
            if bits[:1] == ("atlas",) and n.endswith(".json"): out["records"][bits[1]] = out["records"].get(bits[1], 0) + 1
            elif bits[-1:] == ("chapters",) and n.endswith(".md"):
                try: out["words"] += words(c.read_text(base, rel)); out["chapters"] += 1
                except (OSError, ValueError): continue
    scenes, total = desk().execute("SELECT count(*), coalesce(sum(words),0) FROM scene WHERE user=? AND binned=0", (g.user,)).fetchone()
    return jsonify(**out, desk_scenes=scenes, desk_words=total)


@app.get("/")
def home(): return send_from_directory(Path(__file__).parent / "static", "index.html")


@app.get("/<name>")
def static_file(name):
    if name not in ("app.js", "style.css", "worker.js", "manifest.json", "icon.svg"): raise Stop(404, "Not found")
    return send_from_directory(Path(__file__).parent / "static", name)


from argon2 import PasswordHasher as _P
DUMMY = _P().hash(secrets.token_hex(16))
if __name__ == "__main__":
    from waitress import serve
    os.umask(0o007); serve(app, host="127.0.0.1", port=int(os.environ.get("REWIND_PORT", "8321")), threads=8, max_request_body_size=c.MAX_AUDIO + 1024, ident=None,
                         trusted_proxy="127.0.0.1", trusted_proxy_headers={"x-forwarded-for"})
