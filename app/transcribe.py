#!/usr/bin/env python3
"""Cowriter Desk transcription: turn one writer's submitted recordings into text, locally.

Usage: transcribe.py <writer>. Started by rewind-speech@<writer>.timer. The speech model is
loaded only when there is work and is gone when this exits. Originals are never changed:
after the transcript is safely written, the recording moves to archive/. A recording that
fails stays where it is, and is tried again only if the file changes.
"""
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import time

import common as c

ROOT = Path(os.environ.get("REWIND_ROOT", "/srv/rewind"))
STATE = Path(os.environ.get("STATE_DIRECTORY", "/var/lib/rewind-speech"))
MODEL = os.environ.get("REWIND_MODEL", "/opt/rewind/models/faster-whisper-small")
AUDIO = {".wav", ".mp3", ".m4a", ".mp4", ".aac", ".ogg", ".oga", ".opus", ".flac", ".webm", ".wma"}
LANGUAGES = {"en": "English", "ja": "Japanese"}
NAMES = os.environ.get("REWIND_NAMES", "")      # names in the story, so that English dictation spells them right
MAX_SECONDS = 2 * 3600
FORMATS = "wav,mp3,mov,ogg,flac,aac,matroska,asf"      # no playlists, which could name other files
SETTLE = 20                     # seconds a file must be left alone
SNIPPET, QUICK = "note_series_chat-", 2  # words said into a text box: the web app links them in whole, so they wait only a moment
MAX_BYTES = 500 * 1024 * 1024
THREADS = int(os.environ.get("REWIND_THREADS", "4"))


def log(text):
    print(text, flush=True)


def shown(name):
    return json.dumps(name, ensure_ascii=True)[:160]


def signature(info):
    return [info.st_size, info.st_mtime_ns, info.st_ino]


def load_failures(path):
    try:
        data = json.loads(path.read_text())
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def ready(folder, failures, now=None):
    """Recordings that have finished arriving. Links and odd files are ignored."""
    now = time.time() if now is None else now
    found = []
    for entry in os.scandir(folder):
        info = entry.stat(follow_symlinks=False)
        if entry.name.startswith(".") or Path(entry.name).suffix.lower() not in AUDIO:
            continue
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            continue
        if now - max(info.st_mtime, info.st_ctime) < (QUICK if entry.name.startswith(SNIPPET) else SETTLE) or failures.get(entry.name, [None])[0] == signature(info):
            continue
        found.append((info.st_mtime, entry.name))
    return [name for _, name in sorted(found)]


def safe_stem(name):
    return re.sub(r"[^\w.-]+", "-", Path(name).stem).strip(".-_")[:80] or "recording"


def free_path(folder, stem, suffix):
    for number in range(1, 10000):
        path = folder / (f"{stem}{suffix}" if number == 1 else f"{stem}-{number}{suffix}")
        if not os.path.lexists(path):
            return path
    raise RuntimeError("no free name")


def digest(handle):
    total = hashlib.sha256()
    while block := handle.read(1 << 20):
        total.update(block)
    handle.seek(0)
    return total.hexdigest()


def clock(seconds):
    seconds = int(seconds)
    return f"{seconds // 3600}:{seconds // 60 % 60:02d}:{seconds % 60:02d}"


def decode(handle):
    """Read the sound with ffmpeg: one channel, 16 kHz."""
    import numpy
    done = subprocess.run(
        ["/usr/bin/ffmpeg", "-nostdin", "-v", "error", "-protocol_whitelist", "file", "-format_whitelist", FORMATS,
         "-i", f"/proc/self/fd/{handle.fileno()}", "-map", "0:a:0", "-t", str(MAX_SECONDS + 1), "-ac", "1", "-ar", "16000",
         "-f", "s16le", "pipe:1"],
        pass_fds=[handle.fileno()], stdin=subprocess.DEVNULL, capture_output=True, timeout=1800, check=False)
    if done.returncode or len(done.stdout) < 3200:
        raise ValueError("not a readable recording: " + done.stderr.decode(errors="replace").strip()[-120:])
    if len(done.stdout) > MAX_SECONDS * 32000:
        raise ValueError("longer than two hours; please split it")
    return numpy.frombuffer(done.stdout, numpy.int16).astype(numpy.float32) / 32768


def recognise(model, sound):
    """Return (language, sure, seconds of audio, paragraphs)."""
    chances = dict(model.detect_language(sound[:16000 * 60], vad_filter=True, language_detection_segments=2)[2])
    language = max(LANGUAGES, key=lambda code: chances.get(code, 0))
    segments, _ = model.transcribe(sound, language=language, beam_size=5, vad_filter=True,
                                   condition_on_previous_text=False, hotwords=NAMES if language == "en" else None)
    paragraphs, last = [], None
    for part in segments:
        text = part.text.strip()
        if not text:
            continue
        if last is None or part.start - last > 2.0:
            paragraphs.append(text)
        else:
            paragraphs[-1] += ("" if language == "ja" else " ") + text
        last = part.end
    return language, chances.get(language, 0), len(sound) / 16000, paragraphs


def document(writer, name, sha, when, result):
    language, sure, length, paragraphs = result
    lines = ["---", f"author: {json.dumps(c.WRITERS[writer])}", f"date: {when:%Y-%m-%dT%H:%M:%SZ}",
             f"original_file: {json.dumps(name)}", f"original_sha256: {sha}",
             f"language: {language}  # {LANGUAGES[language]}, {sure:.0%} sure", f'length: "{clock(length)}"',
             "kind: raw transcript, not corrected", "---", ""]
    return "\n".join(lines) + "\n\n".join(paragraphs or ["(no speech found)"]) + "\n"


def handle_one(writer, name, model):
    source = ROOT / writer / "submit" / name
    descriptor = os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(descriptor, "rb") as handle:
        before = os.fstat(handle.fileno())
        if not stat.S_ISREG(before.st_mode):
            raise ValueError("not an ordinary file")
        if not 0 < before.st_size <= MAX_BYTES:
            raise ValueError(f"size {before.st_size} bytes is outside the limit")
        sha, when = digest(handle), dt.datetime.now(dt.timezone.utc)
        folder = ROOT / writer / "transcripts"
        target = folder / f"{safe_stem(name)}.{sha[:8]}.md"
        if os.path.lexists(target):                     # already written before an interruption
            summary = "transcript already existed"
        else:
            started = time.monotonic()
            result = recognise(model(), decode(handle))
            part = folder / f".{sha[:16]}.part"
            part.unlink(missing_ok=True)
            with open(part, "x", encoding="utf-8") as out:
                out.write(document(writer, name, sha, when, result))
                out.flush()
                os.fsync(out.fileno())
            os.link(part, target)                       # never replaces an existing file
            part.unlink()
            summary = f"{result[0]}, {clock(result[2])} of audio in {time.monotonic() - started:.0f} s"
        keep_original(writer, name, handle, sha, when)
        if signature(os.fstat(handle.fileno())) != signature(before) or signature(os.lstat(source)) != signature(before):
            raise RuntimeError("the file changed while it was being read")
        source.unlink()
    log(f"{writer}: {shown(name)} done, {summary}")


def keep_original(writer, name, handle, sha, when):
    """Copy the recording to the archive and check the copy. The caller removes the submitted one."""
    kept = ROOT / "archive" / writer / f"{when:%Y-%m}"
    kept.mkdir(parents=True, exist_ok=True)
    target = free_path(kept, f"{when:%Y%m%d-%H%M%S}-{safe_stem(name)}", Path(name).suffix.lower())
    try:
        with open(target, "xb") as out:
            handle.seek(0)
            shutil.copyfileobj(handle, out, 1 << 20)
            out.flush()
            os.fsync(out.fileno())
        with open(target, "rb") as copy:
            if digest(copy) != sha:
                raise RuntimeError("the archive copy does not match")
    except BaseException:
        target.unlink(missing_ok=True)
        raise


def main(writer):
    if writer not in c.WRITERS:
        log(f"unknown writer {shown(writer)}")
        return 2
    record = STATE / f"failed-{writer}.json"
    failures, loaded = load_failures(record), []

    def model():
        if not loaded:
            from faster_whisper import WhisperModel
            loaded.append(WhisperModel(MODEL, device="cpu", compute_type="int8", cpu_threads=THREADS,
                                       num_workers=1, local_files_only=True))
        return loaded[0]

    folder = ROOT / writer / "submit"
    names = {entry.name for entry in os.scandir(folder)}
    failures = {name: item for name, item in failures.items() if name in names}
    for name in ready(folder, failures):
        try:
            mark = signature(os.lstat(folder / name))
            handle_one(writer, name, model)
            failures.pop(name, None)
        except Exception as problem:  # one bad recording must not stop the others
            reason = f"{type(problem).__name__}: {str(problem)[:200]}"
            failures[name] = [mark, reason]
            log(f"{writer}: {shown(name)} left in place, {shown(reason)}")
    fresh = record.with_suffix(".new")
    fresh.write_text(json.dumps(failures))
    fresh.replace(record)
    return 0


if __name__ == "__main__":
    os.umask(0o007)
    sys.exit(main(sys.argv[1] if len(sys.argv) == 2 else ""))
