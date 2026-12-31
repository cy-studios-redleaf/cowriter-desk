import io, json, os, shutil, socket, sqlite3, subprocess, sys, tempfile, threading, time, unittest, zipfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "app"))
T = Path(tempfile.mkdtemp()); R = T / "root"
os.environ.update(REWIND_ROOT=str(R), REWIND_STATE=str(T / "state"), STATE_DIRECTORY=str(T / "state"), REWIND_APPROVER=str(T / "approver"), REWIND_USERS=str(T / "users"),
                  REWIND_SOCKET=str(T / "sock"), REWIND_SETTLE="-9", REWIND_WAIT="0", REWIND_HOST="r.test", REWIND_VOICE_STATE=str(T / "voice-"), REWIND_LIBRARIAN=str(T / "lib"), REWIND_PROJECT=str(T / "none.json"))
from argon2 import PasswordHasher
import common as c, editor, intake, web
H = PasswordHasher(time_cost=1, memory_cost=1024); web.QUOTA = 1 << 30; web.SPARE = 0
S = {"base_url": "https://r.test"}; O = {"Origin": "https://r.test"}


def setUpModule(): threading.Thread(target=editor.serve, daemon=True).start()
def tearDownModule(): shutil.rmtree(T)


class CowriterDesk(unittest.TestCase):
    def setUp(self):
        shutil.rmtree(R, ignore_errors=True); shutil.rmtree(T / "state", ignore_errors=True)
        for d in ("sam/submit", "sam/drafts", "sam/transcripts", "sam/feedback", "alex/submit", "alex/transcripts", "alex/drafts", "alex/feedback", "alex/desk/waiting", "alex/desk/approve", "alex/desk/done", "review", "archive", "needs-sorting", "novels"): (R / d).mkdir(parents=True)
        for w in c.WRITERS:
            shutil.rmtree(T / f"voice-{w}", ignore_errors=True)
            for d in ("queue", "sound"): (T / f"voice-{w}" / d).mkdir(parents=True)
        (T / "state").mkdir(); (T / "approver").write_text(H.hash("approve-me-please")); (T / "users").write_text(json.dumps({"sam": H.hash("sam-password-1"), "alex": H.hash("alex-password-1")}))
        editor.Guard.fails, editor.Guard.until = 0, 0; web.INDEX.clear(); editor.Bad.said.clear(); web.TRIES.clear()
    def put(self, who, name, data): p = R / who / "submit" / name; p.write_bytes(data if isinstance(data, bytes) else data.encode()); return p
    def run_in(self, who): return intake.main(who)
    def client(self, who):
        k = web.app.test_client(); r = k.post("/api/login", json={"user": who, "password": {"sam": "sam-password-1", "alex": "alex-password-1"}[who]}, headers=O, **S); self.assertEqual(r.status_code, 200); return k
    def novels(self): return sorted(str(p.relative_to(R / "novels")) for p in (R / "novels").rglob("*") if p.is_file())
    def waiting(self): return [p.name for p in (R / "review").iterdir() if not p.name.startswith(".")]
    def say(self, k, action="approve", i=None, **over):
        i = i or self.waiting()[0]; d = k.get(f"/api/review/{i}", **S).json
        return k.post("/api/decide", json={"action": action, "id": i, "sha256": d.get("sha256"), "password": "approve-me-please", **over}, headers=O, **S)
    def both(self): return self.client("sam"), self.client("alex")
    def log(self): return [json.loads(l)["action"] for l in (T / "state/decisions.log").read_text().splitlines()]
    def test_sams_work_needs_alex_and_is_credited(self):
        self.put("sam", "chapter_main_one.md", "# One\nHello"); self.run_in("sam"); r, k = self.both(); editor.tick(); self.assertEqual(self.novels(), [])
        self.assertEqual(self.say(r).status_code, 200); editor.tick(); self.assertEqual(self.novels(), [])                                    # approving your own work twice is still one approval
        self.assertEqual(self.say(k, password="wrong").status_code, 409); self.assertEqual(self.say(k, password=None).status_code, 409); self.assertEqual(self.say(k, sha256="0" * 64).status_code, 409); editor.tick(); self.assertEqual(self.novels(), [])
        i = self.waiting()[0]; self.assertEqual(self.say(k).status_code, 200); editor.tick(); self.assertEqual(self.novels(), ["series/main-story/chapters/one.md"]); self.assertEqual(self.say(k, i=i).status_code, 409)
        body = editor.git("novels", "log", "-1", "--format=%an%n%B"); self.assertTrue(body.startswith("Sam Example")); self.assertEqual(body.count("Approved by:"), 2)
        self.assertEqual(len(list((R / "sam/feedback").iterdir())), 2); self.assertEqual(len([p for p in (R / "archive").rglob("*") if p.is_file()]), 1)
        commit = k.get("/api/history", **S).json["history"][0]["commit"]; self.assertEqual(k.post("/api/decide", json={"action": "undo", "commit": commit}, headers=O, **S).status_code, 200); editor.tick(); self.assertEqual(len(self.novels()), 1)
        self.assertEqual(self.say(r).status_code, 200); editor.tick(); self.assertEqual(self.novels(), []); self.assertEqual(self.log().count("filed"), 2)
    def test_alexs_own_work_needs_sam(self):
        self.put("alex", "chapter_epilogue_end.md", "The end"); self.run_in("alex"); r, k = self.both(); self.say(k); editor.tick(); self.assertEqual(self.novels(), []); self.assertEqual(self.say(r).status_code, 200); editor.tick(); self.assertEqual(self.novels(), ["series/epilogue/chapters/end.md"])
    def test_an_edit_needs_both_again(self):
        self.put("sam", "note_main_x.txt", "old"); self.run_in("sam"); r, k = self.both(); self.assertEqual(self.say(k, text="new text").status_code, 200); editor.tick(); self.assertEqual(self.novels(), [])
        self.assertEqual(self.say(r).status_code, 200); editor.tick(); self.assertEqual((R / "novels/series/main-story/notes/x.md").read_text(), "new text\n"); self.assertIn("Edited by: Alex", editor.git("novels", "log", "-1", "--format=%B"))
    def test_changed_behind_the_scenes_is_refused(self):
        self.put("sam", "note_main_x.md", "text"); self.run_in("sam"); r, k = self.both(); i = self.waiting()[0]; sha = k.get(f"/api/review/{i}", **S).json["sha256"]; (R / "review" / i / "text.md").write_text("swapped")
        self.assertEqual(k.post("/api/decide", json={"action": "approve", "id": i, "sha256": sha, "password": "approve-me-please"}, headers=O, **S).status_code, 409); editor.tick(); self.assertEqual(self.novels(), [])
        for i in ("../../etc", ""): self.assertEqual(k.post("/api/decide", json={"action": "approve", "id": i}, headers=O, **S).status_code, 409)
    def test_pull_back_before_filing(self):
        editor.WAIT = 60
        try:
            self.put("sam", "note_main_x.md", "text"); self.run_in("sam"); r, k = self.both(); self.assertTrue(self.say(k).json["due"]); editor.tick(); self.assertEqual(self.novels(), []); self.assertEqual(self.say(r, "cancel").status_code, 200)
            st = json.loads(next((T / "state/status").glob("2*.json")).read_text()); self.assertEqual((st["due"], list(st["ok"])), (None, ["alex"]))
        finally: editor.WAIT = 0
    def test_desk_is_private_versioned_and_never_the_story(self):
        r, k = self.both(); post = lambda who, path, **d: who.post(f"/api/desk/{path}", json=d, headers=O, **S); i = post(r, "new", part="main", chapter="The Wall", title="Scene 1").json["id"]
        self.assertEqual(web.app.test_client().get("/api/desk", **S).status_code, 401); self.assertEqual(r.post("/api/desk/new", json={"part": "main", "chapter": "x", "title": "x"}, **S).status_code, 403)
        self.assertEqual(k.get("/api/desk", **S).json["scenes"], [])
        for path, d in (("save", {"version": 1, "title": "x", "text": "stolen"}), ("bin", {"binned": True}), ("move", {"up": True})): self.assertEqual(post(k, path, id=i, **d).status_code, 404)
        self.assertEqual(k.get(f"/api/desk/{i}", **S).status_code, 404); self.assertEqual(post(k, "rename", part="main", chapter="The Wall", to="Mine", to_part="main").json["renamed"], 0)
        self.assertEqual(post(r, "save", id=i, version=1, title="Rain", text="It rained on the wall. " * 20).json["version"], 2); self.assertEqual(post(r, "save", id=i, version=1, title="Rain", text="It rained on the wall. " * 20).json, {"id": i, "version": 2})
        other = post(r, "save", id=i, version=1, title="Rain", text="typed on the phone").json; self.assertTrue(other["copy"]); self.assertNotEqual(other["id"], i); self.assertIn("It rained", r.get(f"/api/desk/{i}", **S).json["text"])
        self.assertEqual(post(r, "save", id=i, version=2, title="Rain", text="Short.").json["version"], 3); old = r.get(f"/api/desk/{i}", **S).json["earlier"]; self.assertEqual(len(old), 1)
        self.assertIn("It rained", r.get(f"/api/desk/{i}/earlier/{old[0]['id']}", **S).json["text"]); self.assertEqual(k.get(f"/api/desk/{i}/earlier/{old[0]['id']}", **S).status_code, 404)
        self.assertEqual(post(r, "save", id=i, version=3, title="Rain", text="x" * (web.SCENE + 1)).status_code, 413); self.assertEqual(post(r, "new", part="../x", chapter="a", title="b").status_code, 400); self.assertEqual(post(r, "new", part="main", chapter="...", title="b").status_code, 400)
        ids = lambda: [s["id"] for s in r.get("/api/desk", **S).json["scenes"] if not s["binned"]]; self.assertEqual(ids(), [i, other["id"]]); post(r, "move", id=other["id"], up=True); self.assertEqual(ids(), [other["id"], i])
        post(r, "bin", id=other["id"], binned=True); self.assertEqual(ids(), [i]); post(r, "bin", id=other["id"], binned=False); self.assertEqual(len(ids()), 2); self.assertEqual(self.novels(), []); self.assertEqual(self.waiting(), [])
    def test_desk_chapter_round_trip_needs_both(self):
        r, k = self.both(); send = lambda who, text: who.post("/api/decide", json={"action": "add", "type": "chapter", "part": "main", "title": "The Wall", "heading": "The Wall", "text": text}, headers=O, **S)
        self.assertEqual(send(r, "# The Wall\n\nOne two.\n\n* * *\n\nThree.\n").status_code, 200); editor.tick(); self.assertEqual(self.novels(), []); self.assertEqual(self.say(k).status_code, 200); editor.tick(); path = "series/main-story/chapters/the-wall.md"; self.assertEqual(self.novels(), [path])
        copy = lambda p: k.post("/api/desk/copy", json={"path": p}, headers=O, **S); self.assertEqual(copy(path).status_code, 200); self.assertEqual(copy(path).status_code, 409); rows = k.get("/api/desk", **S).json["scenes"]; self.assertEqual([(s["chapter"], s["words"]) for s in rows], [("The Wall", 2), ("The Wall", 1)])
        for bad in ("../../etc/passwd", "atlas/characters/x/x.md", "series/main-story/chapters/../chapters/the-wall.md", "/etc/passwd", ""): self.assertIn(copy(bad).status_code, (400, 404), bad)
        o = r.get("/api/overview", **S).json; self.assertEqual((o["chapters"], o["words"], o["desk_scenes"]), (1, 5, 0))
    def test_helper_only_answers_the_question_it_was_given(self):
        r, k = self.both(); send = lambda who, path, **d: who.post(f"/api/desk/{path}", json=d, headers=O, **S); (R / "novels/atlas/characters/mara").mkdir(parents=True)
        (R / "novels/atlas/characters/mara/mara.json").write_text(json.dumps({"name": "Mara", "aliases": [], "entries": [{"id": "R-0003", "heading": None, "text": "Mara cannot swim.", "status": "approved", "author": "sam", "created": "2026-12-28T00:00:00Z"}]}))
        i = send(r, "new", part="main", chapter="A", title="1").json["id"]; send(r, "save", id=i, version=1, title="1", text="Mara swam to the bank."); self.assertEqual(send(r, "help", id=i).status_code, 503); self.assertFalse(r.get("/api/desk/helper", **S).json["ready"])
        p = subprocess.Popen([sys.executable, "-I", "-B", str(Path(web.__file__).parent / "helper.py")], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env={**os.environ, "STATE_DIRECTORY": str(T / "state")}); tell = lambda **d: (p.stdin.write(json.dumps(d) + "\n"), p.stdin.flush())
        try:
            tell(alive=True)
            for _ in range(50):
                if r.get("/api/desk/helper", **S).json["ready"]: break
                time.sleep(.1)
            self.assertEqual(json.loads(p.stdout.readline())["kind"], "wake"); tell(id=1, ok=True, answer="ready"); self.assertEqual(send(k, "help", id=i).status_code, 404); self.assertEqual(send(k, "help", review="../../etc").status_code, 404); self.assertEqual([f["number"] for f in send(r, "facts", text="Mara").json["facts"]], ["R-0003"])
            (R / "alex/transcripts/c.md").write_text("---\nx: 1\n---\nsecret"); self.assertEqual(send(r, "help", transcript="../../alex/transcripts/c.md", kind="notes").status_code, 404); self.assertEqual(send(r, "help", transcript="c.md", kind="notes").status_code, 404); self.assertEqual(send(r, "help", id=i, kind="delete").status_code, 400)
            n = send(r, "help", id=i).json["id"]; d = json.loads(p.stdout.readline()); self.assertEqual((d["id"], d["scene"], [f["number"] for f in d["facts"]]), (n, "Mara swam to the bank.", ["R-0003"]))
            tell(id=n + 5, ok=True, answer="wrong one"); tell(id=n, ok=True, answer="<b>R-0003</b>")
            for _ in range(50):
                a = r.get(f"/api/desk/help/{n}", **S).json
                if a["status"] == "done": break
                time.sleep(.1)
            self.assertEqual(a, {"status": "done", "answer": "<b>R-0003</b>"}); self.assertEqual(k.get(f"/api/desk/help/{n}", **S).status_code, 404); self.assertEqual(r.get(f"/api/desk/{i}", **S).json["text"], "Mara swam to the bank."); self.assertEqual(self.novels(), ["atlas/characters/mara/mara.json"])
        finally: p.stdin.close(); p.wait(5); p.stdout.close()
    def test_found_facts_are_the_writers_own_words_and_wait_like_imports(self):
        r, k = self.both(); send = lambda who, path, **d: who.post(f"/api/desk/{path}", json=d, headers=O, **S); (R / "novels/atlas/characters/elias").mkdir(parents=True)
        (R / "novels/atlas/characters/elias/elias.json").write_text(json.dumps({"id": "elias", "name": "Elias", "aliases": ["Uncle Elias"], "entries": []}))
        i = send(r, "new", part="main", chapter="A", title="1").json["id"]; text = "Mara lit the lamp at nine. Uncle Elias rowed the ferry across. Bram owes the ferry company nine years of work."; send(r, "save", id=i, version=1, title="1", text=text)
        db = sqlite3.connect(T / "state/desk.db"); db.execute("INSERT OR REPLACE INTO helper VALUES(1,?)", (time.time(),)); db.commit()
        n = send(r, "help", id=i, kind="facts").json["id"]; q = json.loads(db.execute("SELECT ask FROM help WHERE id=?", (n,)).fetchone()[0]); self.assertEqual((q["scene"], q["names"]), (text, ["Elias (also called Uncle Elias)"]))
        said = json.dumps({"model": "m", "dropped": 1, "facts": [{"type": "character", "subject": "Uncle Elias", "heading": "The ferry", "quote": "Uncle Elias rowed the ferry across."}, {"type": "character", "subject": "Bram", "heading": "Debt", "quote": "Bram owes the ferry company nine years of work."},
                                                                    {"type": "character", "subject": "Mara", "heading": "Flying", "quote": "Mara can fly."}, {"type": "weapon", "subject": "Lamp", "heading": "x", "quote": "Mara lit the lamp at nine."}]})
        done = lambda m: (db.execute("UPDATE help SET status='done', answer=? WHERE id=?", (said, m)), db.commit())
        done(n); a = r.get(f"/api/desk/help/{n}", **S).json; self.assertEqual((a["status"], a["filed"]), ("done", 2)); self.assertIn("3 left out", a["answer"]); self.assertEqual(r.get(f"/api/desk/help/{n}", **S).json, a); self.assertEqual(k.get(f"/api/desk/help/{n}", **S).status_code, 404)
        self.assertEqual(k.get("/api/review", **S).json["items"], []); mine = sorted(r.get("/api/review", **S).json["items"], key=lambda x: x["title"])
        self.assertEqual([(x["type"], x["title"], x["heading"], x["ok"], x["import"], x["sorted"]["by"], x["source"]) for x in mine], [(t, t2, h, {}, True, "the local model (m)", "the desk scene \u201c1\u201d in A") for t, t2, h in (("character", "bram", "Debt"), ("character", "elias", "The ferry"))])
        self.assertIn("is Elias in the Story Atlas", mine[1]["sorted"]["why"]); self.assertEqual(r.get(f"/api/review/{mine[0]['id']}", **S).json["text"], "Bram owes the ferry company nine years of work.\n")
        n2 = send(r, "help", id=i, kind="facts").json["id"]; done(n2); self.assertEqual(len(r.get("/api/review", **S).json["items"]), 2); self.assertEqual(r.get(f"/api/desk/help/{n2}", **S).json["filed"], 0)
        b = mine[0]["id"]; self.assertEqual(self.say(r, i=b).status_code, 200); editor.tick(); self.assertEqual(self.novels(), ["atlas/characters/elias/elias.json"]); self.assertEqual(self.say(k, i=b).status_code, 200); editor.tick()
        rec = json.loads((R / "novels/atlas/characters/bram/bram.json").read_text()); self.assertEqual((rec["name"], rec["entries"][0]["text"], rec["entries"][0]["author"]), ("Bram", "Bram owes the ferry company nine years of work.", "sam"))
        n3 = send(r, "help", id=i, kind="facts").json["id"]; done(n3); self.assertEqual(r.get(f"/api/desk/help/{n3}", **S).json["filed"], 0); self.assertEqual([x["title"] for x in r.get("/api/review", **S).json["items"]], ["elias"])
    def test_relay_keeps_only_quotes_that_are_in_the_text(self):
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "assistant")); import relay; text = "Tidewatch has one bridge. \u201cYou\u2019re late,\u201d said Elias."
        got = lambda d: json.loads((setattr(relay, "chat", lambda *a, **kw: json.dumps(d)), relay.facts(text, ["Elias"]))[1])
        out = got({"facts": [{"type": "place", "subject": "Tidewatch", "heading": "Bridge", "quote": "Tidewatch  has one bridge"}, {"type": "character", "subject": "Elias", "heading": "Late", "quote": "\"You're late,\" said Elias."}, {"type": "character", "subject": "Mara", "heading": "x", "quote": "Mara swims."},
                              {"type": "place", "subject": "Tidewatch", "heading": "Again", "quote": "Tidewatch has one bridge."}, {"type": "weapon", "subject": "Sword", "heading": "x", "quote": "has one bridge"}, {"type": "character", "subject": "", "heading": "x", "quote": "said Elias"}, "not an object"]})
        self.assertEqual(([(f["type"], f["subject"]) for f in out["facts"]], out["dropped"]), ([("setting", "Tidewatch"), ("character", "Elias")], 5)); self.assertEqual(got({"no": 1})["facts"], []); self.assertEqual(got([1, 2])["facts"], []); self.assertEqual(got({"facts": {"a": 1}})["facts"], [])
        long = "\n\n".join(f"Paragraph {n}. " + "Mara rows the ferry across the bay. " * 20 for n in range(12)); parts = relay.pieces(long); self.assertGreater(len(parts), 2); self.assertTrue(all(len(x) <= 4000 for x in parts)); self.assertEqual(relay.plain(" ".join(parts)), relay.plain(long))
        self.assertTrue(all(len(x) <= 4000 for x in relay.pieces("x" * 9000 + ". " + "Mara swims. " * 400))); asked = []
        def chat(text, *a, **kw):
            asked.append(text); return "{\"facts\": [" if len(asked) == 2 else json.dumps({"facts": [{"type": "character", "subject": "Mara", "heading": "Ferry", "quote": text.split("\n")[1].split(". ")[0] + "."}]})
        relay.chat = chat; out = json.loads(relay.facts(long)); self.assertEqual((len(asked), len(out["facts"]), out["missed"], out["more"]), (len(parts), len(parts) - 1, 1, 0))
        relay.chat = lambda *a, **kw: "{\"facts\": ["; self.assertRaises(ValueError, relay.facts, long); self.assertEqual(json.loads(relay.facts(""))["facts"], [])
    def test_book_files_hold_the_approved_chapters_in_order_and_change_nothing(self):
        r, k = self.both(); home = R / "novels/series/main-story/chapters"; home.mkdir(parents=True)
        (home / "two.md").write_text("# The Crossing\n\nMara rowed *hard*.\n"); (home / "one.md").write_text("# The Signal\n\nThe lamp went out.\n\n* * *\n\nIt came back.\n")
        ask = lambda **d: k.post("/api/book", json={"format": "docx", "part": "main", "title": "Tidewatch", "author": "Alex", "order": ["series/main-story/chapters/one.md", "series/main-story/chapters/two.md"], **d}, headers=O, **S)
        got = ask(); self.assertEqual(got.status_code, 200); import docx; doc = docx.Document(io.BytesIO(got.data)); self.assertIn("tidewatch.docx", got.headers["Content-Disposition"])
        self.assertEqual([p.text for p in doc.paragraphs if p.style.name.startswith("Heading")], ["The Signal", "The Crossing"]); self.assertIn("* * *", [p.text for p in doc.paragraphs])
        e = zipfile.ZipFile(io.BytesIO(ask(format="epub").data)); self.assertEqual((e.namelist()[0], e.read("mimetype")), ("mimetype", b"application/epub+zip")); self.assertIn(b"<em>hard</em>", e.read("OEBPS/c002.xhtml"))
        for bad in (["../../alex/drafts/x.md"], ["series/main-story/notes/x.md"], ["series/prequel/chapters/one.md"], [], "one.md"): self.assertEqual(ask(order=bad).status_code, 400)
        self.assertEqual(ask(order=["series/main-story/chapters/none.md"]).status_code, 404); self.assertEqual(ask(format="pdf").status_code, 400); self.assertEqual(r.post("/api/book", json={}, **S).status_code, 403)
        self.assertEqual(self.novels(), ["series/main-story/chapters/one.md", "series/main-story/chapters/two.md"]); self.assertEqual(self.waiting(), [])
    def test_a_whole_manuscript_becomes_chapters_waiting_on_review_in_order(self):
        r, k = self.both(); book = "# The Lantern\n\n## Chapter 1: The Signal\n\nThe lamp went out.\n\n## Chapter 2\n\nMara rowed.\n"
        self.assertEqual(r.post("/api/submit-text", json={"text": book}, query_string={"type": "book", "part": "main", "title": "The Lantern"}, headers=O, **S).json["saved"], "book_main_the-lantern.md")
        self.assertEqual(r.post("/api/submit-text", json={"text": book}, query_string={"type": "saga", "part": "main", "title": "x"}, headers=O, **S).status_code, 400); self.run_in("sam")
        items = k.get("/api/review", **S).json["items"]; self.assertEqual([(x["type"], x["title"], x["heading"], sorted(x["ok"]), x["source"]) for x in items], [("chapter", "chapter-1-the-signal", "Chapter 1: The Signal", ["sam"], "the manuscript book_main_the-lantern.md"), ("chapter", "chapter-2", "Chapter 2", ["sam"], "the manuscript book_main_the-lantern.md")])
        self.assertEqual(k.get(f"/api/review/{items[0]['id']}", **S).json["text"], "# Chapter 1: The Signal\n\nThe lamp went out.\n"); self.assertEqual(self.novels(), [])
        for x in items: self.assertEqual(self.say(k, i=x["id"]).status_code, 200)
        editor.tick(); self.assertEqual(self.novels(), ["series/main-story/chapters/chapter-1-the-signal.md", "series/main-story/chapters/chapter-2.md"]); self.assertEqual(len(list((R / "archive/sam/documents").rglob("*.md"))), 1)
        split = lambda t: [h for h, b in intake.chapters(t, "the-book")]
        self.assertEqual(split("For Sam.\n\nCHAPTER ONE\n\nIt rained.\n\nChapter by chapter, she read on.\n\nChapter Two: Ashore\n\nShe swam."), ["Opening", "CHAPTER ONE", "Chapter Two: Ashore"])
        self.assertEqual(split("# Part One\n\n## One\n\nA.\n\n# Part Two\n\n## Two\n\nB."), ["One", "Two"]); self.assertEqual(split("# One\n\nA.\n\n## Scene\n\nB.\n\n# Two\n\nC."), ["One", "Two"]); self.assertEqual(split("No headings."), ["The book"])
        (R / "sam/submit/book_main_huge.md").write_text("".join(f"# C{n}\n\nText.\n\n" for n in range(301))); self.run_in("sam"); self.assertIn("more than 300 chapters", json.loads(next((R / "needs-sorting").glob("*.json")).read_text())["reason"])
    def test_a_manuscript_with_no_text_under_its_headings_is_sent_for_sorting_not_lost(self):
        (R / "sam/submit/book_main_empty.md").write_text("# The Lantern\n\n## Chapter 1\n\n## Chapter 2\n"); self.run_in("sam")
        self.assertEqual(self.waiting(), []); self.assertIn("no text under", json.loads(next((R / "needs-sorting").glob("*.json")).read_text())["reason"])
    def test_short_pieces_can_be_read_in_the_review_list(self):

        r, k = self.both(); add = lambda text: r.post("/api/decide", json={"action": "add", "type": "character", "part": "series", "title": "mara", "text": text}, headers=O, **S)
        add("Mara is tall."); add("Mara " * 200); items = k.get("/api/review", **S).json["items"]; self.assertEqual(sorted(x["short_text"] is None for x in items), [False, True])
        self.assertIn("Mara is tall.", next(x["short_text"] for x in items if x["short_text"]))
    def test_scratchpad_is_private_and_never_the_story(self):
        r, k = self.both(); send = lambda who, path, **d: who.post(f"/api/desk/scratch/{path}", json=d, headers=O, **S)
        a = send(r, "save", id=None, title="", text="Mara's boat leaks.").json; self.assertEqual(a["version"], 1); self.assertEqual(r.get(f"/api/desk/scratch/{a['id']}", **S).json["title"], "Untitled note")
        self.assertEqual(send(r, "save", id=a["id"], version=1, title="Boat", text="Mara's boat leaks badly.").json, {"id": a["id"], "version": 2}); self.assertEqual(send(r, "save", id=a["id"], version=1, title="Boat", text="Mara's boat leaks badly.").json["id"], a["id"])
        self.assertTrue(send(r, "save", id=a["id"], version=1, title="Boat", text="Written on another device.").json["copy"]); self.assertEqual(sorted(n["title"] for n in r.get("/api/desk/scratch", **S).json["notes"]), ["Boat", "Boat (other copy)"])
        self.assertEqual(r.get(f"/api/desk/scratch/{a['id']}", **S).json["text"], "Mara's boat leaks badly."); self.assertEqual(k.get(f"/api/desk/scratch/{a['id']}", **S).status_code, 404); self.assertEqual(k.get("/api/desk/scratch", **S).json["notes"], [])
        self.assertEqual(send(k, "delete", id=a["id"]).status_code, 404); self.assertEqual(send(k, "save", id=a["id"], version=2, title="x", text="y").status_code, 404); self.assertEqual(send(r, "save", id=None, title="x", text="y" * 100_001).status_code, 413)
        self.assertEqual(send(r, "delete", id=a["id"]).json, {"deleted": True}); self.assertEqual(r.get(f"/api/desk/scratch/{a['id']}", **S).status_code, 404); self.assertEqual((self.novels(), self.waiting()), ([], []))
    def test_continuity_list_shows_only_your_own_checks(self):
        r, k = self.both(); i = r.post("/api/desk/new", json={"part": "main", "chapter": "A", "title": "Dock"}, headers=O, **S).json["id"]; db = sqlite3.connect(T / "state/desk.db")
        db.executemany("INSERT INTO help(user,scene,kind,ask,status,answer,made) VALUES(?,?,?,?,?,?,?)", [("sam", i, "continuity", "", "done", "Please check R-0001", 1.0), ("alex", i, "continuity", "", "done", "alex only", 2.0), ("sam", i, "notes", "", "done", "- a note", 3.0)]); db.commit(); db.close()
        self.assertEqual([(x["answer"], x["title"], x["chapter"]) for x in r.get("/api/desk/checks", **S).json["checks"]], [("Please check R-0001", "Dock", "A")])
        self.assertEqual([(x["answer"], x["title"]) for x in k.get("/api/desk/checks", **S).json["checks"]], [("alex only", None)])
    def test_words_dictated_into_a_box_are_not_shared_with_the_transcripts(self):
        r, k = self.both(); (R / "sam/transcripts/note_series_chat-0a1b2c3d4e5f.1234abcd.md").write_text("My private scratch note."); (R / "sam/transcripts/note_main_walk.1234abcd.md").write_text("A shared dictation.")
        listed = lambda who, area: [x["path"] for x in who.get("/api/files", **S).json["areas"][area]]; read = lambda who, area, path: who.get("/api/text", query_string={"area": area, "path": path}, **S)
        self.assertEqual(listed(k, "sam-transcripts"), ["note_main_walk.1234abcd.md"]); self.assertEqual(read(k, "sam-transcripts", "note_main_walk.1234abcd.md").json["text"], "A shared dictation.")
        self.assertEqual(read(k, "sam-transcripts", "note_series_chat-0a1b2c3d4e5f.1234abcd.md").status_code, 404); self.assertEqual(read(k, "sam-transcripts", "./note_series_chat-0a1b2c3d4e5f.1234abcd.md").status_code, 404)
        self.assertEqual(sorted(listed(r, "transcripts")), ["note_main_walk.1234abcd.md", "note_series_chat-0a1b2c3d4e5f.1234abcd.md"]); self.assertEqual(read(r, "transcripts", "note_series_chat-0a1b2c3d4e5f.1234abcd.md").json["text"], "My private scratch note.")
    def test_the_record_says_which_ai_helped(self):
        r, k = self.both(); send = lambda origin: r.post("/api/decide", json={"action": "add", "type": "character", "part": "series", "title": "mara", "text": "Mara is tall.", "origin": origin}, headers=O, **S); self.assertEqual(send("Gemini").status_code, 200); editor.tick(); self.assertEqual(self.say(k).status_code, 200); editor.tick()
        self.assertIn("First suggested by Gemini", (R / "novels/atlas/characters/mara/mara.md").read_text()); send("Sam <script>"); self.assertIsNone(k.get(f"/api/review/{self.waiting()[0]}", **S).json["meta"]["origin"])
    def test_drop_folder(self):
        desk = R / "alex/desk"; self.put("sam", "note_main_x.md", "hello"); self.run_in("sam"); editor.tick(); f = next((desk / "waiting").iterdir()); self.assertEqual(f.name, "R-0001 note x.md"); editor.WAIT = 60
        try:
            shutil.copy(f, desk / "approve"); os.utime(desk / "approve" / f.name, (1, 1)); real = time.time; editor.time.time = lambda: real() + 5; editor.tick(); editor.time.time = real
            st = lambda: json.loads(next((T / "state/status").glob("2*.json")).read_text()); self.assertTrue(st()["due"]); self.assertEqual(list((desk / "waiting").iterdir()), [])
            (desk / "approve" / f.name).unlink(); editor.tick(); self.assertIsNone(st()["due"]); self.assertEqual(self.novels(), []); self.assertEqual(len(list((desk / "waiting").iterdir())), 1)
        finally: editor.WAIT = 0; editor.time.time = time.time
        editor.WAIT = 0; (desk / "approve" / f.name).write_text("hello"); os.utime(desk / "approve" / f.name, (2, 2)); editor.tick(); self.assertEqual(self.novels(), ["series/main-story/notes/x.md"]); self.assertEqual(len(list((desk / "done").iterdir())), 1); self.assertEqual(list((desk / "approve").iterdir()), [])
        (desk / "approve" / "R-0099 nothing.md").write_text("x"); (desk / "approve" / "R-0098 link.md").symlink_to(R / "novels"); editor.tick(); self.assertEqual(len(self.novels()), 1)
    def test_return_and_reject_change_nothing(self):
        r, k = self.both()
        for a in ("return", "reject"): self.put("sam", f"note_main_{a}.md", "t" + a); self.run_in("sam"); self.assertEqual(self.say(k, a, note="why").status_code, 200)
        self.put("sam", "note_main_z.md", "z"); self.run_in("sam"); self.assertEqual(self.say(k, "return", note="").status_code, 409); editor.tick(); self.assertEqual(self.novels(), []); self.assertEqual(len(list((R / "sam/feedback").iterdir())), 5)
    def test_records_grow_with_credit(self):
        r, k = self.both()
        for who, q, a, body in (("alex", k, r, "Ember cannot whistle."), ("sam", r, k, "Ember can hum.")):
            self.assertEqual(q.post("/api/decide", json={"action": "add", "type": "character", "part": "series", "title": "Ember", "heading": "Music", "text": body, "builds_on": ["R-0001"] if who == "sam" else []}, headers=O, **S).status_code, 200); self.assertEqual(self.say(a).status_code, 200); editor.tick()
        p = R / "novels/atlas/characters/ember/ember.json"; e = json.loads(p.read_text())["entries"]; self.assertEqual([(x["author"], x["builds_on"], sorted(x["approved"]), x["status"]) for x in e], [("alex", [], ["alex", "sam"], "approved"), ("sam", ["R-0001"], ["alex", "sam"], "approved")])
        self.assertTrue(all(x["created"] and x["filed"] for x in e)); self.assertIn("building on R-0001", p.with_suffix(".md").read_text())
        r.post("/api/decide", json={"action": "add", "type": "character", "part": "series", "title": "ember", "text": "Ember never whistles.", "replaces": "R-0001"}, headers=O, **S); d = k.get(f"/api/review/{self.waiting()[0]}", **S).json; self.assertEqual(d["meta"]["replaces"], "R-0001"); self.say(k); editor.tick()
        e = json.loads(p.read_text())["entries"]; self.assertEqual((len(e), e[0]["status"], e[0]["replaced_by"], e[0]["text"]), (3, "replaced", "R-0003", "Ember cannot whistle.")); self.assertIn("R-0001 was replaced by R-0003", p.with_suffix(".md").read_text())
    def test_imported_ideas_start_with_no_approval_and_sam_sees_them_second(self):
        editor.bring_in([{"writer": "alex", "type": "character", "part": "series", "title": "ember", "heading": "Origin", "text": "He starts as a baker.", "origin": "Gemini", "source": "chat", "created": "2026-03-12T16:02:00Z"}]); r, k = self.both(); i = self.waiting()[0]
        self.assertEqual(r.get("/api/review", **S).json["items"], []); self.assertEqual(r.get(f"/api/review/{i}", **S).status_code, 409); self.assertEqual(r.post("/api/decide", json={"action": "approve", "id": i}, headers=O, **S).status_code, 409)
        self.assertEqual(k.get("/api/review", **S).json["items"][0]["ok"], {}); self.assertEqual(self.say(k, password=None).status_code, 200); editor.tick(); self.assertEqual(self.novels(), []); self.assertEqual(self.say(r).status_code, 200); editor.tick(); e = json.loads((R / "novels/atlas/characters/ember/ember.json").read_text())["entries"][0]; self.assertEqual((e["created"], e["origin"], e["author"]), ("2026-03-12T16:02:00Z", "Gemini", "alex"))
    def test_one_import_can_be_taken_back(self):
        row = lambda t, b: {"writer": "alex", "type": "character", "part": "series", "title": "corrin", "heading": t, "text": f"Corrin {t}.", "batch": b, "aliases": ["Corrin"]}
        editor.bring_in([row("a", "one"), row("b", "one"), row("c", "two"), {**row("d", None)}, {**row("e", None)}]); r, k = self.both()
        find = lambda: {x["heading"]: x["id"] for x in k.get("/api/review", **S).json["items"]}
        new = lambda h, i, t: {"id": i, "was": k.get(f"/api/review/{i}", **S).json["sha256"], "heading": h.upper(), "title": "corin", "text": t}
        ids = find(); before = k.get(f"/api/review/{ids['e']}", **S).json
        with self.assertRaises(SystemExit): editor.change("one", [new("d", ids["d"], "Corin d."), {**new("e", ids["e"], "x"), "was": "0"}])
        self.assertIn("d", find()); editor.change("one", [new("d", ids["d"], "Corin d."), new("e", ids["e"], "Corin e.")]); self.assertEqual(set(find()), {"a", "b", "c", "D", "E"})
        for h in "aD": self.assertEqual(k.post("/api/decide", json={"action": "approve", "id": ids[h.lower()], "sha256": k.get(f"/api/review/{ids[h.lower()]}", **S).json["sha256"]}, headers=O, **S).status_code, 200)
        editor.withdraw(""); self.assertEqual(len(find()), 5); editor.withdraw("one"); self.assertEqual(set(find()), {"a", "c", "D", "e"}); self.assertEqual(self.novels(), []); self.assertEqual(len(list((R / "review/.decided").iterdir())), 1)
        after = k.get(f"/api/review/{ids['e']}", **S).json; self.assertEqual((after["text"], after["sha256"], after["meta"]["title"]), (before["text"], before["sha256"], before["meta"]["title"]))
        self.assertEqual(r.post("/api/decide", json={"action": "approve", "id": ids["d"], "sha256": k.get(f"/api/review/{ids['d']}", **S).json["sha256"]}, headers=O, **S).status_code, 200); editor.tick()
        rec = json.loads((R / "novels/atlas/characters/corin/corin.json").read_text()); self.assertEqual((rec["aliases"], rec["entries"][0]["text"]), (["Corrin"], "Corin d."))
    def test_unclear_names_are_sorted_by_their_writer(self):
        self.put("sam", "random thing.md", "Some text"); self.run_in("sam"); editor.tick(); r, k = self.both(); s = r.get("/api/review", **S).json["sorting"]; self.assertEqual(len(s), 1); self.assertEqual(k.get("/api/review", **S).json["sorting"], []); ask = {"action": "sort", "id": s[0]["id"], "type": "plot", "part": "main", "title": "Thing"}
        self.assertEqual(k.post("/api/decide", json=ask, headers=O, **S).status_code, 409); self.assertEqual(r.post("/api/decide", json=ask, headers=O, **S).status_code, 200); self.assertEqual(len(self.waiting()), 1); self.assertEqual(r.get("/api/review", **S).json["sorting"], []); self.assertEqual(len(list((R / "sam/feedback").iterdir())), 2)
    def test_sam_never_reaches_alexs_private_work(self):
        (R / "alex/transcripts/s.md").write_text("secret zebra"); (R / "alex/drafts/d.md").write_text("secret zebra"); (R / "sam/drafts/m.md").write_text("my own walrus"); r, k = self.both()
        for path in ("text?area=sam-transcripts&path=s.md", "text?area=transcripts&path=../../alex/transcripts/s.md", "text?area=drafts&path=../../alex/drafts/d.md", "text?area=transcripts&path=/etc/passwd", "text?area=novels&path=.."): self.assertEqual(r.get("/api/" + path, **S).status_code, 404, path)
        self.assertNotIn("s.md", r.get("/api/files", **S).text); q = lambda c_, t: c_.post("/api/ask", json={"text": t}, headers=O, **S).json; self.assertEqual(q(r, "tell me about the zebra")["found"], []); self.assertEqual(len(q(k, "zebra")["found"]), 2); self.assertEqual(q(r, "walrus")["found"][0]["label"], "your drafts"); self.assertEqual(q(k, "walrus")["found"], [])
        self.assertEqual(len(r.get("/api/chat", **S).json), 2); self.assertNotIn("zebra", json.dumps([x["found"] for x in r.get("/api/chat", **S).json])); self.assertEqual({x["question"] for x in k.get("/api/chat", **S).json}, {"zebra", "walrus"})
    def test_ask_shows_exact_words_or_says_so(self):
        r, k = self.both(); q = lambda t: k.post("/api/ask", json={"text": t}, headers=O, **S).json; self.assertEqual(q("Who is the captain?")["say"], "That isn't in the archive yet.")
        k.post("/api/decide", json={"action": "add", "type": "character", "part": "main", "title": "captain", "text": "The captain is alive."}, headers=O, **S); self.assertEqual(q("captain")["found"], []); self.say(r); editor.tick(); a = q("Who is the captain?"); self.assertEqual((a["found"][0]["text"], a["found"][0]["number"], a["found"][0]["author"]), ("The captain is alive.", "R-0001", "alex"))
        self.assertTrue(q("As we agreed, the captain is dead")["say"].startswith("That isn't in the archive yet. The closest")); self.assertEqual(len(q("what's new")["lines"]), 1); self.assertEqual(q('") OR 1=1 --')["found"], [])
    def test_librarian_only_hands_back_exact_words(self):
        for d in ("in", "out"): shutil.rmtree(T / "lib" / d, ignore_errors=True); (T / "lib" / d).mkdir(parents=True)
        self.put("sam", "all sorts.md", "Orla keeps the gate. It rained. Orla is forty."); self.run_in("sam"); r, k = self.both(); i = r.get("/api/review", **S).json["sorting"][0]["id"]; ask = {"action": "split", "id": i, "sorting": True}
        self.assertEqual(k.post("/api/decide", json=ask, headers=O, **S).status_code, 409); self.assertEqual(r.post("/api/decide", json=ask, headers=O, **S).status_code, 200); job = T / "lib/in" / f"{i}.json"; self.assertIn("Orla", job.read_text())
        (T / "lib/out" / f"{i}.json").write_text(json.dumps({"pieces": [{"subject": "Orla", "type": "character", "text": "Orla keeps the gate."}, {"subject": "Orla", "type": "character", "text": "Orla is a queen."}, {"subject": "../x", "type": "nonsense", "text": "It rained."}], "left": ["It rained."], "version": "v"})); editor.tick()
        got = r.get("/api/review", **S).json["items"]; self.assertEqual([(x["title"], x["writer"], x["ok"]) for x in got], [("orla", "sam", {})]); self.assertEqual(k.get("/api/review", **S).json["items"], []); self.assertEqual(self.novels(), [])
    def test_attach_in_chat_goes_to_sorting(self):
        k = self.client("alex"); r = k.post("/api/upload?name=My%20old%20story.txt&loose=1&type=note&part=series&title=x", data=b"text", headers={**O, "X-Upload-Id": "ef" * 16}, **S); self.assertEqual(r.json["saved"], "my-old-story.txt"); self.run_in("alex"); self.assertEqual(len(k.get("/api/review", **S).json["sorting"]), 1)
    def test_empty_history(self): self.assertEqual(self.client("alex").get("/api/history", **S).json, {"history": []})
    def test_approval_guessing_slows_down(self):
        for _ in range(5):
            with self.assertRaises(PermissionError): editor.Guard.check("x")
        with self.assertRaisesRegex(PermissionError, "Too many"): editor.Guard.check("approve-me-please")
    def test_author_comes_from_login(self):
        k = self.client("sam"); r = k.post("/api/submit-text?type=note&part=main&title=x&user=alex", json={"text": "hi", "user": "alex", "writer": "alex"}, headers=O, **S); self.assertEqual(r.status_code, 200)
        self.assertEqual((len(os.listdir(R / "sam/submit")), os.listdir(R / "alex/submit")), (1, []))
    def test_links_and_odd_names(self):
        (R / "alex/transcripts/s.md").write_text("secret"); (R / "sam/submit/note_main_l.md").symlink_to(R / "alex/transcripts/s.md"); os.link(R / "alex/transcripts/s.md", R / "sam/submit/note_main_h.md"); (R / "sam/transcripts/l.md").symlink_to(R / "alex/transcripts/s.md")
        self.put("sam", "note_main_\u202egnp\n.md", "x"); self.put("sam", "NOTE_MAIN_Caf\u00e9.md", "x"); self.put("sam", "note_main_" + "a" * 200 + ".md", "x"); self.put("sam", "random.md", "x"); self.run_in("sam")
        self.assertEqual(len(self.waiting()), 3); self.assertEqual(self.client("sam").get("/api/text?area=transcripts&path=l.md", **S).status_code, 404); self.assertEqual(len(list((R / "needs-sorting").glob("*.json"))), 1)
        for i in self.waiting(): self.assertNotIn("secret", (R / "review" / i / "text.md").read_text())
    def test_bad_files_do_not_block_good_ones(self):
        z = io.BytesIO()
        with zipfile.ZipFile(z, "w", zipfile.ZIP_DEFLATED) as f: f.writestr("word/document.xml", b"0" * (120 << 20))
        m = io.BytesIO()
        with zipfile.ZipFile(m, "w") as f: f.writestr("word/document.xml", "x"); f.writestr("word/vbaProject.bin", "x")
        for n, d in {"note_main_a.pdf": b"MZ\x90", "note_main_b.docx": b"PK\x03\x04broken", "note_main_c.docx": z.getvalue(), "note_main_d.docx": m.getvalue(), "note_main_e.exe": b"MZ", "note_main_f.txt": b"\0\1", "note_main_g.zip": b"PK", "note_main_h.pdf": b"%PDF-1.4 junk"}.items(): self.put("sam", n, d)
        self.put("sam", "note_main_z.md", "good"); self.run_in("sam"); self.assertEqual(len(self.waiting()), 1); self.assertEqual(len(list((R / "needs-sorting").iterdir())), 8); self.assertEqual(os.listdir(R / "sam/submit"), [])
    def test_word_document(self):
        import docx
        d = docx.Document(); d.add_heading("Title", 1); d.add_paragraph("Caf\u00e9 \u6d77"); d.save(R / "sam/submit/chapter_sequel_w.docx"); self.run_in("sam"); self.assertEqual((R / "review" / self.waiting()[0] / "text.md").read_text(), "# Title\n\nCaf\u00e9 \u6d77\n")
    def test_login_limits_are_per_person(self):
        k = web.app.test_client()
        for _ in range(6): r = k.post("/api/login", json={"user": "sam", "password": "no"}, headers=O, **S)
        self.assertEqual(r.status_code, 429); self.client("alex")
    def test_starter_password_only_lets_sam_choose_their_own(self):
        import starter_guide, transfer_password
        word, ends, text = starter_guide.make("Password: [STARTER PASSWORD], until [EXPIRES]"); starter_guide.save(T / "users", word, ends); self.assertIn("UTC", text); self.assertNotIn(word, (T / "users").read_text())
        k = web.app.test_client(); go = lambda k, p: k.post("/api/login", json={"user": "sam", "password": p}, headers=O, **S).status_code; put = lambda k, **d: k.post("/api/password", json=d, headers=O, **S)
        self.assertEqual(go(k, "sam-password-1"), 403); self.assertEqual(go(k, word), 200); self.assertTrue(k.get("/api/me", **S).json["starter"])
        for page in ("files", "review", "history", "chat", "devices", "guide/start-here"): self.assertEqual(k.get("/api/" + page, **S).status_code, 403, page)
        for bad in ("short", word, "x" * 129, "line\nbreak in a password"): self.assertEqual(put(k, kind="app", new=bad).status_code, 400)
        self.assertEqual(put(k, kind="transfer", new="a transfer password").status_code, 400); thief = web.app.test_client(); self.assertEqual(go(thief, word), 200)
        self.assertEqual(put(k, kind="app", new="my own long password").status_code, 200); self.assertEqual(k.get("/api/files", **S).status_code, 200); self.assertFalse(k.get("/api/me", **S).json["starter"])
        self.assertEqual(thief.get("/api/me", **S).status_code, 401); self.assertEqual(go(web.app.test_client(), word), 403); self.assertEqual(go(web.app.test_client(), "my own long password"), 200)
        self.assertEqual(put(k, kind="app", current="wrong", new="another long password").status_code, 403)
        got = []; stop = threading.Event()
        def helper():
            while not stop.wait(.05):
                if (T / "state/transfer-password").exists(): got.append(transfer_password.take(T / "state/transfer-password", T / "users")); (T / "state/transfer-password").unlink()
        t = threading.Thread(target=helper); t.start(); r = put(k, kind="transfer", current="my own long password", new="a transfer password"); stop.set(); t.join(); self.assertEqual(r.status_code, 200)
        salt = got[0].split("$")[2]; self.assertEqual(subprocess.run(["openssl", "passwd", "-6", "-salt", salt, "-stdin"], input="a transfer password\n", capture_output=True, text=True).stdout.strip(), got[0])
        ask = T / "state/transfer-password"; ask.write_text("root:x"); self.assertIsNone(transfer_password.take(ask, T / "users")); ask.write_text(got[0]); d = json.loads((T / "users").read_text()); d.pop("sam"); (T / "users").write_text(json.dumps(d))
        self.assertIsNone(transfer_password.take(ask, T / "users")); self.assertEqual(k.get("/api/me", **S).status_code, 401); self.assertEqual(go(web.app.test_client(), "my own long password"), 403)
        starter_guide.save(T / "users", "old-starter-word", time.time() - 1); r = web.app.test_client().post("/api/login", json={"user": "sam", "password": "old-starter-word"}, headers=O, **S); self.assertEqual(r.status_code, 403); self.assertIn("run out", r.json["error"])
    def test_alex_cannot_set_a_transfer_password_and_guides_hold_no_password(self):
        k = self.client("alex"); self.assertEqual(k.post("/api/password", json={"kind": "transfer", "current": "alex-password-1", "new": "a transfer password"}, headers=O, **S).status_code, 400)
        for name in ("start-here", "claude-prompt"): self.assertNotIn("[STARTER", k.get("/api/guide/" + name, **S).json["text"])
        self.assertEqual(k.get("/api/guide/passwd", **S).status_code, 404)
    def test_cookie_origin_host_headers_logout(self):
        k = web.app.test_client(); r = k.post("/api/login", json={"user": "sam", "password": "sam-password-1"}, headers=O, **S); cookie = r.headers["Set-Cookie"]
        for word in ("__Host-", "Secure", "HttpOnly", "SameSite=Strict"): self.assertIn(word, cookie)
        self.assertEqual(k.post("/api/submit-text?type=note&part=main&title=x", json={"text": "x"}, headers={"Origin": "https://evil.test"}, **S).status_code, 403); self.assertEqual(k.post("/api/logout", json={}, **S).status_code, 403)
        self.assertEqual(k.get("/api/me", base_url="https://evil.test").status_code, 421); r = k.get("/", **S); self.assertNotIn("unsafe", r.headers["Content-Security-Policy"]); r.close()
        other = self.client("sam"); self.assertEqual(k.post("/api/logout", json={}, headers=O, **S).status_code, 200); self.assertEqual(k.get("/api/me", **S).status_code, 401)
        (T / "users").write_text(json.dumps({"sam": H.hash("changed-password")})); self.assertEqual(other.get("/api/me", **S).status_code, 401)
    def test_upload_retry_saves_once_and_limits(self):
        k = self.client("sam"); u = "/api/upload?type=note&part=main&title=x&name=r.webm"; h = {**O, "X-Upload-Id": "ab" * 16}
        for _ in range(2): self.assertEqual(k.post(u, data=b"sound", headers=h, **S).status_code, 200)
        self.assertEqual(os.listdir(R / "sam/submit"), ["note_main_x.webm"]); self.assertEqual(k.post(u.replace("webm", "exe"), data=b"x", headers=h, **S).status_code, 415)
        web.QUOTA = 3; r = k.post(u, data=b"sound", headers={**O, "X-Upload-Id": "cd" * 16}, **S); web.QUOTA = 1 << 30; self.assertEqual(r.status_code, 507)
    def test_workspace_history_leaves_out_sound(self):
        (R / "sam/drafts/a.md").write_text("x"); (R / "sam/drafts/a.wav").write_text("x"); editor.save_all("sam", "t"); self.assertEqual(editor.git("sam", "ls-files"), "drafts/a.md")
    def test_listening(self):
        import voice
        (R / "novels/a.md").write_text('---\nx: 1\n---\n# Title\n\n**Hello** there. "Really?" she said.\n\n\u6d77\u3067\u3059\u306d\u3001\u672c\u5f53\u306b\n\n' + " ".join(f"word{n}" for n in range(900))); (R / "alex/transcripts/s.md").write_text("secret")
        k = self.client("sam"); q = T / "voice-sam/queue"; ask = lambda a, p: k.post("/api/listen", json={"area": a, "path": p}, headers=O, **S)
        r = ask("novels", "a.md"); self.assertEqual(r.status_code, 200); keys = r.json["keys"]; self.assertEqual(len(os.listdir(q)), len(set(keys))); said = " ".join(p.read_text() for p in q.iterdir())
        self.assertNotIn("x: 1", said); self.assertNotIn("*", said); self.assertNotIn("\u6d77", said); self.assertIn("Hello there.", " ".join(said.split())); self.assertEqual(len({x for x in said.split() if x.startswith("word")} & {f"word{n}" for n in range(900)}), 900)
        self.assertEqual(ask("sam-transcripts", "s.md").status_code, 404); self.assertEqual(ask("review", "20260101-000000-00000000").status_code, 409); self.assertEqual(ask("transcripts", "../../alex/transcripts/s.md").status_code, 404)
        self.assertEqual(k.get("/api/sound/" + keys[0], **S).status_code, 202); made = []
        voice.speak = lambda text, target: (made.append(text), target.write_bytes(b"0123456789")); voice.main(T / "voice-sam"); self.assertEqual(os.listdir(q), [])
        r = k.get("/api/sound/" + keys[0], headers={"Range": "bytes=2-4"}, **S); self.assertEqual((r.status_code, r.data), (206, b"234")); r.close(); n = len(made); ask("novels", "a.md"); self.assertEqual(os.listdir(q), []); self.assertEqual(len(made), n)
        self.assertEqual(self.client("alex").get("/api/sound/" + keys[0], **S).status_code, 410)
    def test_planted_git_folder_and_links_stay_out_of_history(self):
        d = R / "sam/drafts/x"; d.mkdir(); (d / "ok.md").write_text("fine"); subprocess.run(["git", "init", "-q", str(d)], check=True); flag = T / "ran"
        subprocess.run(["git", "-C", str(d), "config", "core.fsmonitor", f"touch {flag}"], check=True); (R / "alex/drafts/s.md").write_text("secret"); (d / "l.md").symlink_to(R / "alex/drafts/s.md"); (R / "sam/submit/a.md").write_text("x")
        for _ in range(2): editor.save_all("sam", "t")
        self.assertFalse(flag.exists()); self.assertEqual(editor.git("sam", "ls-files"), "drafts/x/ok.md")
unittest.main()
