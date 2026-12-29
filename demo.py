#!/usr/bin/env python3
"""Try Cowriter Desk on your own computer: python3 demo.py, then open http://localhost:8399 in Chrome, Edge or Firefox.

Everything lives in a temporary folder and is deleted when you press Ctrl+C. The story in it is made up.
Add --team for seven people with different roles. Add --model NAME to connect a local model you already have in Ollama, for example: python3 demo.py --model qwen2.5:7b"""
import argparse, json, os, shutil, subprocess, sys, tempfile, threading, time
from pathlib import Path
HERE = Path(__file__).resolve().parent; sys.path.insert(0, str(HERE / "app")); sys.dont_write_bytecode = True
ask = argparse.ArgumentParser(description=__doc__.splitlines()[0]); ask.add_argument("--model"); ask.add_argument("--ollama", default="http://localhost:11434"); ask.add_argument("--team", action="store_true"); ask.add_argument("--port", type=int, default=8399); a = ask.parse_args()
T = Path(tempfile.mkdtemp(prefix="rewind-demo-")); R = T / "root"; W = ("alex", "sam")
TEAM = {"alex": {"name": "Alex Example", "role": "owner"}, "sam": {"name": "Sam Example", "role": "editor"}, "mia": {"name": "Mia Example", "role": "lead", "types": ["character"]}, "leo": {"name": "Leo Example", "role": "lead", "parts": ["prequel"]},
        "kai": {"name": "Kai Example", "role": "writer"}, "nora": {"name": "Nora Example", "role": "writer"}, "ben": {"name": "Ben Example", "role": "reader"}}
if a.team: W = tuple(TEAM); (T / "project.json").write_text(json.dumps({"approvals": "in-charge", "approvals_needed": 1, "people": TEAM}))
for w in W:
    for d in ("submit", "drafts", "transcripts", "feedback"): (R / w / d).mkdir(parents=True)
    for d in ("queue", "sound"): (T / f"voice-{w}" / d).mkdir(parents=True)
for d in ("review", "archive", "needs-sorting", "novels", "alex/desk/waiting", "alex/desk/approve", "alex/desk/done"): (R / d).mkdir(parents=True)
(T / "state").mkdir()
os.environ.update(REWIND_ROOT=str(R), REWIND_STATE=str(T / "state"), STATE_DIRECTORY=str(T / "state"), REWIND_APPROVER=str(T / "approver"), REWIND_USERS=str(T / "users"), REWIND_SOCKET=str(T / "sock"),
                  REWIND_HOST="localhost", REWIND_ORIGIN=f"http://localhost:{a.port}", REWIND_VOICE_STATE=str(T / "voice-"), REWIND_WAIT="10", REWIND_LIBRARIAN=str(T / "librarian"), REWIND_PROJECT=str(T / "project.json"))
from argon2 import PasswordHasher
import editor, intake, web
H = PasswordHasher(); (T / "approver").write_text(H.hash("demo-approval-1")); (T / "users").write_text(json.dumps({w: H.hash("demo-password-1") for w in W})); web.SPARE = 0
FACTS = [("alex", "character", "mara", "Swimming", "Mara keeps the lamp at Tidewatch. She has never learned to swim."), ("sam", "character", "elias", "The ferry", "Elias runs the last ferry, and he is Mara\u2019s uncle."),
         ("alex", "setting", "tidewatch", "The bridge", "The old bridge at Tidewatch burned down ten years before the story starts."), ("sam", "timeline", "the-long-storm", "When", "The long storm began on the first night of autumn and lasted nine days.")]
def add(who, **d):
    n = editor.create(who, d); f, m, t, st, p = editor.load(n); return n, st, p
with editor.lock():
    for who, kind, title, heading, text in FACTS:
        n, st, p = add(who, type=kind, part="series", title=title, heading=heading, text=text); st["ok"] = {w: editor.now() for w in W}; st["due"] = 1; editor.write(p, json.dumps(st))
editor.tick()
with editor.lock(): add("sam", type="chapter", part="main", title="The Signal", heading="The Signal", text="# The Signal\n\nThe lamp went out at nine. Mara counted to ten, as her uncle had taught her, and lit it again.")
if a.team:
    with editor.lock(): add("kai", type="character", part="main", title="Bram", heading="Bram's debt", text="Bram owes the ferry company nine years of work."); add("nora", type="plot", part="prequel", title="The first lamp", heading="Who lit it", text="Nobody remembers who lit the first lamp at Tidewatch.")
with web.app.test_request_context():
    web.g.user = "alex"
    for title, text in (("A light in the rain", "Mara held the lantern high and ran across the old bridge. Halfway over she slipped, fell, and swam easily to the far bank.\n\n\u201cYou\u2019re late,\u201d said Elias, quietly."), ("The envelope", "The envelope was dry. That was the first strange thing.")): web.new_scene("main", "The Crossing", title, text)
    web.desk().commit()
threading.Thread(target=editor.serve, daemon=True).start()
def reader():
    while True:
        for w in W: intake.main(w)
        time.sleep(3)
threading.Thread(target=reader, daemon=True).start(); relay = None
if a.model: relay = subprocess.Popen([sys.executable, "-B", str(HERE / "assistant/relay.py")], env={**os.environ, "OLLAMA_URL": a.ollama, "OLLAMA_MODEL": a.model, "RELAY_LINE": json.dumps([sys.executable, "-B", str(HERE / "app/helper.py")])})
print(f"""
  Cowriter Desk demo: http://localhost:{a.port}
  Sign in as   {' or '.join(W)}      password: demo-password-1
  When alex approves sam's work, the approval password is: demo-approval-1
  Local model: {a.model or 'not connected (add --model NAME)'}. Dictation and reading aloud need extra setup, so they do not work in the demo.
  Press Ctrl+C to stop. Everything is then deleted.
""", flush=True)
try:
    from waitress import serve
    serve(web.app, host="127.0.0.1", port=a.port, threads=8, ident=None)
except KeyboardInterrupt: pass
finally:
    if relay: relay.terminate()
    shutil.rmtree(T, ignore_errors=True)
