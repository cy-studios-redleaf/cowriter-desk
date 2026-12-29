#!/usr/bin/env python3
"""Puts the file-transfer password one writer chose in the app on that writer's account, and can change nothing else.
Usage: transfer_password.py [account]. The account comes from the service file, never from the app.
Started by rewind-transfer-password.path. The app only hands over a scrambled form (SHA-512 crypt)."""
import json, os, re, subprocess, sys
FORM = re.compile(r"\$6\$[./A-Za-z0-9]{8,16}\$[./A-Za-z0-9]{86}")


def take(path, users, account="sam"):
    try: fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError: text = ""
    else:
        with os.fdopen(fd, "rb") as f: text = f.read(400).decode("ascii", "replace").strip()
    try: allowed = account in json.load(open(users))      # after a cut-off, nothing is accepted
    except (OSError, ValueError): allowed = False
    return text if allowed and FORM.fullmatch(text) else None


def main(path="/var/lib/rewind-web/transfer-password", users="/etc/rewind/web-users.json", account="sam"):
    made = take(path, users, account); done = False
    if made: done = subprocess.run(["/usr/sbin/chpasswd", "-e"], input=f"{account}:{made}\n", text=True, capture_output=True).returncode == 0
    if done or not made:
        try: os.unlink(path)
        except FileNotFoundError: pass
    print("Password set." if done else "Nothing was changed."); return 0 if done else 1


if __name__ == "__main__": sys.exit(main(account=sys.argv[1] if len(sys.argv) == 2 else "sam"))
