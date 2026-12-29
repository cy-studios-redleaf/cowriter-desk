#!/usr/bin/env python3
"""The people on the project. Run it on the story computer, as an account that may write the project file.

  people.py list
  people.py add mia "Mia Example" [--role writer|editor|reader]     up to 25 people
  people.py owner mia                                               hand the project to someone else

Roles and areas can also be changed in the app, on the People page. A lead is made there, because a lead needs an area."""
import argparse, json, os, sys
import common as c


def save(new):
    c.Project(new); c.PROJECT.parent.mkdir(parents=True, exist_ok=True); part = c.PROJECT.with_suffix(".new")
    part.write_text(json.dumps(new, ensure_ascii=False, indent=1) + "\n"); os.chmod(part, 0o644); os.replace(part, c.PROJECT); c.refresh()


def add(who, name, role="writer"):
    new = json.loads(json.dumps(c.P.raw))
    if who in new["people"]: raise ValueError(f"{who} is already on the project")
    new["people"][who] = {"name": name, "role": role}
    if len(c.P.writing) == 2 and role != "reader": new["approvals"] = "in-charge"      # with three or more, one absent person would stop everything
    c.Project(new)
    for d in ("submit", "drafts", "transcripts", "feedback"): (c.ROOT / who / d).mkdir(parents=True, exist_ok=True)
    save(new)


def hand_over(who):
    new = json.loads(json.dumps(c.P.raw))
    if who not in c.P.writing or who == c.P.owner: raise ValueError(f"{who} can't become the owner")
    new["people"][c.P.owner]["role"] = "editor"; new["people"][who]["role"] = "owner"
    for k in ("parts", "types"): new["people"][who].pop(k, None)
    for d in ("waiting", "approve", "done"): (c.ROOT / who / "desk" / d).mkdir(parents=True, exist_ok=True)
    save(new)


def main(args):
    ask = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter); sub = ask.add_subparsers(dest="do", required=True)
    sub.add_parser("list"); a = sub.add_parser("add"); a.add_argument("who"); a.add_argument("name"); a.add_argument("--role", default="writer", choices=("writer", "editor", "reader")); o = sub.add_parser("owner"); o.add_argument("who"); d = ask.parse_args(args)
    try:
        if d.do == "add": add(d.who, d.name, d.role); print(f"Added {d.name}. Next: give {c.ROOT / d.who} the same permissions as another writer's folder, start that writer's services, and make a starter password.")
        if d.do == "owner": hand_over(d.who); print(f"{c.P.names[d.who]} is the owner now. The approval password stays the same, so change it.")
    except ValueError as e: sys.exit(f"Nothing changed: {e}")
    for w, p in c.P.people.items(): print(f"{w:16} {p['role']:8} {p['name']}" + (f"  (parts: {', '.join(p.get('parts', [])) or 'all'}; kinds: {', '.join(p.get('types', [])) or 'all'})" if p["role"] == "lead" else ""))
    print(f"\n{len(c.P.active)} of {c.MOST} people. Approvals: {c.P.mode}" + (f", {c.P.need} needed from the people in charge" if c.P.mode == "in-charge" else ""))


if __name__ == "__main__": main(sys.argv[1:])
