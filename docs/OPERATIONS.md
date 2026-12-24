# Operations

Commands run on the server in `~/teams-notetaker/deploy` unless said otherwise. None of this has been done on the
server yet. The Cortex backup, restore and turn-off commands were run once on a development machine with the deploy
compose file.

## First deploy of this change (Cortex off)

1. Check that `.env` on the server has no `COMPOSE_PROFILES` line.
2. Merge to `main` when no meeting is on. CI must pass, Cortex's tests included, or nothing is deployed.
3. The server runs the deploy script it already has, which copies `notetaker.py` and `deploy/` only. The new script is
   part of `deploy/`, so `cortex/` arrives with the next deploy, not this one.

Then check:

- The run in Actions ends with `deployed`.
- `docker compose ps` shows `notetaker`, `postgres`, `vexa` and `whisper` running, and no Cortex service.
- `curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:18500/` prints `401`.
- In a test meeting: join, speak, pause, speak, resume, leave. The saved transcript has no words from the pause.

## Turn Cortex on

It takes a deploy after the first one, so that the code is on the server.

1. Check the room for it: `free -h` and `df -h`. The two Cortex containers are capped at 256 MB each, and the image
   build needs disk space.
2. Make sure people in your meetings are told about, and have authorised, transcription and processing.
3. Add to `.env`:

   ```
   COMPOSE_PROFILES=cortex
   CORTEX_NOTICE=confirmed
   ```

4. In GitHub: Actions, CI/CD, **Run workflow**. Setup makes `CORTEX_ADMIN_TOKEN` and `CORTEX_INGEST_TOKEN` if `.env`
   has none, builds the image and starts both services.

Then check:

- `docker compose ps` shows `cortex-api` and `cortex-worker` running.
- `curl -s http://127.0.0.1:18600/health` prints `{"status":"ok","version":"2.0.0"}`.
- Through an ssh tunnel (see the README), the page at http://127.0.0.1:18600 accepts the administrator token.
- Hold a test meeting that starts after the switch-on. A few minutes after the bot leaves, the notetaker page shows
  "Sent to Cortex", `docker compose logs notetaker` has `cortex: meeting <number> sent`, and the record in Cortex
  becomes `ready` with speakers and times.

If the run says `its code is not here yet`, run the workflow once more.

To replace a Cortex token, delete its line from `.env` and run `sh setup.sh` when no meeting is on.

Optional settings on the server are `CORTEX_LLM_URL` and `CORTEX_LLM_MODEL`. The default address points inside the
container, so a model needs an address the containers can reach. No other Cortex setting is passed through by
`deploy/compose.yaml`, apart from the `GRAPH_*` settings below.

## Turn on Graph

The `cortex-graph` service reads from Microsoft 365. It is off unless asked for, has never run on the server or against
a tenant, and needs the Entra app, permissions and approved test users of the
[developer guide](DEVELOPER_GUIDE.md). Cortex must be on.

1. Add to `.env` on the server, with values from the guide. Use `true` only for features whose permission is granted:

   ```
   COMPOSE_PROFILES=cortex,graph
   GRAPH_TENANT_ID=...
   GRAPH_CLIENT_ID=...
   GRAPH_CLIENT_SECRET=...
   GRAPH_APPROVED_USER_IDS=...
   GRAPH_MEETING_DETAILS=false
   ```

2. Run the workflow (or `sh setup.sh` when no meeting is on). `cortex-graph` starts and waits; it syncs nothing yet.
3. Test access. This imports and stores nothing:

   ```bash
   docker compose exec -T cortex-graph python -m cortex.graph --check
   ```

   After any change to a `GRAPH_*` line, run `docker compose up -d cortex-graph` first, or the service keeps the old
   values.

4. Only once the users, notices and processing are approved, add `GRAPH_ENABLED=true` and
   `GRAPH_AUTHORIZED_POLICY=true` to `.env`, then:

   ```bash
   docker compose up -d cortex-graph
   docker compose exec -T cortex-graph python -m cortex.graph --once
   ```

   The service then syncs by itself every 15 minutes. **Coverage**, Sync health, shows each run.

A deploy checks that the container stays up, not that Microsoft accepts its requests: after a secret expires or a
permission is removed, only Sync health and `--check` show it.

To stop syncing, set `GRAPH_ENABLED=false` and run `docker compose up -d cortex-graph`. To remove the service, set
`COMPOSE_PROFILES=cortex` and run the workflow; what it imported stays. Remove the credentials from `.env` and delete
the secret in Entra when testing ends.

## Back up Cortex

The backup is made inside the container and then copied out. It is safe while the services run.

```bash
docker compose exec -T cortex-api python -m scripts.backup /tmp/cortex-backup.tar.gz
docker compose cp cortex-api:/tmp/cortex-backup.tar.gz "$HOME/cortex-backup-$(date +%F).tar.gz"
docker compose exec -T cortex-api rm /tmp/cortex-backup.tar.gz
```

Then copy it to another machine, for example with `scp SERVER:cortex-backup-<date>.tar.gz .` from your computer.

The archive holds every record in readable form. Keep it private, never in the repository, and delete old copies.
Nothing makes backups on a schedule. It does not include `.env` or the notetaker's transcripts in Vexa's database.

## Restore Cortex

This replaces everything in Cortex with the backup's contents. Take a fresh backup first. The third command deletes the
current data.

```bash
backup="$HOME/cortex-backup-<date>.tar.gz"
docker compose stop cortex-api cortex-worker
docker compose run --rm --no-deps -T cortex-api sh -c 'find /data -mindepth 1 -delete'
docker compose run --rm --no-deps -T cortex-api \
  sh -c 'cat > /tmp/backup.tar.gz && python -m scripts.restore /tmp/backup.tar.gz' < "$backup"
docker compose up -d cortex-api cortex-worker
```

Restore refuses a folder that is not empty and an archive with unexpected paths.

Afterwards:

- Anything deleted after the backup was made is back, and no longer marked as deleted. Delete it again.
- Meetings the notetaker sent after the backup are not sent again. Download their text from the notetaker page and
  import it on Cortex's **Import** page.

## Delete something

Open the record in Cortex, press **Delete**, then **Confirm delete**. This removes the record, its files, candidate
links, corrections and commitments, and notes that this item must not be imported again. Coverage entries linked to it
become unreconciled.

Limits:

- There is no undo, also not for the "do not import again" note.
- Delete is refused while the record's job is running. Try again when it has finished.
- Summaries of other records that used the deleted one as history are not rewritten. Open them and use
  **Retry / reanalyze**.
- A backup made before the deletion still holds the item.
- The notetaker's copy of the transcript stays in Vexa's database and on the notetaker page. There is no button to
  remove it.
- The audit log keeps the record's identifier and what was done to it.

## Recover from failures

| Symptom | What to do |
|---|---|
| Deploy says the notetaker is in a meeting | Run the workflow again afterwards. |
| Deploy says `Cortex FAILED` | The notetaker is deployed. Read `docker compose logs --tail 50 cortex-api cortex-worker`. Fix and deploy again, or turn Cortex off. |
| A record is `failed` | Read the error on the record, fix the cause, press **Retry / reanalyze**. |
| A record stays `processing` after a restart | Wait about 2 minutes; it is queued again by itself. A restart counts as one of its 3 attempts. |
| `cortex: meeting N not sent` in the notetaker log | It is retried. Check that `cortex-api` is running and that `CORTEX_TOKEN`, if set in `.env`, matches. |
| "Refused by Cortex" | It is not tried again. Download the text and import it by hand. |
| `partial` or `error` in Sync health | Run `--check` (see [Turn on Graph](#turn-on-graph)) and look up its line in the [developer guide](DEVELOPER_GUIDE.md). |
| Cortex data is damaged | Restore the latest backup. |

## Turn Cortex off

Remove `COMPOSE_PROFILES` (which also removes the Graph service) and `CORTEX_NOTICE` from `.env`, then run the workflow (or `sh setup.sh` when no meeting is
on). The containers are removed; the data stays in the volume `teams-notetaker_cortex-data`. Meetings held while it is
off are never sent, and neither are meetings still waiting to be sent when it was turned off.

To stop only the sending and keep Cortex running, remove `CORTEX_NOTICE` and run `docker compose up -d notetaker`.

## Trial a multilingual speech model (untested)

The model in use, `Systran/faster-whisper-small.en`, understands English only. A candidate is the multilingual model of
the same size. Nobody has tried it here: its accuracy on Bangla and mixed speech, its speed and its memory use on this
server are unknown.

1. Note the current `WHISPER_MODEL` line in `.env`.
2. Set `WHISPER_MODEL=Systran/faster-whisper-small`.
3. Run `docker compose up -d whisper`. The first start downloads the model.
4. In a test meeting check text quality, delay, `docker compose ps` and `docker compose logs --tail 50 whisper`.
5. To go back, restore the old line and run `docker compose up -d whisper`.

Cortex receives only the text, so what this model gets wrong cannot be recovered there.

## Roll back

1. If Cortex is on, turn it off first.
2. Revert the change in Git and merge the revert to `main`. The deploy puts the earlier code back.
3. Check the same things as after the first deploy.

Volumes and `.env` are not touched by a rollback. To return later, merge again; Cortex's data is still in its volume.
