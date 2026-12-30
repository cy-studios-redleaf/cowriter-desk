#!/usr/bin/env python3
"""Cowriter Desk editor: the only code that may change novels/.

  editor.py serve    answer the app, watch the drop folder, and file work that has every approval it needs
  editor.py import   add ideas from a JSON list on standard input; nobody has approved them yet
  editor.py change BATCH     correct waiting ideas from a JSON list, keeping the earlier version
  editor.py withdraw BATCH   take back one import, except what a writer has already approved or edited
  editor.py commit   save changed files to the Git history (timer)"""
import contextlib, datetime as dt, difflib, fcntl, grp, hashlib, json, os, pwd, re, shutil, socket, subprocess, sys, time
from pathlib import Path
import common as c

STATE = Path(os.environ.get("REWIND_STATE", "/var/lib/rewind")); SECRET = Path(os.environ.get("REWIND_APPROVER", "/etc/rewind/approver.hash"))
SKIP = "*" + "\n*".join((*c.AUDIO, ".part", ".tmp")) + "\n"


@contextlib.contextmanager
def lock():
    with open(STATE / "lock", "w") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX); yield


def git(repo, *args, author=None):
    author = author or c.OWNER
    tree = c.ROOT / repo if repo == "novels" else STATE / "tree" / repo
    env = {"PATH": "/usr/bin:/bin", "HOME": "/nonexistent", "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null", "LC_ALL": "C.UTF-8",
           "GIT_AUTHOR_NAME": c.WRITERS[author], "GIT_AUTHOR_EMAIL": f"{author}@rewind.invalid",
           "GIT_COMMITTER_NAME": c.WRITERS[c.OWNER], "GIT_COMMITTER_EMAIL": f"{c.OWNER}@rewind.invalid"}
    base = ["git", "-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false", "-c", "safe.directory=*", "-c", "commit.gpgsign=false", "-c", "core.quotepath=false"]
    folder = STATE / "git" / f"{repo}.git"
    if not (folder / "HEAD").exists():
        folder.parent.mkdir(exist_ok=True)
        subprocess.run([*base, "init", "-q", "--bare", "-b", "main", str(folder)], env=env, check=True)
        subprocess.run([*base, f"--git-dir={folder}", "config", "core.bare", "false"], env=env, check=True)
        (folder / "info").mkdir(exist_ok=True); (folder / "info" / "exclude").write_text(SKIP)
    done = subprocess.run([*base, f"--git-dir={folder}", f"--work-tree={tree}", *args], env=env, cwd=tree, capture_output=True, text=True, timeout=120)
    if done.returncode: raise RuntimeError(f"git {args[0]}: {done.stderr.strip()[-200:]}")
    return done.stdout.strip()


def snapshot(repo):
    """Copy a writer's ordinary text files. Git never looks inside a folder a writer controls,
    because a planted .git folder there could make it run commands."""
    tree = STATE / "tree" / repo; shutil.rmtree(tree, ignore_errors=True); tree.mkdir(parents=True); count = 0
    for area in ("drafts", "transcripts", "feedback"):
        base = c.ROOT / repo / area
        if not base.is_dir() or base.is_symlink(): continue
        for folder, dirs, names in os.walk(base):
            dirs[:] = [d for d in dirs if not d.startswith(".")]
            for name in names:
                if name.startswith(".") or not name.lower().endswith((*c.DOCS, ".json")): continue
                relative = (Path(folder) / name).relative_to(base)
                try:
                    with c.open_beneath(base, str(relative)) as h: data = h.read(c.MAX_DOC + 1)
                except OSError: print(f"{repo}: one file in {area} could not be saved to the history", flush=True); continue
                count += 1
                if len(data) > c.MAX_DOC or count > 20000: print(f"{repo}: a file in {area} is too large for the history", flush=True); continue
                place = tree / area / relative; place.parent.mkdir(parents=True, exist_ok=True); place.write_bytes(data)


def save_all(repo, message):
    if repo != "novels": snapshot(repo)
    git(repo, "add", "-A")
    if not git(repo, "status", "--porcelain", "--untracked-files=no"): return None
    git(repo, "commit", "-q", "-m", message, author=repo if repo in c.WRITERS else None)
    return git(repo, "rev-parse", "HEAD")


def record(**what):
    with open(STATE / "decisions.log", "a") as out:
        out.write(json.dumps({"time": f"{dt.datetime.now(dt.timezone.utc):%Y-%m-%dT%H:%M:%SZ}", **what}, ensure_ascii=False) + "\n"); out.flush(); os.fsync(out.fileno())


class Guard:
    """Slows down guessing. Only affects the approval password."""
    fails, until = 0, 0.0
    @classmethod
    def check(cls, password):
        from argon2 import PasswordHasher
        from argon2.exceptions import Argon2Error, InvalidHashError
        if time.monotonic() < cls.until: raise PermissionError("Too many tries. Please wait a few minutes.")
        try: PasswordHasher().verify(SECRET.read_text().strip(), str(password)[:1000])
        except FileNotFoundError: raise PermissionError("The approval password is not set yet.")
        except (Argon2Error, InvalidHashError):
            cls.fails += 1
            if cls.fails >= 5: cls.until = time.monotonic() + min(900, 30 * 2 ** (cls.fails - 5))
            raise PermissionError("That approval password is not right.")
        cls.fails = 0


WAIT = int(os.environ.get("REWIND_WAIT", "120")); short = lambda w: c.P.short.get(w, "Cowriter Desk")
now = lambda: f"{dt.datetime.now(dt.timezone.utc):%Y-%m-%dT%H:%M:%SZ}"


def write(path, text):
    path = Path(path); fresh = path.with_name(f".{path.name}.part"); fresh.write_text(text); os.replace(fresh, path)


# --- one item waiting for approval. Its approvals live in STATE, where only this program can write. ---

def load(item):
    if not re.fullmatch(c.ITEM, str(item or "")): raise ValueError("bad request")
    folder = c.ROOT / "review" / item
    if folder.is_symlink() or not folder.is_dir(): raise ValueError("This was already decided.")
    meta = json.loads(c.read_text(folder, "meta.json")); text = c.read_text(folder, "text.md"); place = STATE / "status" / f"{item}.json"
    if meta.get("writer") not in c.WRITERS or meta.get("type") not in c.TYPES or meta.get("part") not in c.PARTS or not meta.get("title") or c.slug(meta["title"]) != meta["title"]: raise ValueError("bad item")
    # The account that opens the other writers' documents may never speak for the owner.
    with contextlib.suppress(KeyError):
        if folder.stat().st_uid == pwd.getpwnam("rewind-intake").pw_uid and (meta["writer"] == c.OWNER or meta.get("import") or meta.get("undo")): raise ValueError("bad item")
    try: st = json.loads(place.read_text())
    except FileNotFoundError:
        place.parent.mkdir(exist_ok=True); count = STATE / "number"; n = int(count.read_text()) + 1 if count.exists() else 1; write(count, str(n))
        st = {"number": n, "sha256": c.sha(text), "ok": {} if meta.get("import") else {meta["writer"]: now()}, "due": None, "edited": [], "log": [{"time": meta.get("received"), "who": meta["writer"], "what": "added"}]}
        write(place, json.dumps(st, indent=1))
        if not meta.get("import"): receipt(meta["writer"], f"R-{n:04d}-received-{meta['title']}", f"# Received: {meta['type']}, {meta['title']}\n\n**Number:** R-{n:04d}\n**Received:** {meta.get('received')} (UTC)\n**Next:** {asked(meta, st['ok'])}\n")
    if st["sha256"] != c.sha(text): raise ValueError("This item was changed outside the app, so it can't be approved.")
    return folder, meta, text, st, place


def names(ws, word="and"):
    ws = [short(w) for w in ws]; return ws[0] if len(ws) == 1 else f"{', '.join(ws[:-1])} {word} {ws[-1]}"


def asked(meta, ok):
    """One sentence on who has to read it next."""
    w = c.P.waiting(meta, ok); said = [f"{names(w['all'])} must approve it."] if w["all"] else []
    if w["need"]: said.append((f"{w['need']} of these must approve it: " if w["need"] > 1 else "One of these must approve it: " if len(w["any"]) > 1 else "") + (names(w["any"]) + "." if len(w["any"]) > 1 else f"{names(w['any'])} must approve it."))
    return " ".join([*said, "Then it joins the story."])


def visible(user, meta, st): return not meta.get("import") or user == meta["writer"] or meta["writer"] in st["ok"]      # collected ideas go to their own writer first


def receipt(user, name, body):
    folder = c.ROOT / user / "feedback"
    with contextlib.suppress(FileExistsError): c.write_new(folder / f"{dt.datetime.now(dt.timezone.utc):%Y%m%d-%H%M%S}-{name[:120]}.md", body)


def note(st, who, what): st["log"].append({"time": now(), "who": who, "what": what})


def act(user, ask, dropped=False):
    if user not in c.P.active: raise PermissionError("Please sign in.")
    folder, meta, text, st, place = load(ask.get("id")); action, words = ask.get("action"), str(ask.get("note") or "")[:5000]
    if not visible(user, meta, st): raise ValueError("This was already decided.")
    if not c.P.may(user, meta): raise PermissionError("You can read this, but someone else is in charge of approving it.")
    if action == "approve":
        if not dropped and ask.get("sha256") != st["sha256"]: raise ValueError("This changed after you opened it. Please read it again.")
        # The owner's approval of someone else's work needs a second password in the app. Dropping it on the desktop does not.
        if user == c.OWNER and meta["writer"] != user and not dropped: Guard.check(ask.get("password", ""))
        edited = ask.get("text"); final = text if edited is None else c.tidy(edited)
        if len(final.encode()) > c.MAX_TEXT or len(final) < 2: raise ValueError("There is no text, or it is too long.")
        if final != text:
            if meta.get("undo"): raise ValueError("An undo can't be edited.")
            write(folder / f"text.{len(st['edited']) + 1}.md", text); write(folder / "text.md", final)
            st["edited"].append({"who": user, "time": now()}); st["sha256"] = c.sha(final); st["ok"] = {}; note(st, user, "edited; the new text needs every approval again")
        st["ok"][user] = now(); st["due"] = time.time() + WAIT if c.P.ready(meta, st["ok"]) else None; note(st, user, "approved")
        if dropped: st["drop"] = dropped
    elif action == "cancel":
        if user not in st["ok"] and not st["due"]: raise ValueError("You have not approved this.")
        st["ok"].pop(user, None); st["due"] = None; st.pop("drop", None); note(st, user, "pulled back")
    elif action in ("return", "reject"):
        if action == "return" and not words.strip(): raise ValueError("Please add a note.")
        if action == "return" and (user == meta["writer"]): raise ValueError("This is your own work. Withdraw it instead.")
        finish(folder, meta, text, st, place, action, user, words); return {"number": st["number"]}
    else: raise ValueError("bad request")
    write(place, json.dumps(st, indent=1)); record(action=action, by=user, id=ask["id"], number=st["number"], sha256=st["sha256"], dropped=bool(dropped))
    return {"number": st["number"], "due": st["due"], "ok": sorted(st["ok"]), "next": None if st["due"] else asked(meta, st["ok"])}


def finish(folder, meta, text, st, place, action, user=None, words="", commit=None):
    done = c.ROOT / "review" / ".decided"; done.mkdir(exist_ok=True); write(folder / "status.json", json.dumps({**st, "decision": action, "by": user, "note": words, "commit": commit}, indent=1))
    os.rename(folder, done / folder.name); place.unlink(missing_ok=True); record(action=action, by=user, id=folder.name, number=st["number"], sha256=st["sha256"], commit=commit, edited=st["edited"], ok=st["ok"])
    word = {"filed": "Approved, and now in the story", "return": f"Sent back by {short(user)}", "reject": f"Not used ({short(user)})"}[action]
    body = f"# {meta['type']}: {meta.get('heading') or meta['title']}\n\n**Decision:** {word}\n**Number:** R-{st['number']:04d}\n**Written by:** {c.WRITERS[meta['writer']]}\n"
    for who, when in st["ok"].items(): body += f"**Approved by {short(who)}:** {when} (UTC)\n"
    if st["edited"]: body += "**Edited by:** " + ", ".join(sorted({short(e["who"]) for e in st["edited"]})) + "\n"
    if words: body += f"\n## Note from {short(user)}\n\n{words}\n"
    if action == "filed" and st["edited"]: body += f"\n## The version that went into the story\n\n{text}"
    for w in ([] if meta.get("import") else sorted({meta["writer"], *st["ok"]}) if action == "filed" else [meta["writer"]]): receipt(w, f"R-{st['number']:04d}-{action}-{meta['title']}", body)


# --- filing ---

def page(rec):
    """The readable page is always made from the JSON record, so the two can't disagree."""
    out = [f"# {rec['name']}", "", f"*{rec['category']}. This page is made from {rec['id']}.json. To change it, use Correct or Add in the app.*", ""]
    for e in rec["entries"]:
        if e["status"] != "approved": continue
        out += [f"## {e['heading']}" if e.get("heading") else f"## {e['id']}", "", e["text"].strip(), ""]
        out += [f"*{e['id']}, by {c.WRITERS[e['author']]}, {e['created'][:10]}" + (f", building on {', '.join(e['builds_on'])}" if e["builds_on"] else "") + (f". First suggested by {e['origin']}" if e.get("origin") else "") + ".*", ""]
    old = [e for e in rec["entries"] if e["status"] != "approved"]
    if old: out += ["## Replaced", ""] + [f"- {e['id']} was replaced by {e['replaced_by']}" for e in old] + [""]
    return "\n".join(out)


def put(meta, text, st):
    """File one approved item and make exactly one commit."""
    base = c.ROOT / "novels"; save_all("novels", "Edits made directly in the folder"); number = f"R-{st['number']:04d}"
    if meta.get("undo"):
        try: git("novels", "revert", "--no-edit", meta["undo"])
        except RuntimeError:
            with contextlib.suppress(RuntimeError): git("novels", "revert", "--abort")
            raise ValueError("Later changes overlap this one, so it can't be undone automatically.")
        return git("novels", "rev-parse", "HEAD")
    place = base / c.target(meta["type"], meta["part"], meta["title"])
    if any(p.is_symlink() for p in (place, *place.parents)): raise PermissionError("link in the way")
    place.parent.mkdir(parents=True, exist_ok=True); paths = [place]
    if meta["type"] in c.ATLAS:
        try: rec = json.loads(place.read_text())
        except FileNotFoundError: rec = {"id": meta["title"], "name": meta.get("name_shown") or meta["title"].replace("-", " ").capitalize(), "category": c.ATLAS[meta["type"]], "aliases": [], "entries": []}
        rec["aliases"] = sorted({*rec["aliases"], *meta.get("aliases", [])})
        have = {e["id"]: e for e in rec["entries"]}; builds = [b for b in meta.get("builds_on", []) if re.fullmatch(r"R-\d{4,}", b)]
        rec["entries"].append({"id": number, "heading": meta.get("heading"), "text": text.strip(), "part": meta["part"], "author": meta["writer"], "created": meta["received"], "origin": meta.get("origin"),
            "source": meta.get("original") or meta.get("source"), "builds_on": builds, "edited": st["edited"], "approved": st["ok"], "filed": now(), "sorted": meta.get("sorted") or {"by": "file name"}, "checked_by": meta.get("checked_by"), "status": "approved"})
        if meta.get("replaces") in have: have[meta["replaces"]].update(status="replaced", replaced_by=number)
        write(place, json.dumps(rec, ensure_ascii=False, indent=1) + "\n"); shown = place.with_suffix(".md"); write(shown, page(rec)); paths.append(shown)
    else: write(place, text)
    git("novels", "add", "--", *[str(p.relative_to(base)) for p in paths])
    if git("novels", "status", "--porcelain", "--untracked-files=no"):
        names = "\n".join(f"Approved by: {c.WRITERS[w]}, {t}" for w, t in st["ok"].items()); by = "".join(f"\nEdited by: {c.WRITERS[w]}" for w in sorted({e["who"] for e in st["edited"]}))
        git("novels", "commit", "-q", "-m", f"{meta['type']}: {meta.get('heading') or meta['title']} ({short(meta['writer'])}, {number})\n\n{names}{by}\nReview: {meta['id']}", author=meta["writer"])
    return git("novels", "rev-parse", "HEAD")


def items():
    for e in sorted(os.scandir(c.ROOT / "review"), key=lambda e: e.name):
        if e.is_dir(follow_symlinks=False) and re.fullmatch(c.ITEM, e.name):
            try: yield load(e.name)
            except (OSError, ValueError) as x: Bad.say(e.name, x)


class Bad:
    said = set()
    @classmethod
    def say(cls, name, x):
        if name not in cls.said: cls.said.add(name); print(f"problem with {name}: {type(x).__name__}: {str(x)[:150]}", flush=True)


def shown_name(meta, st): return f"R-{st['number']:04d} {meta['type']} {(meta.get('heading') or meta['title'])}"[:110].replace("/", "-").replace("\n", " ").strip(" .") + ".md"


def tick():
    """Every few seconds: number new items, read the drop folder, file what is due."""
    with lock():
        c.refresh(); DESK = c.ROOT / c.OWNER / "desk"; collect(); rows = list(items()); byn = {st["number"]: (f, m, t, st, p) for f, m, t, st, p in rows}; desk = DESK.is_dir() and not DESK.is_symlink()
        if desk:
            seen = set()
            for e in os.scandir(DESK / "approve"):
                got = re.match(r"R-(\d{4,})\b", e.name)
                if not got or not e.is_file(follow_symlinks=False) or int(got[1]) not in byn: continue
                f, m, t, st, p = byn[int(got[1])]; seen.add(st["number"]); info = e.stat(follow_symlinks=False)
                if time.time() - max(info.st_mtime, info.st_ctime) < 3 and WAIT: continue
                mark = hashlib.sha256(f"{e.name}{info.st_ino}{info.st_mtime_ns}".encode()).hexdigest()[:16]
                if st.get("dropmark") == mark: continue                      # each dropped version counts once
                try: text = c.tidy(c.read_text(DESK / "approve", e.name)); out = act(c.OWNER, {"id": f.name, "action": "approve", "text": text}, dropped=e.name)
                except (OSError, ValueError) as x: Bad.say(f.name + mark, x); continue
                st2 = json.loads(p.read_text()); st2["dropmark"] = mark; write(p, json.dumps(st2, indent=1))
            for f, m, t, st, p in rows:                                      # dragged out again: that is the pull-back
                if st.get("drop") and st["number"] not in seen and p.exists():
                    act(c.OWNER, {"id": f.name, "action": "cancel"}); st2 = json.loads(p.read_text()); st2.pop("dropmark", None); write(p, json.dumps(st2, indent=1))
        for f, m, t, st, p in list(items()):
            if st["due"] and not c.P.ready(m, st["ok"]): st["due"] = None; note(st, "rewind", "the rules or roles changed, so another approval is needed"); write(p, json.dumps(st, indent=1)); continue
            if st["due"] and st["due"] <= time.time():
                try: commit = put(m, t, st)
                except Exception as x:
                    st["due"] = None; st["ok"] = {}; note(st, "rewind", f"could not be filed: {str(x)[:150]}"); write(p, json.dumps(st, indent=1)); print(f"not filed: {type(x).__name__}: {str(x)[:150]}", flush=True); continue
                finish(f, m, t, st, p, "filed", commit=commit)
                if desk and st.get("drop"):
                    with contextlib.suppress(OSError): os.replace(DESK / "approve" / st["drop"], DESK / "done" / st["drop"])
        if desk:
            want = {shown_name(m, st): t for f, m, t, st, p in items() if c.OWNER not in st["ok"] and c.P.may(c.OWNER, m)}
            for e in os.scandir(DESK / "waiting"):
                if e.is_file(follow_symlinks=False) and e.name not in want: os.unlink(e.path)
            for name, text in want.items():
                q = DESK / "waiting" / name
                if not q.exists() or q.read_text() != text: write(q, text); os.chmod(q, 0o440)
        for e in os.scandir(c.ROOT / "needs-sorting"):
            told = STATE / "status" / f"sorting-{e.name}"
            if e.name.endswith(".json") and not e.name.startswith(".") and not told.exists():
                d = json.loads(Path(e.path).read_text()); told.parent.mkdir(exist_ok=True); told.write_text("")
                receipt(d["writer"], f"needs-sorting-{c.slug(Path(d['name']).stem) or 'file'}", f"# Not filed yet: {json.dumps(d['name'], ensure_ascii=False)}\n\n**Why:** {d['reason']}\n\n" + ("Open the Review page in the app to choose its type, part and title.\n" if d.get("sortable") else "Please send it again as .md, .txt, .docx or .pdf. Your original is kept.\n"))


# --- requests from the app ---

def similar(text, title, skip=None):
    """Plain word overlap with what is already in the story or waiting. A hint, not a verdict."""
    words = lambda s: {w for w in re.findall(r"[^\W\d_]{4,}", s.lower())} - STOP; mine = words(text + " " + title); out = []
    if len(mine) < 3: return out
    pool = [("in the story", str(p.relative_to(c.ROOT / "novels")), e.get("heading") or r["name"], e["text"], e["id"]) for p in (c.ROOT / "novels" / "atlas").rglob("*.json") if not p.is_symlink() for r in [json.loads(p.read_text())] for e in r["entries"] if e["status"] == "approved"]
    for where, path, head, body, number in pool:
        theirs = words(body + " " + head); both = mine & theirs
        if theirs and len(both) >= 3 and (score := len(both) / min(len(mine), len(theirs))) >= .3: out.append({"where": where, "path": path, "heading": head, "number": number, "text": body[:400], "score": round(score, 2)})
    return sorted(out, key=lambda x: -x["score"])[:5]


STOP = set("about after again also been before being both but came could does each even every from have here into just like made make many more most much never only other over same should some still such than that their them then there these they this those through under until very want were what when where which while will with would your story character characters".split())
def brief(user, meta, st): return {"can": c.P.may(user, meta), "wait": c.P.waiting(meta, st["ok"]), **{k: meta.get(k) for k in ("id", "writer", "type", "part", "title", "heading", "received", "origin", "source", "name", "undo", "import", "builds_on", "replaces", "sorted")}, "number": st["number"], "ok": st["ok"], "due": st["due"], "edited": st["edited"], "log": st["log"], "sha256": st["sha256"]}


AIS = ("Claude", "Gemini", "Copilot", "ChatGPT", "another AI")      # each writer uses their own; the record says which one helped
def create(user, d, **extra):
    kind, part, title, text = d.get("type"), d.get("part"), c.slug(d.get("title") or ""), c.tidy(d.get("text") or "")
    if user not in c.WRITERS or kind not in c.TYPES or part not in c.PARTS or not title: raise ValueError("Please choose a type, a part and a title.")
    if len(text) < 2 or len(text.encode()) > c.MAX_TEXT: raise ValueError("There is no text, or it is too long.")
    item = f"{dt.datetime.now(dt.timezone.utc):%Y%m%d-%H%M%S}-{c.sha(json.dumps([title, text, time.time_ns()]))[:8]}"
    meta = {"id": item, "writer": user, "name": f"{kind}_{part}_{title}", "type": kind, "part": part, "title": title, "received": now(), "target": str(c.target(kind, part, title)), "sha256": c.sha(text), "sorted": {"by": f"{short(user)}, in the app"}}
    if d.get("heading"): meta["heading"] = " ".join(str(d["heading"]).split())[:100]
    if d.get("origin") in AIS: meta["origin"] = d["origin"]
    meta["builds_on"] = [b for b in d.get("builds_on") or [] if re.fullmatch(r"R-\d{4,}", str(b))][:20]
    if re.fullmatch(r"R-\d{4,}", str(d.get("replaces") or "")): meta["replaces"] = d["replaces"]
    meta.update(extra); part_dir = c.ROOT / "review" / f".{item}"; part_dir.mkdir(); (part_dir / "text.md").write_text(text); (part_dir / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1))
    os.rename(part_dir, c.ROOT / "review" / item); return item


def answer(ask):
    user, action = ask.get("user"), ask.get("action"); c.refresh()
    if user not in c.P.active: raise PermissionError("Please sign in.")
    if action == "history": return history()
    with lock():
        if action == "list":
            sort = []
            for e in sorted(os.scandir(c.ROOT / "needs-sorting"), key=lambda e: e.name):
                if e.name.endswith(".json") and not e.name.startswith("."):
                    d = json.loads(Path(e.path).read_text())
                    if d["writer"] == user: sort.append({**d, "id": e.name[:-5]})
            return {"items": [{**brief(user, m, st), "short_text": t if len(t) <= 600 else None} for f, m, t, st, p in items() if visible(user, m, st)], "sorting": sort}      # short ones whole, so they can be read in the list
        if action == "item":
            f, m, t, st, p = load(ask.get("id"))
            if not visible(user, m, st): raise ValueError("This was already decided.")
            return {"meta": brief(user, m, st), "text": t, "similar": [] if m.get("undo") else similar(t, m["title"])}
        if user not in c.P.writing: raise PermissionError("You can read this project, but not change it.")
        if action == "people": return assign(user, ask)
        if action == "add": return {"id": create(user, ask)}
        if action == "split": return split(user, ask)
        if action == "found": return found(user, ask)
        if action == "sort":
            if not re.fullmatch(c.ITEM, str(ask.get("id"))): raise ValueError("bad request")
            place = c.ROOT / "needs-sorting" / f"{ask['id']}.json"; d = json.loads(place.read_text())
            if d["writer"] != user: raise ValueError("This was already decided.")
            if ask.get("skip"): new = None
            else: new = create(user, {**{k: ask.get(k) for k in ("type", "part", "title")}, "text": c.read_text(place.parent, f"{ask['id']}.md")}, original=d["original"], received=d.get("received") or now())
            done = place.parent / ".sorted"; done.mkdir(exist_ok=True)
            for q in (place, place.with_suffix(".md")):
                if q.exists(): os.replace(q, done / q.name)
            return {"id": new}
        if action == "undo":
            commit = str(ask.get("commit") or "")
            if not re.fullmatch(r"[0-9a-f]{40}", commit): raise ValueError("bad commit")
            what = git("novels", "log", "-1", "--format=%s", commit); return {"id": create(user, {"type": "note", "part": "series", "title": f"undo-{commit[:8]}", "heading": f"Undo: {what}"[:100], "text": f"Take this change out of the story again:\n\n{what}\n\nThe history keeps it."}, undo=commit)}
        return act(user, ask)


def assign(user, ask):
    """The owner gives out roles. Adding people and passwords stays on the computer itself (people.py)."""
    if user != c.OWNER: raise PermissionError("Only the owner can change roles.")
    Guard.check(ask.get("password", "")); new = json.loads(json.dumps(c.P.raw)); asked_for = ask.get("people")
    if not isinstance(asked_for, dict) or set(asked_for) - set(new["people"]): raise ValueError("bad request")
    for w, d in asked_for.items():
        role = d.get("role")
        if (w == user) != (role == "owner"): raise ValueError("The owner can't be changed in the app.")
        new["people"][w]["role"] = role
        for k in ("parts", "types"):
            new["people"][w].pop(k, None)
            if role == "lead" and d.get(k): new["people"][w][k] = [str(x) for x in d[k]]
    new["approvals"], new["approvals_needed"] = ask.get("approvals"), ask.get("approvals_needed"); c.Project(new); save_project(new)
    record(action="people", by=user, roles={w: p["role"] for w, p in new["people"].items()}, approvals=new["approvals"], needed=new["approvals_needed"]); return {"saved": True}


def save_project(new):
    c.PROJECT.parent.mkdir(parents=True, exist_ok=True); write(c.PROJECT, json.dumps(new, ensure_ascii=False, indent=1) + "\n"); os.chmod(c.PROJECT, 0o644); c.refresh()


def split(user, ask):
    """Ask the Librarian to break one text into ideas. The text itself stays where it is."""
    item = str(ask.get("id") or "")
    if not re.fullmatch(c.ITEM, item): raise ValueError("bad request")
    if ask.get("sorting"):
        d = json.loads((c.ROOT / "needs-sorting" / f"{item}.json").read_text()); text = c.read_text(c.ROOT / "needs-sorting", f"{item}.md")
        if d["writer"] != user: raise ValueError("This was already decided.")
        job = {"writer": user, "part": "series", "source": d["name"], "received": d.get("received")}
    else:
        f, m, text, st, p = load(item)
        if m["writer"] != user: raise ValueError("Only the writer of this text can break it into ideas.")
        job = {"writer": user, "part": m["part"], "source": f"R-{st['number']:04d} {m['name']}", "received": m["received"]}; note(st, user, "asked the Librarian to break it into ideas"); write(p, json.dumps(st, indent=1))
    keep = STATE / "librarian"; keep.mkdir(exist_ok=True)
    if (keep / f"{item}.json").exists(): raise ValueError("The Librarian already has this one.")
    write(keep / f"{item}.json", json.dumps({**job, "text": text}, ensure_ascii=False)); write(LIB / "in" / f"{item}.json", json.dumps({"text": text}, ensure_ascii=False)); return {"id": item}


def found(user, ask):
    """Story facts the local model found in a writer's own text. Each is a quote of the writer's words, and waits like an import:
    nobody has approved it yet, its writer sees it first, and a name already in the Story Atlas, or one of its aliases, adds to that record."""
    rows, part = ask.get("rows"), ask.get("part")
    if part not in c.PARTS or not isinstance(rows, list) or len(rows) > 60: raise ValueError("bad request")
    flat = lambda s: " ".join(str(s).split()).lower(); known = {}; ids = []; kinds = {v: k for k, v in c.ATLAS.items()}
    seen = {(m["type"], m["title"], flat(t)) for f, m, t, st, p in items() if m.get("import")}
    for q in sorted((c.ROOT / "novels" / "atlas").glob("*/*/*.json")):
        if q.is_symlink(): continue
        rec = json.loads(q.read_text())
        rid = rec.get("id") or q.stem
        for n in (rec.get("name") or rid, *rec.get("aliases", [])): known.setdefault((q.parent.parent.name, c.slug(n)), (rid, rec.get("name") or rid))
        seen |= {(kinds.get(q.parent.parent.name), rid, flat(e.get("text", ""))) for e in rec.get("entries", []) if isinstance(e, dict)}
    for r in rows:
        kind, title = r.get("type"), c.slug(r.get("title") or "")
        if kind not in c.ATLAS or not title: continue
        same = known.get((c.ATLAS[kind], title)); near = [] if same else sorted({v[0] for (f, n), v in known.items() if f == c.ATLAS[kind] and difflib.SequenceMatcher(None, n, title).ratio() > .82})[:2]
        key = (kind, same[0] if same else title, flat(r.get("text", "")))
        if key in seen: continue
        seen.add(key); why = [f"\u201c{r['title']}\u201d is {same[1]} in the Story Atlas"] if same and same[0] != title else []
        ids.append(create(user, {"type": kind, "part": part, "title": key[1], "text": r.get("text"), "heading": r.get("heading") or r.get("title")}, **{"import": True, "source": str(ask.get("source") or "")[:200], "received": now(), "name_shown": " ".join(str(r["title"]).split())[:80],
               "sorted": {"by": f"the local model ({str(ask.get('model') or 'unknown')[:60]})", "why": "; ".join(why + [f"may be the same as {n}" for n in near])}}))
    return {"ids": ids}


LIB = Path(os.environ.get("REWIND_LIBRARIAN", "/var/lib/rewind-librarian"))
def collect():
    """Turn the Librarian's labels into ideas for approval. Only exact words from the source are accepted."""
    if not (LIB / "out").is_dir(): return
    flat = lambda s: " ".join(s.split())
    for p in (LIB / "out").glob("*.json"):
        keep = STATE / "librarian" / p.name
        if not re.fullmatch(c.ITEM, p.stem) or p.is_symlink() or not keep.exists(): p.unlink(); continue
        job = json.loads(keep.read_text()); out = json.loads(p.read_text()); whole = flat(job["text"]); made = 0
        known = {q.stem for q in (c.ROOT / "novels" / "atlas").rglob("*.json")}
        for x in out.get("pieces", [])[:500]:
            title = c.slug(x["subject"]); near = [k for k in known if k != title and difflib.SequenceMatcher(None, k, title).ratio() > .82]
            if not title or x["type"] not in c.ATLAS or flat(x["text"]) not in whole: continue
            create(job["writer"], {"type": x["type"], "part": job["part"], "title": title, "text": x["text"], "heading": x["subject"]}, **{"import": True, "source": job["source"], "received": job.get("received") or now(), "sorted": {"by": f"the Librarian ({str(out.get('version'))[:80]})", "why": "; ".join(["this clashes with something else in the same text"] * bool(x.get("clash")) + [f"may be the same as {n}" for n in near[:2]])}}); made += 1
        left = "\n".join(f"- {flat(str(l))}" for l in out.get("left", [])[:400])
        receipt(job["writer"], f"broken-into-ideas-{c.slug(job['source'])[:50]}", f"# Broken into ideas: {job['source']}\n\n" + (f"**Problem:** {out['error']}\n" if out.get("error") else f"**Ideas waiting for approval:** {made}\n\nThe Librarian can miss things. These sentences were left out:\n\n{left or '- none'}\n")); p.unlink(); keep.unlink()


def bring_in(rows):
    with lock():
        for r in rows:
            create(r["writer"], r, **{"import": True, "origin": r.get("origin"), "source": r.get("source"), "sorted": {"by": r.get("sorted_by", "Claude"), "why": r.get("why", "")}, "received": r.get("created") or now(), "name_shown": r.get("record_name"), **{k: r[k] for k in ("batch", "aliases") if r.get(k)}})
    print(len(rows), "ideas are waiting for approval")


def change(batch, rows):
    """Correct waiting ideas that nobody has approved or edited yet. The earlier version is kept, and withdraw() puts it back."""
    with lock():
        plan = []
        for r in rows:                                        # check everything first: all or nothing
            f, m, t, st, p = load(r["id"])
            if not m.get("import") or st["ok"] or st["edited"] or st["due"] or st["sha256"] != r["was"] or (f / "before.json").exists(): raise SystemExit(f"R-{st['number']:04d} has changed. Nothing was done.")
            plan.append((f, m, t, st, p, {**m, **{k: r[k] for k in ("heading", "title", "name_shown", "aliases") if r.get(k)}}, c.tidy(r["text"])))
        for f, m, t, st, p, new, text in plan:
            new.update(name=f"{m['type']}_{m['part']}_{new['title']}", target=str(c.target(m["type"], m["part"], new["title"])), sha256=c.sha(text))
            write(f / "before.json", json.dumps({"batch": batch, "meta": m, "text": t, "after": c.sha(text)}, ensure_ascii=False, indent=1)); swap(f, new, text, st, p, f"names changed ({batch})")
    print(len(rows), "waiting ideas corrected")


def swap(f, meta, text, st, p, what):
    st["sha256"] = c.sha(text); note(st, "rewind", what); write(f / "text.md", text); write(f / "meta.json", json.dumps(meta, ensure_ascii=False, indent=1)); write(p, json.dumps(st, indent=1))


def withdraw(batch):
    """Take one import back in one step. Anything a writer has approved or edited stays, and nothing is erased: items move to review/.decided."""
    gone = back = kept = 0
    with lock():
        for f, m, t, st, p in list(items()):
            old = json.loads((f / "before.json").read_text()) if (f / "before.json").exists() else {}
            if not batch or batch not in (m.get("batch"), old.get("batch")): continue
            if st["ok"] or st["edited"] or st["due"]: kept += 1
            elif old: swap(f, old["meta"], old["text"], st, p, f"names put back ({batch})"); os.unlink(f / "before.json"); back += 1
            else: finish(f, m, t, st, p, "reject", None, f"The import {batch} was taken back."); gone += 1
    print(f"{gone} ideas taken back, {back} put back as they were. {kept} kept, because someone had approved or edited them.")


def history():
    rows = []
    if not git("novels", "for-each-ref", "refs/heads"): return {"history": rows}
    for line in git("novels", "log", "-n", "40", "--format=%H%x1f%aI%x1f%an%x1f%s").splitlines():
        h, when, who, what = line.split("\x1f"); rows.append({"commit": h, "when": when, "who": who, "what": what})
    return {"history": rows}


def serve():
    path = os.environ.get("REWIND_SOCKET", "/run/rewind-editor/socket")
    with contextlib.suppress(FileNotFoundError): os.unlink(path)
    with socket.socket(socket.AF_UNIX) as server:
        server.bind(path); os.chmod(path, 0o660)
        if os.environ.get("REWIND_SOCKET_GROUP"): os.chown(path, -1, grp.getgrnam(os.environ["REWIND_SOCKET_GROUP"]).gr_gid)
        server.listen(8); server.settimeout(3); last = 0
        while True:
            if time.monotonic() - last > 3:
                try: tick()
                except Exception as e: Bad.say("tick" + type(e).__name__ + str(e)[:80], e)
                last = time.monotonic()
            try: link, _ = server.accept()
            except TimeoutError: continue
            with link:
                link.settimeout(20)
                try:
                    data = b""
                    while not data.endswith(b"\n"):
                        block = link.recv(1 << 16)
                        if not block or len(data) > 3 * c.MAX_TEXT: raise ValueError("bad request")
                        data += block
                    ask = json.loads(data)
                    reply = {"done": True, **answer(ask)}
                except (PermissionError, ValueError, FileNotFoundError) as e: reply = {"done": False, "error": str(e)[:200]}
                except Exception as e:
                    print(f"problem: {type(e).__name__}: {str(e)[:200]}", flush=True); reply = {"done": False, "error": "Something went wrong. Nothing was filed."}
                with contextlib.suppress(OSError): link.sendall(json.dumps(reply).encode() + b"\n")


if __name__ == "__main__":
    os.umask(0o007)
    if sys.argv[1:] == ["serve"]: serve()
    elif sys.argv[1:] == ["import"]: bring_in(json.load(sys.stdin))
    elif sys.argv[1:2] == ["change"] and len(sys.argv) == 3: change(sys.argv[2], json.load(sys.stdin))
    elif sys.argv[1:2] == ["withdraw"] and len(sys.argv) == 3: withdraw(sys.argv[2])
    elif sys.argv[1:] == ["commit"]:
        with lock():
            for repo in ("novels", *sorted(c.WRITERS)):
                new = save_all(repo, "Saved automatically"); print(repo, new[:10] if new else "no change", flush=True)
    else: sys.exit(2)
