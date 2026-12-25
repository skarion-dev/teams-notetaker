# Teams notetaker and Cortex

Two parts share this repository.

- **Notetaker** (`notetaker.py`, `deploy/`): a [Vexa](https://github.com/Vexa-ai/vexa) bot that joins a Microsoft
  Teams meeting only when someone pastes its link, with Pause, Resume and Leave, and keeps the transcript.
- **Cortex** (`cortex/`): stores communications, links them to candidates, and supports review, commitments and search.
  People can sign in with Microsoft, with roles and access per candidate, once that is set up.

```mermaid
flowchart LR
  T[Teams meeting] <--> V[Vexa bot]
  V -->|audio| R[pause relay in notetaker.py]
  R --> W[Whisper speech model]
  V --> D[(Vexa database)]
  P[notetaker page] -->|join, pause, leave| V
  D -->|transcripts| P
  D -.->|finished meeting text, only when switched on| C[Cortex API]
  C --> S[(Cortex data volume)]
  K[Cortex worker] <--> S
```

The only link between the two is that the notetaker can send the text of a finished meeting to Cortex. No audio is
sent. More in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Status

| Part | State |
|---|---|
| Notetaker | In use. The changes that add sending to Cortex have been tested with stand-ins, not on a real meeting. |
| Cortex | Built and tested on synthetic data. Not live. Off unless switched on. No real speech or language model and no live Microsoft Graph has been tried. |

What is and is not verified is listed in [docs/PLAN.md](docs/PLAN.md).

## Repository layout

| Path | What it is |
|---|---|
| `notetaker.py` | The notetaker page, the pause relay and the sending to Cortex. Python standard library only. |
| `deploy/` | The server: compose file, setup and deploy scripts, the Teams fixes for Vexa's bot, `check.py`. |
| `cortex/` | Cortex: API, web page, worker, Graph polling, desktop dictation, scripts and tests. See [cortex/README.md](cortex/README.md). |
| `test_notetaker.py`, `test_deploy.py` | Tests for the notetaker and the deploy script. |
| `.github/workflows/ci-cd.yml` | Tests, then deploy. |
| `docs/` | [Developer guide](docs/DEVELOPER_GUIDE.md), [plan](docs/PLAN.md), [architecture](docs/ARCHITECTURE.md), [operations](docs/OPERATIONS.md). |

**Developing, or connecting Microsoft Graph?** Start with the [developer guide](docs/DEVELOPER_GUIDE.md).

## Use the notetaker

1. Open the notetaker page and sign in. Whoever runs the server gives you the address and the sign-in.
2. Paste the meeting link, press **Add to meeting**, and admit the bot in Teams if it waits in the lobby.
3. **Pause** stops transcription and **Resume** starts it again. What is said while paused is not transcribed.
4. Press **Leave meeting** when done. Each meeting's text stays under **Saved transcripts**, newest first: open one to
   read it, press **Download .txt**, or press **Delete** to remove its text for good. When sending to Cortex is on, a meeting is also marked **Sent to Cortex** or
   **Refused by Cortex**.

Tell the people in the meeting that it is being transcribed. Do not connect a calendar to Vexa: that is what would make
it join meetings by itself.

## If something goes wrong

| Problem | What to do |
|---|---|
| Page does not load | On the server, run `docker compose ps` in `~/teams-notetaker/deploy`, and check that the service that publishes the page to the web is running. |
| "Paste a Microsoft Teams meeting link" | Outlook may have wrapped the link in a `safelinks` address. Copy it from Teams. |
| Status goes back to "Not in a meeting" | The bot could not get in. Check the link, or whether the host's organisation blocks bots. |
| In the meeting but no text | Wait for "Transcribing" in the status line. The model is English only. |
| Text arrives late | Speech is processed on the server's own processor. It lags when the server is busy; `base.en` is faster (see below). |
| A name is spelled wrong | Add it to `NAMES` in `.env`, then run `docker compose up -d notetaker`. |

### "Unverified bot" and Admit

Teams labels the notetaker "Unverified". An organisation cannot verify a bot: only the bot's maker can register it
with Microsoft. Press **Admit**. An admin can switch detection off for a meeting policy (Teams admin center,
Meetings, Meeting policies, *Manage external bots and their access to meetings*), which applies to every external bot.

The notetaker joins as a guest, so it has no profile picture either. A Teams account of its own would give it one,
but that needs a licence and a signed-in join, which Vexa has for Google Meet and Zoom but not for Teams.

## The Teams join fixes

`deploy/vexa.Dockerfile` adds two fixes to Vexa's bot. Both were needed for Teams in December 2026.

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
growing: a title with the date and time, the start time, the meeting's number in Vexa, and each line with its time and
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

The code is in `skarion-dev/teams-notetaker`. Every push and pull request runs the tests. A push to `main` that passes
all of them, Cortex's included, is put on the server by `deploy/ci-deploy.sh`. It changes nothing while the notetaker
is in a meeting, and it fails the run if the page does not come back up. If only Cortex fails, the notetaker is still
deployed and the run is marked failed. To run it again: Actions, CI/CD, **Run workflow**. Do not add the notetaker to
a meeting while a deploy is running.

GitHub holds one secret, `DEPLOY_SSH_KEY`. On the server that key can run the deploy script and nothing else. What is
merged to `main` is run on the server, so treat write access to `main` as access to the server. `deploy/publish.sh`
creates the key (run it again to replace it). To cut GitHub off, delete the line ending `github-actions-notetaker` from
`~/.ssh/authorized_keys` on the server.

`.env` (passwords and tokens) stays on the server only. Do not add it to the repository. This repository is public: no
server details, credentials or real people's data go in it.

## Manage it (on the server, in `~/teams-notetaker/deploy`)

| Do | Command |
|---|---|
| See status | `docker compose ps` |
| See errors | `docker compose logs --tail 50 vexa notetaker` |
| See Cortex errors | `docker compose logs --tail 50 cortex-api cortex-worker` |
| Turn off | `docker compose stop` |
| Turn on | `docker compose start` |
| Remove, keeping data | `docker compose down` |
| Change the speech model | set `WHISPER_MODEL` in `.env`, then `docker compose up -d whisper` |
| Names to listen for | set `NAMES` in `.env` (comma separated, keep it short), then `docker compose up -d notetaker` |

The speech model is `Systran/faster-whisper-small.en`. `Systran/faster-whisper-base.en` answers about 2.5 times
sooner and makes more mistakes: on six noisy computer-voice clips, 8% of words were wrong with `small.en` and 11%
with `base.en`, both with names and silence skipping.

## Limits

- One meeting at a time.
- A few seconds of text are lost around each pause.
- The notetaker does not save audio. The transcript is kept in Vexa's database on the server.
- Vexa saves raw meeting audio for its own debugging by default, even with recording off.
  `deploy/setup.sh` switches that off, so run it again after any reinstall or upgrade.
- Every container is memory-capped.
- The notetaker's speech model understands English only.
- Cortex has a shared administrator token: whoever has it can read and delete everything. Per-person sign-in is built
  but not tried against a real tenant, and there is no HTTPS address for it. No real candidate data goes into Cortex on
  a shared address until the [gates](cortex/docs/SECURITY.md) are met.
- Deleting something in Cortex does not delete the notetaker's own copy of the transcript.

## Test

GitHub runs these. From the repository root:

```bash
python3 -m unittest -v
node --test deploy/test_teams_patch.cjs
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
notetaker container. It presses Pause and Resume, so run it only when no meeting is on. With a short `speech.wav` in the
deploy folder:

```bash
docker compose cp check.py notetaker:/tmp/check.py
docker compose cp speech.wav notetaker:/tmp/speech.wav
docker compose exec notetaker python /tmp/check.py /tmp/speech.wav
```
