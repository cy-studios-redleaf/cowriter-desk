#!/usr/bin/env python3
"""Hands writing questions to the local model and takes the answers back, over the SSH line that a second computer opens.

Cowriter Desk itself never connects to your other computers. One JSON object per line: questions go out, answers and "alive" come in.
An answer can only fill in the question it belongs to; nothing here can touch a scene or the story."""
import json, os, select, sqlite3, sys, time
from pathlib import Path
DB = Path(os.environ.get("STATE_DIRECTORY", "/var/lib/rewind-web")) / "desk.db"


def main():
    db = sqlite3.connect(DB, timeout=10, isolation_level=None); buffer = b""; busy = None
    db.executescript("CREATE TABLE IF NOT EXISTS help(id INTEGER PRIMARY KEY AUTOINCREMENT, user TEXT, scene INTEGER, kind TEXT, ask TEXT, status TEXT, answer TEXT, made REAL); CREATE TABLE IF NOT EXISTS helper(id INTEGER PRIMARY KEY CHECK(id=1), seen REAL)")
    db.execute("UPDATE help SET status='queued' WHERE status='running'")
    while True:
        if select.select([0], [], [], .5)[0]:
            data = os.read(0, 1 << 16)
            if not data: return
            buffer += data
            if len(buffer) > 1 << 20: return
            while b"\n" in buffer:
                one, buffer = buffer.split(b"\n", 1); d = json.loads(one)
                if d.get("alive") is not None: db.execute("INSERT INTO helper VALUES(1,?) ON CONFLICT(id) DO UPDATE SET seen=excluded.seen", (time.time() if d["alive"] else 0,))
                elif busy and d.get("id") == busy:
                    db.execute("UPDATE help SET status=?,answer=?,ask='' WHERE id=? AND status='running'", ("done" if d.get("ok") else "failed", str(d.get("answer", ""))[:20000], busy)); busy = None
        db.execute("DELETE FROM help WHERE made<?", (time.time() - 7 * 86400,)); db.execute("UPDATE help SET status='failed',answer='the local model did not answer in time.',ask='' WHERE status IN ('queued','running') AND made<?", (time.time() - 900,))
        if busy is None and (row := db.execute("SELECT id,kind,ask FROM help WHERE status='queued' ORDER BY id LIMIT 1").fetchone()):
            busy = row[0]; db.execute("UPDATE help SET status='running' WHERE id=?", (busy,)); print(json.dumps({"id": busy, "kind": row[1], **json.loads(row[2])}), flush=True)


if __name__ == "__main__": main()
