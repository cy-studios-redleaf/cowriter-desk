#!/usr/bin/env python3
"""Cowriter Desk intake: check one writer's submitted documents. Usage: intake.py <writer>

Both writers' work is only ever placed in review/. Nothing here can approve or change the story.
Runs without a network. Everything in a document is story text, never an instruction."""
import datetime as dt, json, os, re, resource, shutil, stat, subprocess, sys, time, zipfile
from pathlib import Path
import common as c

SETTLE = int(os.environ.get("REWIND_SETTLE", "10"))


def limits():
    resource.setrlimit(resource.RLIMIT_AS, (1 << 30, 1 << 30)); resource.setrlimit(resource.RLIMIT_CPU, (60, 60))
    resource.setrlimit(resource.RLIMIT_FSIZE, (c.MAX_TEXT, c.MAX_TEXT))


def docx_text(path):
    """Run in a limited child process: see extract()."""
    import docx
    lines = []
    for p in docx.Document(path).paragraphs:
        style = (p.style.name if p.style else "") or ""
        level = re.fullmatch(r"Heading ([1-6])", style)
        lines.append(("#" * int(level[1]) + " " if level else "") + p.text)
    return "\n\n".join(x for x in lines if x.strip())


def extract(path, suffix):
    head = Path(path).read_bytes()[:8]
    if suffix == ".docx":
        if not head.startswith(b"PK"): raise ValueError("this is not a real .docx file")
        with zipfile.ZipFile(path) as z:
            items = z.infolist()
            if len(items) > 2000 or sum(i.file_size for i in items) > 100 << 20: raise ValueError("it expands to too much data")
            if any("vbaproject" in i.filename.lower() for i in items): raise ValueError("it contains macros")
            if "word/document.xml" not in z.namelist(): raise ValueError("this is not a Word document")
        command = [sys.executable, "-E", __file__, "--docx", str(path)]
    elif suffix == ".pdf":
        if not head.startswith(b"%PDF"): raise ValueError("this is not a real .pdf file")
        command = ["/usr/bin/pdftotext", "-q", "-enc", "UTF-8", "-l", "600", "-nopgbrk", str(path), "-"]
    else:
        data = Path(path).read_bytes()
        if b"\0" in data: raise ValueError("this is not a text file")
        return data.decode("utf-8-sig", "replace")
    done = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, timeout=90, preexec_fn=limits, check=False)
    if done.returncode: raise ValueError("the document could not be read")
    return done.stdout.decode("utf-8", "replace")


def clean(text):
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\u200b\u202a-\u202e\u2060-\u2069\ufeff]", "", text).strip() + "\n"
    if len(text) < 2: raise ValueError("there is no text in it")
    if len(text.encode()) > c.MAX_TEXT: raise ValueError("it is too long; please split it")
    return text


def suggest(name):
    low = Path(name).stem.lower()
    kind = next((t for t in c.TYPES if t in low), "note"); part = next((p for p in c.PARTS if p in low), "main")
    rest = c.slug(re.sub("|".join(map(re.escape, (*c.TYPES, *c.PARTS))), " ", low)) or "title"
    return f"{kind}_{part}_{rest}{Path(name).suffix.lower()}"


def book(name):
    """(part, title) for a whole manuscript, named book_part_title.ext, or None."""
    bits = Path(name).stem.lower().split("_", 2)
    return (bits[1], c.slug(bits[2])) if len(bits) == 3 and bits[0] == "book" and bits[1] in c.PARTS and c.slug(bits[2]) else None


MARK = re.compile(r"(?i)(chapter|prologue|epilogue|interlude|foreword|afterword)\b[^\n]{0,70}")
def chapters(text, title):
    """A whole manuscript as (heading, text) chapters: split at its headings, or at lines such as "Chapter 3" that stand on their own.
    Level-1 headings mark chapters when at least two of them have text of their own; otherwise level 2 does, under a book title or parts.
    Text before the first chapter is kept as "Opening". A heading with no text under it, such as a book title, is left out."""
    lines = text.split("\n"); marked = []
    for n, l in enumerate(lines):
        if m := re.fullmatch(r"(#{1,2}) +(.+?)[ #]*", l.strip()): marked.append((n, len(m[1]), m[2]))
    if marked:
        own = lambda i: any(l.strip() and not l.lstrip().startswith("#") for l in lines[marked[i][0] + 1:marked[i + 1][0] if i + 1 < len(marked) else len(lines)])
        level = 1 if sum(m[1] == 1 and own(i) for i, m in enumerate(marked)) >= 2 else 2
        cuts = [(n, h) for n, lv, h in marked if lv <= level]
    else: cuts = [(n, l.strip()) for n, l in enumerate(lines) if MARK.fullmatch(l.strip()) and (n == 0 or not lines[n - 1].strip()) and not (re.search(r"[.!?,;]$", l.strip()) and len(l.split()) > 3)]
    if not cuts: return [(title.replace("-", " ").capitalize(), text.strip())]
    out = [("Opening", front)] if (front := "\n".join(lines[:cuts[0][0]]).strip()) else []
    for (n, head), end in zip(cuts, [n for n, _ in cuts[1:]] + [len(lines)]):
        body = "\n".join(lines[n + 1:end]).strip()
        if re.sub(r"(?m)^#{1,6} .*$", "", body).strip(): out.append((" ".join(head.split())[:100], body))
    return out


def manuscript(writer, name, parts, whole, original, digest, when):
    """One Review item for each chapter, in the manuscript's order. Each waits for approval like any other upload."""
    part, used = whole[0], set()
    for n, (head, body) in enumerate(parts, 1):
        title = c.slug(head) or f"chapter-{n}"; k = 2; base = title
        while title in used: title = f"{base}-{k}"; k += 1
        used.add(title); text = f"# {head}\n\n{body}\n"; item = f"{when:%Y%m%d-%H%M%S}-{c.sha(json.dumps([name, digest]))[:4]}{n:04x}"
        meta = {"id": item, "writer": writer, "name": name, "type": "chapter", "part": part, "title": title, "heading": head, "received": f"{when:%Y-%m-%dT%H:%M:%SZ}", "original": original,
                "target": str(c.target("chapter", part, title)), "sha256": c.sha(text), "source": f"the manuscript {name}"[:200], "sorted": {"by": "Cowriter Desk, at the manuscript\u2019s chapter headings"}}
        part_dir = c.ROOT / "review" / f".{item}"; part_dir.mkdir()
        (part_dir / "text.md").write_text(text); (part_dir / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1))
        os.rename(part_dir, c.ROOT / "review" / item)


def keep(fd_path, writer, name, digest, when):
    folder = c.ROOT / "archive" / writer / "documents" / f"{when:%Y-%m}"; folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{when:%Y%m%d-%H%M%S}-{digest[:8]}-{c.slug(Path(name).stem) or 'document'}{Path(name).suffix.lower()[:6]}"
    if not path.exists(): c.write_new(path, Path(fd_path).read_bytes())
    return str(path.relative_to(c.ROOT))


def handle(writer, name, work):
    source = c.ROOT / writer / "submit" / name; when = dt.datetime.now(dt.timezone.utc); suffix = Path(name).suffix.lower()
    before = os.lstat(source)
    if not 0 < before.st_size <= c.MAX_DOC: raise ValueError("it is empty or larger than 20 MB")
    copy = work / f"in{suffix if suffix in c.DOCS else '.bin'}"            # a fixed private copy; the original can no longer change it
    with c.open_beneath(source.parent, name) as h: copy.write_bytes(h.read(c.MAX_DOC + 1))
    import hashlib
    digest = hashlib.sha256(copy.read_bytes()).hexdigest(); original = keep(copy, writer, name, digest, when)
    named = c.parse_name(name); whole = book(name); parts = None
    if suffix not in c.DOCS: problem = "only .md, .txt, .docx and .pdf documents are accepted"
    elif not named and not whole: problem = f"the name does not fit type_part_title. Suggested: {suggest(name)}"
    else: problem = None
    text = None
    if not problem or named is None and suffix in c.DOCS:
        try: text = clean(extract(copy, suffix))
        except (ValueError, OSError, zipfile.BadZipFile, subprocess.SubprocessError) as e: problem = str(e)[:200] or type(e).__name__; text = None
    if whole and not problem:
        parts = [p for p in chapters(text, whole[1]) if p[1].strip()]          # a chapter with nothing in it is not sent to Review
        if not parts: problem = "it has no text under its chapter headings, so there is nothing to review"
        elif len(parts) > 300: problem = "it has more than 300 chapters; please split it into smaller files"

    item = f"{when:%Y%m%d-%H%M%S}-{c.sha(json.dumps([name, digest]))[:8]}"   # two files with the same text stay separate
    if whole and not problem: manuscript(writer, name, parts, whole, original, digest, when)
    elif problem:
        place = c.ROOT / "needs-sorting" / f"{item}.json"
        if text: c.write_new(place.with_suffix(".md"), text)          # so it can be sorted in the app
        c.write_new(place, json.dumps({"id": item, "writer": writer, "name": name, "reason": problem, "original": original, "received": f"{when:%Y-%m-%dT%H:%M:%SZ}", "sortable": bool(text)}, ensure_ascii=False, indent=1))
    else:
        kind, part, title = named
        meta = {"id": item, "writer": writer, "name": name, "type": kind, "part": part, "title": title, "received": f"{when:%Y-%m-%dT%H:%M:%SZ}",
                "original": original, "target": str(c.target(*named)), "sha256": c.sha(text)}
        part_dir = c.ROOT / "review" / f".{item}"; part_dir.mkdir(exist_ok=True)
        (part_dir / "text.md").write_text(text); (part_dir / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1))
        os.rename(part_dir, c.ROOT / "review" / item)
    now = os.lstat(source)
    if (now.st_ino, now.st_size, now.st_mtime_ns) == (before.st_ino, before.st_size, before.st_mtime_ns): os.unlink(source)
    print(f"{writer}: {json.dumps(name)[:120]} -> {'needs sorting: ' + problem if problem else f'review, {len(parts)} chapters' if whole else 'review'}", flush=True)


def main(writer):
    if writer not in c.refresh().writing: return 2
    folder = c.ROOT / writer / "submit"; state = Path(os.environ.get("STATE_DIRECTORY", "/tmp")); bad = state / f"failed-{writer}.json"
    try: failed = json.loads(bad.read_text())
    except (OSError, ValueError): failed = {}
    seen = {}
    for entry in sorted(os.scandir(folder), key=lambda e: e.name):
        info = entry.stat(follow_symlinks=False); mark = [info.st_ino, info.st_size, info.st_mtime_ns]
        if entry.name.startswith(".") or Path(entry.name).suffix.lower() in c.AUDIO or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1: continue
        if time.time() - max(info.st_mtime, info.st_ctime) < SETTLE: continue
        if failed.get(entry.name) == mark: seen[entry.name] = mark; continue
        work = Path(os.environ.get("TMPDIR", "/tmp")) / f"work-{os.getpid()}"; work.mkdir(mode=0o700)
        try: handle(writer, entry.name, work)
        except Exception as e:                       # one bad file must not stop the rest
            seen[entry.name] = mark; print(f"{writer}: {json.dumps(entry.name)[:120]} left in place, {type(e).__name__}: {str(e)[:150]}", flush=True)
        finally: shutil.rmtree(work, ignore_errors=True)
    fresh = bad.with_suffix(".new"); fresh.write_text(json.dumps(seen)); fresh.replace(bad)
    return 0


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--docx":
        sys.stdout.reconfigure(encoding="utf-8"); print(docx_text(sys.argv[2])); sys.exit(0)
    os.umask(0o007); sys.exit(main(sys.argv[1] if len(sys.argv) == 2 else ""))
