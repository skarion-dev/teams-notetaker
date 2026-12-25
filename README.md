# Teams notetaker and Cortex

Two parts share this repository.

- **Notetaker** (`notetaker.py`, `deploy/`): a [Vexa](https://github.com/Vexa-ai/vexa) bot that joins Microsoft Teams
  meetings and keeps their transcripts, with Pause, Resume and Leave. It joins a pasted link and, when set up, the
  meetings of a calendar and the meetings people in your organisation start. It can also save each call's audio and
  transcript to SharePoint, filed by candidate.
- **Cortex** (`cortex/`): stores communications, links them to candidates, and supports review, commitments and search.
  People can sign in with Microsoft, with roles and access per candidate, once that is set up.

```mermaid
flowchart LR
  M[Microsoft 365 chats] -.->|meeting started| P[notetaker page]
  I[calendar link] -.-> V
  T[Teams meeting] <--> V[Vexa bot]
  V -->|audio| R[pause relay in notetaker.py]
  R --> W[Whisper speech model]
  R -->|meeting audio| B[bilingual.py: Bangla rewrite and recording]
  V --> D[(Vexa database)]
  P -->|join, pause, leave| V
  D -->|transcripts| P
  B -->|rewritten transcripts| P
  D -.->|finished meeting text, only when switched on| C[Cortex API]
  B -.->|recording, only when switched on| A[archive.py]
  D -.->|transcripts| A
  A -.-> SP[SharePoint site]
  C --> S[(Cortex data volume)]
  K[Cortex worker] <--> S
```

The only link between the two is that the notetaker can send the text of a finished meeting to Cortex. No audio is
sent to Cortex. More in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Status

| Part | State |
|---|---|
| Notetaker | In use. The private meeting lists, several meetings at once and sending to Cortex have not been tried on real meetings. |
| Saving to SharePoint | Built. Off until switched on. Tested against a stand-in only, never a real Microsoft tenant. |
| Cortex | Built and tested on synthetic data. Not live. Off unless switched on. No real speech or language model and no live Microsoft Graph has been tried. |

What is and is not verified is listed in [docs/PLAN.md](docs/PLAN.md).

## Repository layout

| Path | What it is |
|---|---|
| `notetaker.py` | The notetaker page, the pause relay, joining and the sending to Cortex. Python standard library only. |
| `deploy/` | The server: compose file, setup and deploy scripts, joining from Microsoft 365 (`org_meetings.py`), the private meeting lists (`privacy.py`), the Bangla rewrite and the recording (`bilingual.py`), saving to SharePoint (`archive.py`), the changes to Vexa's bot, `check.py`. |
| `cortex/` | Cortex: API, web page, worker, Graph polling, desktop dictation, scripts and tests. See [cortex/README.md](cortex/README.md). |
| `test_*.py`, `deploy/test_*.cjs` | Tests for the notetaker, saving to SharePoint, the recording and rewrite, the joining, the lists, the deploy scripts and the bot changes. |
| `.github/workflows/ci-cd.yml` | Tests, then deploy. |
| `graphify-out/` | A map of the code: [report](graphify-out/GRAPH_REPORT.md), `graph.html` to look at, `graph.json` for tools. See [Code map](docs/DEVELOPER_GUIDE.md#code-map). |
| `docs/` | [Developer guide](docs/DEVELOPER_GUIDE.md), [plan](docs/PLAN.md), [architecture](docs/ARCHITECTURE.md), [operations](docs/OPERATIONS.md). |

**Developing, or connecting Microsoft Graph?** Start with the [developer guide](docs/DEVELOPER_GUIDE.md).

## Use the notetaker

Open the notetaker page and sign in. Whoever runs the server gives you the address and the sign-in. The password is
`PANEL_PASSWORD` in `deploy/.env` on the server; to change it, edit that line and run `docker compose up -d notetaker`.
In Teams the bot is called "Skarion Notetaker".

It joins a meeting in one of three ways:

| Way | What to do | What it joins |
|---|---|---|
| A pasted link | Paste the meeting link and press **Add to meeting** | That meeting, always |
| People start a meeting | Under **Join meetings automatically**, connect an app in your Microsoft 365 (the steps are on the page; an administrator approves it) | Teams meetings, also Meet now, that someone in your organisation organises or starts |
| A calendar | Under **Also join meetings on your calendar**, paste the calendar's ICS link | Meetings in that calendar with a meeting link, also ones another company runs |

The last two leave out [private meetings](#meetings-it-never-joins-by-itself). Calls without a meeting chat, such as
one-to-one calls, are not joined by the Microsoft 365 way. Before connecting it, read
[Protect the Microsoft access](docs/OPERATIONS.md#protect-the-microsoft-access).

- Admit the bot in Teams if it waits in the lobby.
- Each meeting it is in has its own **Pause**, **Resume** and **Leave meeting**. What is said while paused is not
  transcribed.
- It is in one meeting at a time unless the server is set up for more, see
  [Several meetings at once](docs/OPERATIONS.md#several-meetings-at-once).
- The live text is English only. After a meeting where someone spoke Bangla, the transcript is rewritten in Bangla and
  English and replaces the live one. This waits until no meeting is on, and needs two models on the server
  (`deploy/bilingual.py`).
- Each meeting's text stays under **Saved transcripts**, newest first: open one to read it, press **Download .txt**, or
  press **Delete** to remove its text from the server for good. When sending to Cortex is on, a meeting is also marked
  **Sent to Cortex** or **Refused by Cortex**.

Tell the people in your meetings that they are transcribed, and recorded and stored if saving is on. Connect a
calendar only on the notetaker page, not in Vexa itself: the page is what leaves private meetings out.

## Meetings it never joins by itself

The page has two lists. Change them and press **Save**.

- **Words in the title.** Until you save your own, they are: hr, human resources, legal, private, confidential,
  disciplinary, grievance, performance review, termination, payroll. A word or phrase matches whole words only, in any
  case.
- **People or departments.** One email address or department name per line. Empty until you add some. Departments are
  the ones in your Microsoft directory.

| Way of joining | How it judges |
|---|---|
| People start a meeting | The title, then who organises it, who started it and who is in its chat. A listed person's own chat list is not read. If who is in the chat cannot be read, it does not join. |
| A calendar | The title, and the email addresses of attendees where the calendar gives them. Departments are not judged. |
| A pasted link | Not judged. It is always joined. |

Limits:

- A Meet now without a title cannot be judged by its title.
- From a calendar link usually only the title is known.
- A word can leave out more than you want. With the default word "hr", an "HR interview" with a candidate is left out
  too. Paste its link, or change the list.
- Someone added to the chat after the notetaker joined is not noticed.
- If the file holding the lists cannot be read, nothing is joined by itself until the lists are saved again.
- Anyone in a meeting can still remove the notetaker from it.

## Save calls to SharePoint

Off until you turn it on under **Save calls to SharePoint** on the notetaker page
([setup](docs/OPERATIONS.md#turn-on-saving-to-sharepoint)). From then on each finished call is saved once to one
SharePoint site:

| Where | What |
|---|---|
| `Calls/2026/2026-12-24 1430 Interview Jane Doe (17)/` | `audio.m4a` (or `audio.wav`) and `transcript.txt` |
| `Candidates/Jane Doe/` | A `.url` link to that folder, one for each call about this person. The files are not copied. |

- **Candidates.** Enter them on the page, one per line, `Name, other spelling`. Cortex is not needed. A name of two
  words or more that is in the meeting's title, or is a speaker's name, files the call by itself.
- **Unclear names.** A first name, a name only said aloud, or one that two candidates share is not filed. Under
  **Saved transcripts** the call asks **About X?** Press **Yes** or **No**. You can also **Remove** a candidate or
  **Add candidate**. Once you have decided, automatic matching leaves that call alone.
- **Later names.** Saving the list also matches earlier saved calls that are filed under nobody and not reviewed.
- **On the page.** A stored call has **Open in SharePoint**, and says so while it is saving or has no audio.
- **Paused** speech is in neither the recording nor the transcript.

Private meetings are never joined automatically, so they are not saved; a pasted link is always joined and saved.

## If something goes wrong

| Problem | What to do |
|---|---|
| Page does not load | On the server, run `docker compose ps` in `~/teams-notetaker/deploy`, and check that the service that publishes the page to the web is running. |
| "Paste a Microsoft Teams meeting link" | Outlook may have wrapped the link in a `safelinks` address. Copy it from Teams. |
| Status goes back to "Not in a meeting" | The bot could not get in. Check the link, or whether the host's organisation blocks bots. |
| In the meeting but no text | Wait for "Transcribing" in the status line. The live text is English only. |
| A call is not in SharePoint | See [failures](docs/OPERATIONS.md#recover-from-failures). Calls from before switch-on are never saved. |
| It did not join by itself | Read the Microsoft or calendar line on the page: it shows problems and how many private meetings were left out. It may have been in as many meetings as it can be. Paste the link. |
| Bangla was not rewritten | It waits until no meeting is on. See [Bangla rewrite](docs/OPERATIONS.md#bangla-rewrite). |
| Text arrives late | Speech is processed on the server's own processor. It lags when the server is busy; `base.en` is faster (see below). |
| A name is spelled wrong | Add it to `NAMES` in `.env`, then run `docker compose up -d notetaker bangla`. |

### "Unverified bot" and Admit

Teams labels the notetaker "Unverified". An organisation cannot verify a bot: only the bot's maker can register it
with Microsoft. Press **Admit**. An admin can switch detection off for a meeting policy (Teams admin center,
Meetings, Meeting policies, *Manage external bots and their access to meetings*), which applies to every external bot.

The notetaker joins as a guest, so it has no profile picture either. A Teams account of its own would give it one,
but that needs a licence and a signed-in join, which Vexa has for Google Meet and Zoom but not for Teams.

## The Teams join fixes

`deploy/vexa.Dockerfile` adds two Teams fixes to Vexa's bot, both needed in December 2026. It also has each bot send
its meeting's number with its audio (`deploy/which-meeting.cjs`), so that several meetings are kept apart.

`deploy/teams-patch.cjs` stops the bot being dropped a few seconds after **Admit**. When the server updated the
call, Teams' code replied with the parts in a different order, and the call was ended ("Invalid (or unexpected) media
offered ... in SDP answer"). The patch puts the order back before the reply is sent, and logs `[teams-patch]` when it
does.

`deploy/teams-fix.js` runs in the bot's browser. It:

- keeps Teams' "video layers allocation" settings off, and leaves out any other entry that clashes, so **Admit**
  does not hang on "admitting";
- stands in the Skarion mark for the missing camera, so Teams does not push the bot into "without audio or video".
  The shapes are in `mark`. **Teams does not show it yet:** its server refuses the bot's video, most likely because
  this Chromium has no H.264 (not proven). People see a generic bot icon instead;
- writes the call connection's state, and calling requests Teams refuses, to the bot's log as `[teams-fix]` lines.

Bot logs: `docker compose exec vexa ls /tmp/vexa-workloads` (lost when the container is rebuilt).
After changing Vexa's version, run `deploy/setup.sh`; the build fails if the fixes no longer fit.

### If Teams changes and the bot is dropped again

Turn on the recorder, reproduce it once in a test meeting, and turn it off:

```bash
docker compose exec vexa touch /tmp/teams-debug
```

It writes `/tmp/vexa-workloads/debug-*.jsonl` with every call message, including the reason the server gives when
it ends a call (`callEnd.phrase`). The file holds session tokens, so keep it in the container and delete it after:

```bash
docker compose exec vexa sh -c "rm -f /tmp/teams-debug /tmp/vexa-workloads/debug-*.jsonl"
```

## Turn Cortex on and off

Read [docs/OPERATIONS.md](docs/OPERATIONS.md) first. In short:

1. Deploy this code once. Cortex stays off.
2. Add two lines to `deploy/.env` on the server:

   ```
   COMPOSE_PROFILES=cortex
   CORTEX_NOTICE=confirmed
   ```

   `CORTEX_NOTICE=confirmed` is your statement that the people in your meetings are told about, and have authorised,
   transcription and processing. Without it Cortex can run but no meeting is sent to it.
3. Run the deploy again (Actions, CI/CD, **Run workflow**).

**What is sent.** Only meetings that begin after sending was switched on, once the bot has left and the text has stopped
growing, after any Bangla rewrite: a title with the date and time, the start time, the meeting's number in Vexa, and each line with its time and
speaker name. No audio, no meeting link. Words spoken while paused are not in the transcript, so they are not sent.
Meetings held while sending is off are never sent later.

**Reaching Cortex.** It is published only to the server itself, on port 18600. From your own computer, open a tunnel,
where `SERVER` is however you normally log in to the server, and then open http://127.0.0.1:18600:

```bash
ssh -L 18600:127.0.0.1:18600 SERVER
```

Use the administrator token (`CORTEX_ADMIN_TOKEN`), which setup generates the first time Cortex is on. For each person
to sign in as themselves, see [Turn on sign-in](docs/OPERATIONS.md#turn-on-sign-in); through a tunnel the address is
then http://localhost:18600.

**What Cortex on the server cannot do.** It takes text only: there is no speech recognition, so uploaded audio fails
with a message saying so. Translation and commitment extraction need a language model, and none is installed.

**Off.** Remove the two lines and run the deploy again. The Cortex containers are removed and their data is kept.

## Deploy from GitHub

The code is in `skarion-dev/teams-notetaker`. Every pull request and every push to `main` runs the tests. A push to
`main` that passes all of them is put on the server by `deploy/ci-deploy.sh`. If any test fails, Cortex's included,
nothing is deployed.

- It changes nothing if the notetaker is in a meeting when it starts. It looks only once, and if the page does not
  answer it goes ahead. The notetaker can join by itself during a deploy, so deploy when no meeting is on or about to
  start.
- It fails the run if the page does not come back up.
- If Cortex does not build or start on the server, the notetaker is still deployed and the run is marked failed.
- To run it again: Actions, CI/CD, **Run workflow**.

GitHub holds one secret, `DEPLOY_SSH_KEY`. On the server that key can run the deploy script and nothing else. What is
merged to `main` is run on the server, so treat write access to `main` as access to the server. `deploy/publish.sh`
creates or replaces the key. It also pushes your local `main` and starts a deploy, so run it from an up-to-date `main`
when no meeting is on. To cut GitHub off, delete the line ending `github-actions-notetaker` from
`~/.ssh/authorized_keys` on the server.

`.env` (passwords and tokens) stays on the server only. Do not add it to the repository. This repository is public: no
credentials or real people's data go in it, and no more server details. The server's address is already in the deploy
files.

## Manage it (on the server, in `~/teams-notetaker/deploy`)

| Do | Command |
|---|---|
| See status | `docker compose ps` |
| See errors | `docker compose logs --tail 50 vexa notetaker` |
| See Cortex errors | `docker compose logs --tail 50 cortex-api cortex-worker` |
| Turn off | `docker compose stop` (the next deploy starts it again) |
| Turn on | `docker compose start` |
| Remove, keeping data | `docker compose down` |
| Change the speech model | set `WHISPER_MODEL` in `.env`, then `docker compose up -d whisper bangla` |
| Names to listen for | set `NAMES` in `.env` (comma separated, keep it short), then `docker compose up -d notetaker bangla` |

The speech model is `Systran/faster-whisper-small.en`. `Systran/faster-whisper-base.en` answers about 2.5 times
sooner and makes more mistakes: on six noisy computer-voice clips, 8% of words were wrong with `small.en` and 11%
with `base.en`, both with names and silence skipping.

## Limits

- One meeting at a time unless `MAX_MEETINGS` is raised (1 to 5). All meetings share one speech model.
- The same meeting could get two bots when one was joined by a short `/meet/` link and the other by the long link, and
  their titles differ or the link was pasted by hand.
- A few seconds of text are lost around each pause.
- Meeting audio is kept on the server until the Bangla rewrite has looked at it. With saving off it is then deleted.
  With saving on it is deleted once a recording has been made, and the recording is kept on the server until SharePoint
  has it. Audio older than a day is not rewritten. Paused speech is blanked.
- Transcripts are kept in Vexa's database, rewritten ones beside the notetaker's state, until someone deletes them.
- Everyone who can open the SharePoint site can read and hear every call. Choose the site's members to match.
- **Delete** on the notetaker page leaves the SharePoint copy. Delete that in SharePoint.
- Nothing from before saving was switched on is stored, also not later.
- Vexa saves raw meeting audio for its own debugging by default, even with recording off.
  `deploy/setup.sh` switches that off, so run it again after any reinstall or upgrade.
- Every container is memory-capped.
- The live speech model understands English only. Bangla is written only after the meeting.
- Everyone who uses the notetaker page shares one sign-in.
- Cortex has a shared administrator token: whoever has it can read and delete everything. Per-person sign-in is built
  but not tried against a real tenant, and there is no HTTPS address for it. No real candidate data goes into Cortex on
  a shared address until the [gates](cortex/docs/SECURITY.md) are met.
- Deleting something in Cortex does not delete the notetaker's own copy of the transcript, and the other way round.

## Test

GitHub runs these. From the repository root:

```bash
pip install numpy av   # without them the recording tests are skipped
python3 -m unittest -v
node --test deploy/test_teams_patch.cjs deploy/test_which_meeting.cjs
```

Cortex, in its own environment (Python 3.11 is what its image runs):

```bash
cd cortex
python -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt ruff
ruff check .
python -m pytest
```

On the server, `deploy/check.py` sends a speech clip through the relay and checks Pause and Resume. It runs inside the
notetaker container. It presses Pause and Resume for every meeting, so run it only when no meeting is on. With a short `speech.wav` in the
deploy folder:

```bash
docker compose cp check.py notetaker:/tmp/check.py
docker compose cp speech.wav notetaker:/tmp/speech.wav
docker compose exec notetaker python /tmp/check.py /tmp/speech.wav
```
