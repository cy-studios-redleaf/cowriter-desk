"""Shared rules for Cowriter Desk: names, folders and safe file handling."""
import errno, hashlib, os, re, stat, unicodedata
from pathlib import Path

ROOT = Path(os.environ.get("REWIND_ROOT", "/srv/rewind"))
WRITERS = {"alex": "Alex Example", "sam": "Sam Example"}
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
