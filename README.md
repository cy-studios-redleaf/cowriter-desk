# Cowriter Desk

A private writing room for two authors, or a team of up to 25. Everyone writes on their own desk, and nothing joins the story until the right people have approved it.

![How a chapter joins the story: write, send to Review, the other writer decides, a two-minute wait, then it is in the story](docs/how-it-works.svg)

![The start page, with a greeting, where you left off and a writing spark](docs/start.png)

## What it does

- **Write.** Chapters and scenes, saved as you type, with earlier versions kept. If a scene changes on two devices, you get both copies.
- **Dictate.** Speech becomes text on your own computer. You can also dictate straight into a scene, a Scratchpad note, a new idea or a note on Review. Words said into one of those stay yours, even if you share your transcripts with the owner.
- **Review.** With two writers, both approve every change. After the last approval there are two minutes to pull it back, and you can ask to undo it later. Short pieces can be read in the list, and those can be approved or left out several at a time.
- **Roles.** Owner, editor, lead, writer or reader. Leads are in charge of parts of the story or kinds of record. See [Writing with more than two people](docs/TEAMS.md).
- **Story Atlas.** Characters, places, plots and timelines, made only of approved facts, each with its author and date.
- **Ask.** Search the story and get its exact words back, with the source.
- **Find story facts.** The local model reads a scene, chapter or transcript and suggests facts for the Story Atlas. Each one is the writer's own words, and it waits on Review like any other change.
- **Continuity.** The local model's checks of your scenes against the Story Atlas, in one list. It can check a whole chapter, one scene after another.
- **Import a manuscript.** Upload a whole book as one file. It is split at its chapter headings, and each chapter waits on Review.
- **Scratchpad.** Private notes that are not part of the story. Press **Keep listening** and talk for as long as you like: the words are added to the note as you go. A note can go to your own AI, and it becomes an idea only when you send it to Review.
- **Publish.** Put the approved chapters in order, then download them as a Word manuscript, an EPUB e-book, Markdown or plain text, or print them or save them as a PDF.
- **On a phone, a tablet or a computer.** On a phone, Write, Dictate, Scratchpad and Review are in a bar at the bottom, and **More** opens every other page. A tablet held upright gets the same bar with a few more pages on it. A tablet on its side, or a computer, has every page in the side bar.



Some parts are planned but not built yet, such as Prose and voice, and Kindle and print packages checked for KDP. The app shows them dimmed, marked **Coming**, and they can't be pressed.

![The writing desk, with a chapter outline on the left and a scene on the right](docs/write.png)

## Who does what

![The local model makes notes and checks facts, the two writers decide, and each writer's own AI takes the hard questions](docs/who-does-what.svg)

A small model on your own computer does the simple jobs. For harder ones, such as plot holes, Cowriter Desk makes a short prompt that you paste into your own Claude, Gemini, Copilot or ChatGPT. It shows the approximate token count first, and you can select a passage to send less. Cowriter Desk stores no API keys and sends nothing to those companies itself.

![The two helpers: a prompt for your own AI, and the local model's check against the Story Atlas](docs/helpers.png)

This picture shows a real answer from a 7B model. It found both mistakes planted in the scene (Mara cannot swim, and the bridge burned down), and it also raised a false alarm about Elias. Treat its answers as things to check. Each point must quote words that really are in your scene, or it is thrown away.

## More than two writers

![The People page, showing each person's role and what they are in charge of](docs/people.png)

[docs/TEAMS.md](docs/TEAMS.md) covers roles, who approves what, adding people, and what computer you need for 2 to 25 writers.

## Try it

You need Linux, Python 3.12 or newer, and Git.

```bash
git clone https://github.com/cy-studios-redleaf/cowriter-desk.git
cd cowriter-desk
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python demo.py
```

Open http://localhost:8399 in Chrome, Edge or Firefox. Sign in as `alex` or `sam` with `demo-password-1`. The demo uses a temporary folder and deletes it when you press Ctrl+C.

Add `--team` to try it with seven people in different roles.

If you use [Ollama](https://ollama.com), connect a model you already have:

```bash
.venv/bin/python demo.py --model qwen2.5:7b
```

Dictation and reading aloud don't work in the demo. They need a speech model (faster-whisper), a [Piper](https://github.com/OHF-Voice/piper1-gpl) voice and FFmpeg. PDF uploads need `pdftotext`.

## How it stays private

![Writers connect over a private network, a relay connects in for the local model, and there is no link to AI companies](docs/private-by-design.svg)

The picture shows the setup this app was written for. The code does its part:

- The web app never writes to the story. It asks a separate program, the editor, which checks both approvals.
- Text is always shown as text. A strict content security policy blocks inline scripts and outside sites.
- Passwords are stored as Argon2 hashes, and repeated wrong guesses are slowed down.
- The relay connects in to fetch questions, so Cowriter Desk needs no way out to your network.

To let writers in from anywhere without opening your router, follow [Set up private access with Tailscale](docs/VPN-SETUP.md). It walks through our own setup, with the private details replaced.

The rest depends on how you install it. **This repository has no installer.** Before you use it for real, run each program under its own system account, give only the editor write access to the story, put the app behind HTTPS on a private network, and set up backups. Don't put it on the open internet.

## What's in here

| Path | What it is |
|---|---|
| `app/web.py`, `app/static/` | The web app |
| `app/editor.py` | Approvals, history and filing |
| `app/people.py` | Lists and adds people, and hands over ownership |
| `app/intake.py` | Reads uploaded documents safely, and splits a whole manuscript into chapters |
| `app/book.py` | Makes Word and EPUB files from the approved chapters. It only reads the story |
| `app/transcribe.py`, `app/voice.py` | Speech to text, and text to speech |
| `app/librarian.py` | Splits long text into single ideas, using a small model |
| `app/helper.py`, `assistant/relay.py` | The two ends of the link to the local model |
| `demo.py` | The demo |
| `tests/` | `test_app.py`, `test_people.py` and `test_transcribe.py`. Run each with `python` |

Without a project file, there are two writers, `alex` and `sam`. To use your own names, make a project file as described in [docs/TEAMS.md](docs/TEAMS.md). The parts of the story are listed in `app/common.py`.

All names, places and story text here are made up.

This project was first published as Rewind. System paths, service names and settings in the code still start with `rewind`.

## Credits

- **[@maplelionrs-lgtm](https://github.com/maplelionrs-lgtm)**: co-developer and co-author.
- **[@cy-studios-redleaf](https://github.com/cy-studios-redleaf)**: co-developer and co-author.
- The writing desk and Story Atlas were inspired by ENJIN Writer, also by [@maplelionrs-lgtm](https://github.com/maplelionrs-lgtm). No ENJIN Writer code is included here.

## Licence

[MIT](LICENSE). Models, voices and libraries you install have their own licences.
