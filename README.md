# Teams notetaker

A Vexa bot that joins a Teams meeting only when someone pastes its link, with Pause, Resume and Leave.
It runs on the OVH VPS in `~/teams-notetaker`.

## Use it

1. Open https://notetaker.skarion.com.

2. The user name is `skarion`. Show the password with:

   ```bash
   ssh ubuntu@40.160.139.188 "grep PANEL_PASSWORD teams-notetaker/deploy/.env"
   ```

3. Paste the meeting link, press **Add to meeting**, and admit the bot in Teams if it waits in the lobby.

4. Press **Leave meeting** when done. Every meeting's text stays under **Saved transcripts**, newest first: open one
   to read it, or press **Download .txt**.

Do not connect a calendar to Vexa: that is what would make it join meetings by itself.

## If something goes wrong

| Problem | What to do |
|---|---|
| Page does not load | On the server, run `docker compose ps` in `~/teams-notetaker/deploy`, and check `docker ps` shows `skarion-mcp-tunnel`. |
| "Paste a Microsoft Teams meeting link" | Outlook may have wrapped the link in a `safelinks` address. Copy it from Teams. |
| Status goes back to "Not in a meeting" | The bot could not get in. Check the link, or whether the host's organisation blocks bots. |
| In the meeting but no text | Wait for "Transcribing" in the status line. The model is English only. |
| Text arrives late | Speech is processed on the server's own processor. It lags when the server is busy; `base.en` is faster (see below). |
| A name is spelled wrong | Add it to `NAMES` in `.env`, then run `docker compose up -d notetaker`. |

## "Unverified bot" and Admit

Teams labels the notetaker "Unverified". An organisation cannot verify a bot: only the bot's maker can register it
with Microsoft. Press **Admit**. An admin can switch detection off for a meeting policy (Teams admin center,
Meetings, Meeting policies, *Manage external bots and their access to meetings*), which applies to every external bot.

The notetaker joins as a guest, so it has no profile picture either. A Teams account of its own would give it one,
but that needs a licence and a signed-in join, which Vexa has for Google Meet and Zoom but not for Teams.

## The Teams join fixes

`deploy/vexa.Dockerfile` adds two fixes to Vexa's bot. Both were needed for Teams in December 2026.

`deploy/teams-patch.cjs` stops the bot being dropped a few seconds after **Admit**. When the server updated the
call, Teams' code replied with the parts in a different order, and the server ended the call ("Invalid (or
unexpected) media offered ... in SDP answer"). The patch puts the order back before the reply is sent, and logs
`[teams-patch]` when it does.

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

## Limits

- One meeting at a time.
- A few seconds of text are lost around each pause.
- Audio is not saved. The transcript is kept in Vexa's database on the server.
- Vexa saves raw meeting audio for its own debugging by default, even with recording off.
  `deploy/setup.sh` switches that off, so run it again after any reinstall or upgrade.
- The server is short on memory. These containers are capped and are stopped first if it runs out.

## The web address

`notetaker.skarion.com` goes through the existing Cloudflare tunnel `skarion-mcp-vps` to `127.0.0.1:18500`.
No port is open on the server, and the password is the only thing protecting the page.
To take it offline, remove that hostname from the tunnel and delete its DNS record in Cloudflare.

## Manage it (on the server, in `~/teams-notetaker/deploy`)

| Do | Command |
|---|---|
| See status | `docker compose ps` |
| See errors | `docker compose logs --tail 50 vexa notetaker` |
| Turn off | `docker compose stop` |
| Turn on | `docker compose start` |
| Remove, keeping data | `docker compose down` |
| Change the speech model | set `WHISPER_MODEL` in `.env`, then `docker compose up -d whisper` |
| Names to listen for | set `NAMES` in `.env` (comma separated, keep it short), then `docker compose up -d notetaker` |

The speech model is `Systran/faster-whisper-small.en`. `Systran/faster-whisper-base.en` answers about 2.5 times
sooner and makes more mistakes: on six noisy computer-voice clips, 8% of words were wrong with `small.en` and 11%
with `base.en`, both with names and silence skipping.

## Deploy from GitHub

The code is in `skarion-dev/teams-notetaker`. Every push and pull request runs the tests; a push to `main` that passes
them is then put on the server by `deploy/ci-deploy.sh`. It changes nothing while the notetaker is in a meeting, and it
fails the run if the page does not come back up. To run it again: Actions, CI/CD, **Run workflow**.

GitHub holds one secret, `DEPLOY_SSH_KEY`. On the server that key can run the deploy script and nothing else, but the
deployed code controls Docker: **anyone who can push to `main` can control the server.** `deploy/publish.sh` creates
the key (run it again to replace it). To cut GitHub off, delete the line ending `github-actions-notetaker` from
`~/.ssh/authorized_keys` on the server.

`.env` (passwords and tokens) stays on the server only. Do not add it to the repository.

## Test

- On your computer (GitHub runs the same): `python3 -m unittest -v` and `node --test deploy/test_teams_patch.cjs`
- On the server: `deploy/check.py` sends a speech clip through the relay (instructions at the top of the file).
