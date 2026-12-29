"""Roles, who is in charge of what, and up to 25 people."""
import json, os, shutil, sys, tempfile, threading, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "app"))
T = Path(tempfile.mkdtemp()); R = T / "root"
os.environ.update(REWIND_ROOT=str(R), REWIND_STATE=str(T / "state"), STATE_DIRECTORY=str(T / "state"), REWIND_APPROVER=str(T / "approver"), REWIND_USERS=str(T / "users"), REWIND_SOCKET=str(T / "sock"),
                  REWIND_SETTLE="-9", REWIND_WAIT="0", REWIND_HOST="r.test", REWIND_VOICE_STATE=str(T / "voice-"), REWIND_LIBRARIAN=str(T / "lib"), REWIND_PROJECT=str(T / "project/project.json"))
from argon2 import PasswordHasher
import common as c, editor, intake, people, web
H = PasswordHasher(time_cost=1, memory_cost=1024); web.QUOTA = 1 << 30; web.SPARE = 0; web.print = editor.print = lambda *a, **k: None
S = {"base_url": "https://r.test"}; O = {"Origin": "https://r.test"}; SECRET = "approve-me-please"
CREW = {"olive": {"name": "Olive Owner", "role": "owner"}, "ed": {"name": "Ed Editor", "role": "editor"}, "lena": {"name": "Lena Lead", "role": "lead", "parts": ["prequel"], "types": ["character"]},
        "wes": {"name": "Wes Writer", "role": "writer"}, "willa": {"name": "Willa Writer", "role": "writer"}, "rory": {"name": "Rory Reader", "role": "reader"}, "gone": {"name": "Gone Person", "role": "left"}}


def setUpModule(): threading.Thread(target=editor.serve, daemon=True).start()
def tearDownModule(): shutil.rmtree(T)


class People(unittest.TestCase):
    def setUp(self):
        for d in ("root", "state", "project"): shutil.rmtree(T / d, ignore_errors=True)
        for d in ("review", "archive", "needs-sorting", "novels"): (R / d).mkdir(parents=True)
        (T / "state").mkdir(); (T / "approver").write_text(H.hash(SECRET)); self.crew(CREW); editor.Guard.fails, editor.Guard.until = 0, 0; editor.Bad.said.clear(); web.TRIES.clear()
    def crew(self, who, approvals="in-charge", needed=1):
        for w in who:
            for d in ("submit", "drafts", "transcripts", "feedback"): (R / w / d).mkdir(parents=True, exist_ok=True)
        known = json.loads((T / "users").read_text()) if (T / "users").exists() else {}
        (T / "users").write_text(json.dumps({w: known.get(w) or H.hash(w + "-password-1") for w in who})); (T / "project").mkdir(exist_ok=True)
        editor.write(c.PROJECT, json.dumps({"approvals": approvals, "approvals_needed": needed, "people": who})); c.refresh()
    def client(self, who, code=200):
        k = web.app.test_client(); self.assertEqual(k.post("/api/login", json={"user": who, "password": who + "-password-1"}, headers=O, **S).status_code, code); return k
    def post(self, k, **d): return k.post("/api/decide", json=d, headers=O, **S)
    def add(self, k, kind="character", part="prequel", title="mara", text="Mara is tall."): r = self.post(k, action="add", type=kind, part=part, title=title, text=text); self.assertEqual(r.status_code, 200, r.json); return r.json["id"]
    def yes(self, k, i, **over): return self.post(k, action="approve", id=i, sha256=k.get(f"/api/review/{i}", **S).json["sha256"], **over)
    def filed(self): editor.tick(); return [p for p in (R / "novels").rglob("*.json")]

    def test_the_lead_approves_their_own_area_only(self):
        wes, lena = self.client("wes"), self.client("lena"); i = self.add(wes); d = lena.get(f"/api/review/{i}", **S).json["meta"]; self.assertTrue(d["can"]); self.assertEqual(d["wait"], {"all": [], "any": ["ed", "lena", "olive"], "need": 1})
        self.assertEqual(self.filed(), []); self.assertEqual(self.yes(lena, i).status_code, 200); self.assertEqual(len(self.filed()), 1)
        for kind, part in (("plot", "prequel"), ("character", "main")):                       # right part but wrong kind, then the other way round
            i = self.add(wes, kind, part, "other"); self.assertFalse(lena.get(f"/api/review/{i}", **S).json["meta"]["can"])
            for action in ("approve", "reject", "return", "cancel"): self.assertEqual(self.post(lena, action=action, id=i, sha256=lena.get(f"/api/review/{i}", **S).json["sha256"], note="x").status_code, 409)
        self.assertEqual(len(self.filed()), 1)
    def test_nobody_approves_their_own_work_alone(self):
        for w in ("olive", "ed", "lena", "wes"):
            k = self.client(w); i = self.add(k, title=w); self.assertEqual(self.yes(k, i, password=SECRET).status_code, 200); self.assertEqual(self.filed(), [], w)
    def test_another_writer_cannot_approve(self):
        wes, willa = self.client("wes"), self.client("willa"); i = self.add(wes); self.assertEqual(self.yes(willa, i).status_code, 409); self.assertEqual(self.yes(willa, i, text="Willa's words").status_code, 409); self.assertEqual(self.filed(), [])
    def test_an_edit_goes_back_to_the_author(self):
        wes, ed = self.client("wes"), self.client("ed"); i = self.add(wes); r = self.yes(ed, i, text="Mara is short."); self.assertEqual(r.json["next"], "Wes must approve it. Then it joins the story."); self.assertEqual(self.filed(), [])
        self.assertEqual(self.yes(wes, i).status_code, 200); self.assertIn("Mara is short.", self.filed()[0].read_text())
    def test_the_owner_needs_the_approval_password(self):
        i = self.add(self.client("wes")); olive = self.client("olive"); self.assertEqual(self.yes(olive, i).status_code, 409); self.assertEqual(self.yes(olive, i, password=SECRET).status_code, 200); self.assertEqual(len(self.filed()), 1)
    def test_two_approvals_can_be_asked_for(self):
        self.crew(CREW, needed=2); i = self.add(self.client("wes")); self.assertEqual(self.yes(self.client("ed"), i).json["due"], None); self.assertEqual(self.filed(), []); self.assertTrue(self.yes(self.client("lena"), i).json["due"]); self.assertEqual(len(self.filed()), 1)
        i = self.add(self.client("ed"), "plot", "main", "p"); self.assertTrue(self.yes(self.client("olive"), i, password=SECRET).json["due"])      # only one other person is in charge here, so one is enough
    def test_everyone_means_every_writer(self):
        self.crew(CREW, "everyone"); i = self.add(self.client("wes"))
        for w in ("ed", "lena", "willa"): self.yes(self.client(w), i); self.assertEqual(self.filed(), [])
        self.yes(self.client("olive"), i, password=SECRET); self.assertEqual(len(self.filed()), 1)
    def test_readers_read_and_leavers_stay_out(self):
        rory = self.client("rory"); self.client("gone", 403); i = self.add(self.client("wes")); self.assertEqual(rory.get("/api/review", **S).status_code, 200); self.assertEqual(self.post(rory, action="add", type="note", part="main", title="x", text="hello").status_code, 403)
        for path in ("upload?name=note_main_x.md&loose=1", "submit-text?type=note&part=main&title=x", "desk/new"): self.assertEqual(rory.post("/api/" + path, json={"text": "hi", "part": "main", "chapter": "a", "title": "b"}, headers=O, **S).status_code, 403, path)
        for action in ("add", "approve", "reject", "undo", "people"):                          # and straight at the approval service, past the web app
            with self.assertRaises((PermissionError, ValueError)): editor.answer({"user": "rory", "action": action, "id": i, "sha256": "", "type": "note", "part": "main", "title": "x", "text": "hello", "commit": "0" * 40})
        with self.assertRaises(PermissionError): editor.answer({"user": "gone", "action": "list"})
        (R / "rory/submit/note_main_x.md").write_text("hi"); self.assertEqual(intake.main("rory"), 2)
    def test_leaving_signs_out_at_once_and_keeps_the_name(self):
        wes, ed = self.client("wes"), self.client("ed"); i = self.add(wes); self.yes(ed, i); self.filed(); j = self.add(wes, title="late"); self.crew({**CREW, "wes": {"name": "Wes Writer", "role": "left"}})
        self.assertEqual(wes.get("/api/me", **S).status_code, 401); self.assertIn("Wes Writer", next((R / "novels").rglob("mara.md")).read_text()); self.assertEqual(self.yes(ed, j).status_code, 200); self.assertEqual(len(self.filed()), 2)
    def test_a_role_change_during_the_wait_stops_the_filing(self):
        editor.WAIT = 60
        try:
            i = self.add(self.client("wes")); self.assertTrue(self.yes(self.client("lena"), i).json["due"]); self.crew({**CREW, "lena": {"name": "Lena Lead", "role": "writer"}})
            self.assertEqual(self.filed(), []); self.assertIsNone(json.loads((T / f"state/status/{i}.json").read_text())["due"])
        finally: editor.WAIT = 0
    def test_only_the_owner_gives_out_roles(self):
        new = {w: {"role": p["role"], "parts": p.get("parts", []), "types": p.get("types", [])} for w, p in CREW.items()}; new["wes"] = {"role": "lead", "parts": ["main"], "types": []}; ask = {"action": "people", "people": new, "approvals": "in-charge", "approvals_needed": 1, "password": SECRET}
        for w in ("ed", "wes", "lena"): self.assertEqual(self.post(self.client(w), **ask).status_code, 409)
        olive = self.client("olive"); self.assertEqual(self.post(olive, **{**ask, "password": "wrong"}).status_code, 409); self.assertEqual(c.P.people["wes"]["role"], "writer")
        for bad in ({"wes": {"role": "owner"}}, {"olive": {"role": "writer"}}, {"stranger": {"role": "editor"}}, {"wes": {"role": "lead"}}, {"wes": {"role": "lead", "parts": ["../x"]}}, {"wes": {"role": "boss"}}, {"wes": {"role": "reader"}, "willa": {"role": "left"}, "ed": {"role": "left"}, "lena": {"role": "left"}}):
            self.assertEqual(self.post(olive, **{**ask, "people": bad}).status_code, 409, bad); self.assertEqual(c.P.people["wes"]["role"], "writer")
        self.assertEqual(self.post(olive, **ask).status_code, 200); self.assertEqual(c.P.people["wes"]["parts"], ["main"]); i = self.add(self.client("willa"), "plot", "main", "p"); self.assertEqual(self.yes(self.client("wes"), i).status_code, 200)
        self.assertIn('"action": "people"', (T / "state/decisions.log").read_text())
    def test_a_broken_project_file_changes_nothing(self):
        for bad in ("{", "[]", '{"people": {}}', '{"people": {"a": 1}}'): editor.write(c.PROJECT, bad); c.refresh(); self.assertEqual(c.P.owner, "olive")
        for d in ({"people": {**CREW, "novels": {"name": "N", "role": "writer"}}}, {"people": {**CREW, "../x": {"name": "N", "role": "writer"}}}, {"people": {**CREW, "two": {"name": "Two", "role": "owner"}}}, {"people": {**CREW, "tag": {"name": "<b>", "role": "writer"}}}):
            with self.assertRaises(ValueError): c.Project(d)
    def test_up_to_25_people(self):
        for n in range(c.MOST - len(c.P.active)): people.add(f"w{n}", f"Writer Number{n}")
        self.assertEqual(len(c.P.active), 25)
        with self.assertRaises(ValueError): people.add("w99", "One Too Many")
        self.assertFalse((R / "w99").exists()); self.assertEqual(c.P.short["w1"], "Writer Number1"); people.hand_over("ed"); self.assertEqual((c.P.owner, c.P.people["olive"]["role"]), ("ed", "editor"))


if __name__ == "__main__": unittest.main()
