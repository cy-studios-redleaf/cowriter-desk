#!/usr/bin/env python3
"""Cowriter Desk voice: read queued text aloud with Jenny (Dioco), using Piper on this computer. Usage: voice.py <writer>

The web app puts plain text in queue/. This turns each piece into queue-free sound in sound/, then exits."""
import os, re, subprocess, sys, tempfile, wave
from pathlib import Path
MODEL = os.environ.get("REWIND_VOICE", "/opt/rewind/voice/en_GB-jenny_dioco-medium.onnx"); LOADED = []
LIMIT = int(os.environ.get("REWIND_SOUND_LIMIT", str(2 << 30)))


def speak(text, target):
    if not LOADED:
        from piper import PiperVoice
        LOADED.append(PiperVoice.load(MODEL))
    with tempfile.TemporaryDirectory() as t:
        with wave.open(f"{t}/a.wav", "wb") as out: LOADED[0].synthesize_wav(" ".join(text.split()), out)
        part = target.with_name(f".{target.name}.part")
        subprocess.run(["/usr/bin/ffmpeg", "-nostdin", "-v", "error", "-y", "-i", f"{t}/a.wav", "-af", "apad=pad_dur=0.4", "-ac", "1", "-b:a", "64k", "-f", "mp3", str(part)], stdin=subprocess.DEVNULL, timeout=120, check=True)
        os.replace(part, target)


def main(base):
    queue, sound, done = base / "queue", base / "sound", 0
    while jobs := sorted((p for p in queue.iterdir() if re.fullmatch(r"[0-9a-f]{64}\.txt", p.name)), key=lambda p: (p.lstat().st_mtime_ns, p.name)):
        job = jobs[0]; target = sound / f"{job.stem}.mp3"
        try:
            if not target.exists(): speak(job.read_text()[:6000], target); done += 1
        except Exception as e:                      # one bad section must not stop the rest
            print(f"one section could not be read aloud: {type(e).__name__}", flush=True); (sound / f"{job.stem}.failed").touch()
        finally: job.unlink(missing_ok=True)
    kept = sorted(((p.stat().st_mtime, p.stat().st_size, p) for p in sound.iterdir()), reverse=True); total = 0
    for _, size, p in kept:
        total += size
        if total > LIMIT: p.unlink(missing_ok=True)
    if done: print(f"{done} sections read aloud", flush=True)


if __name__ == "__main__":
    if len(sys.argv) != 2 or not re.fullmatch(r"[a-z][a-z0-9-]{1,30}", sys.argv[1]): sys.exit(2)
    os.umask(0o007); main(Path(os.environ["STATE_DIRECTORY"]))
