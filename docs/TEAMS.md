# Writing with more than two people

Cowriter Desk starts with two writers who both approve everything. It can hold up to 25 people, with roles, for a shared world, a series or an anthology.

![The People page, showing each person's role and what they are in charge of](people.png)

Try it with made-up people:

```bash
.venv/bin/python demo.py --team
```

## Roles

| Role | Can do |
|---|---|
| **Owner** | Runs the project, gives out roles, and may approve anything. There is one owner, who confirms with a second password. |
| **Editor** | Writes, and may approve anything. |
| **Lead** | Writes, and approves the areas they are in charge of: parts of the story, kinds of record, or both. For example, "every character", or "plots in the prequel". |
| **Writer** | Writes, and sends work to Review. |
| **Reader** | Reads the story and what is waiting for approval. Can't change anything. |
| **Left the project** | Can't sign in. Their name stays on what they wrote. |

## Who must approve what

The owner picks one of these on the People page:

- **Every writer approves every piece.** Best for two or three people. One person away stops everything.
- **The author, and whoever is in charge.** The author sends it, then a lead for that area, an editor or the owner approves it. You can ask for up to five approvals from the people in charge.

These hold either way:

- Nobody can approve their own work alone, not even the owner.
- An edit clears earlier approvals. The author must approve the new words too.
- If someone's role changes during the two-minute wait, the piece stops and asks again.
- Each writer's desk is private, including from the owner.

## Splitting up a big project

One way to divide a long series between twelve people:

| Person | Role | In charge of |
|---|---|---|
| 1 | Owner | the whole series |
| 2 | Editor | the final read of everything |
| 3 | Lead | characters |
| 4 | Lead | timeline |
| 5 | Lead | world, places, economies and ecosystems |
| 6, 7 | Lead | one part of the story each |
| 8 to 11 | Writer | |
| 12 | Reader | a test reader |

Give each important area two leads, so a holiday doesn't hold up the others.

## Adding someone

On the story computer, as an account that may write the project file:

```bash
python3 app/people.py add mia "Mia Example"
python3 app/people.py list
```

Then:

1. Give Mia's folder the same permissions as another writer's folder.
2. Start Mia's own services: `intake.py mia`, and `transcribe.py mia` and `voice.py mia` if you use sound.
3. Make a starter password: `sudo rewind-starter-guide mia`
4. Share the computer with Mia, as in [VPN-SETUP.md](VPN-SETUP.md).
5. Choose Mia's role on the People page.

When a third writer joins, approval changes to "the author, and whoever is in charge". You can change it back.

## The project file

The project file is `/var/lib/rewind-project/project.json`, or wherever `REWIND_PROJECT` points. With no file there, the app uses two example writers, `alex` and `sam`. To start with your own names, write it yourself:

```json
{
  "approvals": "everyone",
  "approvals_needed": 1,
  "people": {
    "robin": {"name": "Robin Example", "role": "owner"},
    "jo": {"name": "Jo Example", "role": "writer"}
  }
}
```

The approval service must be able to write it, and the other services must be able to read it. To hand the project to someone else, run `people.py owner mia`, then change the approval password.

## What computer you need

| People writing | Processor | Memory | Free disk | Notes |
|---|---|---|---|---|
| 2 | 2 cores | 4 GB | 40 GB | Any laptop from the last ten years |
| 3 to 5 | 4 cores | 8 GB | 100 GB SSD | |
| 6 to 12 | 4 cores | 16 GB | 250 GB SSD | Use a network cable instead of Wi-Fi |
| 13 to 25 | 8 cores | 16 to 32 GB | 500 GB SSD | Cable, battery backup, and backups on a second computer |

**What we measured.** We ran 25 simulated writers at once for 42 seconds on a 2019 laptop processor (Intel i5-8365U, 4 cores), with a 600,000-word story and 600 Story Atlas records. There were no errors.

| Action | Typical | Slowest 5% |
|---|---|---|
| Save a scene | 0.02 s | 0.08 s |
| Open Review | 0.05 s | 0.1 s |
| Search the story | 0.1 s | 2 s (each person's first search builds their index) |
| Sign in, all 25 at the same moment | 1.3 s | 1.9 s |

The web app used up to 550 MB of memory and most of one processor core. The approval service used 23 MB. The writing side is light, so the table leaves room for what we didn't measure at this size:

- **Dictation** is the heavy part. Recordings are turned into text on the processor, so several long ones at once will queue. For more than five people who dictate daily, use 8 cores or a second computer.
- **Sorting text into ideas** can take up to 4.6 GB of memory while it runs.
- **Sound files** fill the disk. An hour of dictation is about 22 MB, but uploads can be up to 500 MB each. The app stops accepting work when less than 10 GB is free.
- **The local AI helper** answers one question at a time. Up to 5 people can share a graphics card with 8 GB of memory. For more, plan on 16 GB or more, or let people use their own AI. These AI figures are estimates.

## Tailscale for a team

Sharing one computer with each writer, as in our guide, keeps them out of the rest of your network at any team size. If you'd rather add people to your own tailnet as members, check the user limit and price of your plan on [Tailscale's pricing page](https://tailscale.com/pricing) first, and write access rules for them.

`autogroup:shared` covers everyone you share with, so the one rule in the guide works for the whole team. Go through the list of shares whenever someone leaves.

## Limits

- 25 people. This is set in `app/common.py`, and nothing larger has been tested.
- One project for each installation.
- Two people can't type in the same scene at once. Each person writes on their own desk, and Review brings the work together.
