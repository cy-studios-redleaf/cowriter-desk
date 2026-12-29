#!/usr/bin/env python3
"""sudo rewind-starter-guide <writer>: make a starter password for one writer and a finished private copy of the setup guide.

The starter password lasts 72 hours and only lets them choose their own. It is written into the guide and never shown."""
import datetime as dt, grp, json, os, secrets, sys, time
from pathlib import Path
from zoneinfo import ZoneInfo
LETTERS = "abcdefghjkmnpqrstuvwxyz23456789"; HOURS = 72


def make(template, now=None):
    now = now or time.time(); word = "-".join("".join(secrets.choice(LETTERS) for _ in range(5)) for _ in range(4)); ends = now + HOURS * 3600
    text = template.replace("[STARTER PASSWORD]", word).replace("[EXPIRES]", dt.datetime.fromtimestamp(ends, ZoneInfo("UTC")).strftime("%A %d %B %Y, %H:%M (UTC)"))
    if word not in text or "[EXPIRES]" in text: raise SystemExit("The guide has no place for the password. Nothing changed.")
    return word, ends, text


def save(users, word, ends, owner=None, who="sam"):
    from argon2 import PasswordHasher
    known = json.loads(users.read_text()) if users.exists() else {}; known[who] = {"hash": PasswordHasher().hash(word), "expires": ends}
    new = users.with_suffix(".new"); new.unlink(missing_ok=True); new.touch(0o640)
    if owner is not None: os.chown(new, 0, owner)
    new.write_text(json.dumps(known)); os.replace(new, users)


if __name__ == "__main__":
    import common as c
    if os.geteuid() or len(sys.argv) != 2: sys.exit("Use: sudo rewind-starter-guide <writer>")
    who = sys.argv[1]
    if who not in c.P.active: sys.exit(f"{who} is not on the project. Add them with people.py first.")
    name = c.P.short[who]; print(f"This makes a new starter password for {name}. Their current app password stops working and all of their devices are signed out.")
    if input("Type yes to go on: ").strip().lower() != "yes": sys.exit("Nothing changed.")
    word, ends, text = make((Path(__file__).parent / "guides" / "start-here.md").read_text())
    place = Path(f"PRIVATE - send to {who}, then delete.md"); place.unlink(missing_ok=True); place.touch(0o600); place.write_text(text)
    save(Path("/etc/rewind/web-users.json"), word, ends, grp.getgrnam("rewind-web").gr_gid, who)
    print(f"Done: {place.resolve()}\nSend it to {name} privately, and delete the file once they have signed in.")
