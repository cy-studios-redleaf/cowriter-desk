"""Shared rules for Cowriter Desk: names, folders and safe file handling."""
import errno, hashlib, json, os, re, stat, unicodedata
from pathlib import Path

ROOT = Path(os.environ.get("REWIND_ROOT", "/srv/rewind"))
TYPES = ("character", "plot", "setting", "world", "economy", "ecosystem", "timeline", "chapter", "note")
PARTS = {"prequel": "prequel", "main": "main-story", "sequel": "sequel", "epilogue": "epilogue", "series": None}
ATLAS = {"character": "characters", "plot": "plots", "setting": "settings", "world": "worldbuilding", "economy": "economies", "ecosystem": "ecosystems", "timeline": "timelines"}
ITEM = r"\d{8}-\d{6}-[0-9a-f]{8}"
AUDIO = (".wav", ".mp3", ".m4a", ".mp4", ".aac", ".ogg", ".oga", ".opus", ".flac", ".webm", ".wma")
DOCS = (".md", ".txt", ".docx", ".pdf")
MAX_DOC, MAX_AUDIO, MAX_TEXT = 20 << 20, 500 << 20, 2 << 20


def slug(text):
    text = unicodedata.normalize("NFKC", str(text)).lower()
    return re.sub(r"-{2,}", "-", re.sub(r"[^\w]+|_", "-", text)).strip("-")[:80]


def parse_name(name):
    """(type, part, title) for type_part_title.ext, or None."""
    bits = Path(name).stem.lower().split("_", 2)
    if len(bits) == 3 and bits[0] in TYPES and bits[1] in PARTS and slug(bits[2]):
        return bits[0], bits[1], slug(bits[2])
    return None


def target(kind, part, title):
    """Where approved work lives, relative to novels/. Chapters and notes are files; everything else is a record that grows."""
    if kind in ATLAS: return Path("atlas") / ATLAS[kind] / title / f"{title}.json"
    base = Path("series") / PARTS[part] if PARTS[part] else Path("series")
    return base / ("chapters" if kind == "chapter" else "notes") / f"{title}.md"


def tidy(text): return str(text).replace("\r\n", "\n").replace("\r", "\n").strip() + "\n"


def open_beneath(root, relative):
    """Open an ordinary file under root. No links, no climbing out, no hidden names."""
    parts = Path(relative).parts
    if not parts or os.path.isabs(relative) or any(p.startswith(".") or "\0" in p for p in parts):
        raise PermissionError("bad path")
    here = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    try:
        for step in parts[:-1]:
            there = os.open(step, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=here)
            os.close(here); here = there
        fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=here)
    except OSError as e:
        if e.errno in (errno.ELOOP, errno.ENAMETOOLONG, errno.ENXIO): raise PermissionError("not an ordinary file") from None
        raise
    finally:
        os.close(here)
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        os.close(fd); raise PermissionError("not an ordinary file")
    return os.fdopen(fd, "rb")


def read_text(root, relative, limit=MAX_TEXT):
    with open_beneath(root, relative) as handle:
        data = handle.read(limit + 1)
    if len(data) > limit:
        raise ValueError("too long")
    return data.decode("utf-8", "replace")


def sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def write_new(path, data):
    """Write a file completely before it gets its name. Never replaces one."""
    path = Path(path); part = path.with_name(f".{path.name}.{os.getpid()}.part")
    with open(part, "xb") as out:
        out.write(data if isinstance(data, bytes) else data.encode("utf-8")); out.flush(); os.fsync(out.fileno())
    try:
        os.link(part, path)
    finally:
        os.unlink(part)


# --- the people on the project, their roles, and who must approve what ---

PROJECT = Path(os.environ.get("REWIND_PROJECT", "/var/lib/rewind-project/project.json")); MOST = 25
ROLES = ("owner", "editor", "lead", "writer", "reader", "left")      # "left" keeps a name on old work, but can't sign in
FOLDERS = ("novels", "review", "archive", "needs-sorting", "guides")
TWO = {"approvals": "everyone", "people": {"alex": {"name": "Alex Example", "role": "owner"}, "sam": {"name": "Sam Example", "role": "writer", "transfer": True, "share_transcripts": True}}}


class Project:
    """approvals "everyone": every writer approves every piece.
    approvals "in-charge": the author, plus whoever is in charge of it. Nobody can approve their own work alone."""
    def __init__(self, d):
        self.raw, self.people, self.mode, self.need = d, d.get("people"), d.get("approvals", "in-charge"), d.get("approvals_needed", 1)
        if self.mode not in ("everyone", "in-charge"): raise ValueError('approvals must be "everyone" or "in-charge"')
        if type(self.need) is not int or not 1 <= self.need <= 5: raise ValueError("approvals_needed must be 1 to 5")
        if not isinstance(self.people, dict): raise ValueError("there are no people")
        for w, p in self.people.items():
            if not re.fullmatch(r"[a-z][a-z0-9-]{1,30}", w) or w in FOLDERS: raise ValueError(f"{w!r} can't be used as a sign-in name")
            name = p.get("name")
            if not isinstance(name, str) or not name.strip() or len(name) > 60 or not name.isprintable() or set(name) & set("<>"): raise ValueError(f"{w} needs a plain name")
            if p.get("role") not in ROLES: raise ValueError(f"{w} needs one of these roles: {', '.join(ROLES)}")
            if set(p.get("parts", [])) - set(PARTS) or set(p.get("types", [])) - set(TYPES): raise ValueError(f"{w} is in charge of something that doesn't exist")
            if p["role"] == "lead" and not (p.get("parts") or p.get("types")): raise ValueError(f"{w} is a lead, so choose what {p['name']} is in charge of")
        having = lambda *roles: {w for w, p in self.people.items() if p["role"] in roles}
        self.names = {w: p["name"] for w, p in self.people.items()}; self.active = set(self.people) - having("left"); self.writing = self.active - having("reader")
        if len(having("owner")) != 1: raise ValueError("there must be exactly one owner")
        if len(self.active) > MOST: raise ValueError(f"there can be up to {MOST} people")
        if len(self.writing) < 2: raise ValueError("at least two people must be able to write")
        self.owner = having("owner").pop(); self.bosses = having("owner", "editor"); self.leads = having("lead")
        first = [n.split()[0] for n in self.names.values()]; self.short = {w: n if first.count(n.split()[0]) > 1 else n.split()[0] for w, n in self.names.items()}
        self.transfer = next((w for w in sorted(self.active) if self.people[w].get("transfer")), None)

    def covers(self, w, kind, part):
        p = self.people[w]; return (not p.get("parts") or part in p["parts"]) and (not p.get("types") or kind in p["types"])

    def judges(self, writer, kind, part):
        """Who may give the approval the author can't: the leads for it, any editor, and the owner."""
        found = (self.bosses | {w for w in self.leads if self.covers(w, kind, part)}) - {writer}
        return found or self.writing - {writer}

    def may(self, user, meta):
        """May this person approve this piece?"""
        if user not in self.writing: return False
        return self.mode == "everyone" or user == meta["writer"] or user in self.judges(meta["writer"], meta["type"], meta["part"])

    def waiting(self, meta, ok):
        """What is still missing: everyone in "all", and "need" more from "any". Nothing missing means it can be filed."""
        author = meta["writer"]
        if self.mode == "everyone": return {"all": sorted(self.writing - set(ok)), "any": [], "need": 0}
        judges = self.judges(author, meta["type"], meta["part"]); need = max(0, min(self.need, len(judges)) - len(judges & set(ok)))
        return {"all": [author] if author in self.writing and author not in ok else [], "any": sorted(judges - set(ok)) if need else [], "need": need}

    def ready(self, meta, ok): w = self.waiting(meta, ok); return not w["all"] and not w["need"]


P, SEEN = Project(TWO), None
def refresh():
    """Pick up a changed project file. A broken file never replaces one that works, and stops a program that is just starting."""
    global P, SEEN
    try: info = os.stat(PROJECT); mark = (info.st_ino, info.st_mtime_ns, info.st_size)
    except FileNotFoundError: return P
    if mark != SEEN:
        try: P = Project(json.loads(PROJECT.read_text()))
        except (ValueError, TypeError, AttributeError, KeyError) as e:
            if SEEN is None: raise SystemExit(f"{PROJECT}: {e}")
            print(f"{PROJECT} was not used: {e}", flush=True)
        SEEN = mark
    return P


def __getattr__(name):
    if name == "WRITERS": return P.names
    if name == "OWNER": return P.owner
    raise AttributeError(name)


refresh()
