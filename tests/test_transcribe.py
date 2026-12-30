import importlib.util, os, pathlib, sys, tempfile, time, unittest, io
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "app"))
spec = importlib.util.spec_from_file_location("t", pathlib.Path(__file__).resolve().parent.parent / "app" / "transcribe.py"); t = importlib.util.module_from_spec(spec); spec.loader.exec_module(t)

class Speech(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); t.ROOT = root = pathlib.Path(self.tmp.name); t.STATE = root
        for d in ("sam/submit", "sam/transcripts", "archive"): (root / d).mkdir(parents=True)
        self.submit = root / "sam/submit"; self.calls = 0
        def heard(model, sound): self.calls += 1; return ("ja", .9, 5, ["\u6d77", "b"])
        t.recognise = heard; t.decode = lambda h: h.read() and [0]; self.saved = t.document
    def tearDown(self): self.tmp.cleanup(); t.document = self.saved
    def put(self, name, data=b"abc", age=60):
        p = self.submit / name; p.write_bytes(data); os.utime(p, (time.time() - age,) * 2); return p
    def later(self): return time.time() + 60
    def test_waits_until_file_settles_and_ignores_links(self):
        self.put("a.wav"); self.put("b.md"); (self.submit / "l.wav").symlink_to("/etc/passwd"); os.link(self.submit / "b.md", self.submit / "h.wav")
        self.assertEqual(t.ready(self.submit, {}), []); self.assertEqual(t.ready(self.submit, {}, self.later()), ["a.wav"])
    def test_words_said_into_a_box_are_ready_almost_at_once(self):
        self.put("note_series_chat-0a1b2c3d4e5f.webm"); self.put("note_main_walk.webm")
        self.assertEqual(t.ready(self.submit, {}), []); self.assertEqual(t.ready(self.submit, {}, time.time() + 3), ["note_series_chat-0a1b2c3d4e5f.webm"]); self.assertEqual(len(t.ready(self.submit, {}, self.later())), 2)
    def test_moves_original_unchanged_and_never_overwrites(self):
        for _ in range(2): self.put("s p.wav"); t.handle_one("sam", "s p.wav", lambda: None)
        kept = [p for p in (t.ROOT / "archive").rglob("*") if p.is_file()]
        self.assertEqual([p.read_bytes() for p in kept], [b"abc"] * 2); self.assertEqual(self.calls, 1)
        self.assertEqual(os.listdir(self.submit), []); self.assertEqual(len(list((t.ROOT / "sam/transcripts").iterdir())), 1)
    def test_change_during_reading_keeps_the_file(self):
        p = self.put("c.wav"); old = t.document
        def grow(*a): p.write_bytes(b"abcdef"); return old(*a)
        t.document = grow
        with self.assertRaises(RuntimeError): t.handle_one("sam", "c.wav", lambda: None)
        self.assertTrue(p.exists())
    def test_failed_file_is_not_retried_until_changed(self):
        p = self.put("d.wav"); mark = t.signature(p.lstat()); self.assertEqual(t.ready(self.submit, {"d.wav": [mark, "x"]}, self.later()), [])
        p.write_bytes(b"new"); self.assertEqual(t.ready(self.submit, {"d.wav": [mark, "x"]}, self.later()), ["d.wav"])
    def test_names_are_made_safe(self):
        self.assertEqual(t.safe_stem("..hid den;$(x).wav"), "hid-den-x"); self.assertEqual(t.safe_stem("....wav"), "recording")
unittest.main()
