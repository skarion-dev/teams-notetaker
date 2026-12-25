# Operations

Commands run on the server in `~/teams-notetaker/deploy` unless said otherwise. Cortex's code is on the server, but
Cortex has not been switched on there. The Cortex backup, restore and turn-off commands were run once on a development
machine with the deploy compose file.

## Upgrade to private lists and several meetings

Deployed on 2026-12-25 (UTC). Since then, without anyone doing anything:

- The default private words apply to calendar joining and to meetings people start. Meetings with those words in the
  title are no longer joined. Check the lists on the page.
- An existing calendar connection is switched to meeting-by-meeting approval.
- The notetaker stays at one meeting at a time.

Still to check, in test meetings: join, speak, pause, speak, resume, leave, and that the saved transcript has no words
from the pause. A meeting titled with a private word, started by someone in the organisation, is not joined.

## First deploy of Cortex's code (Cortex off)

Done on 2026-12-24. The steps are kept for a server set up again.

1. Check that `.env` on the server has no `COMPOSE_PROFILES` line.
2. Merge to `main` when no meeting is on. CI must pass, Cortex's tests included, or nothing is deployed.
3. A server with an older deploy script copies `notetaker.py` and `deploy/` only. The new script is part of `deploy/`,
   so `cortex/` then arrives with the next deploy.

Then check:

- The run in Actions ends with `deployed`.
- `docker compose ps` shows `bangla`, `notetaker`, `postgres`, `vexa` and `whisper` running, and no Cortex service.
- `curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:18500/` prints `401`.
- In a test meeting: join, speak, pause, speak, resume, leave. The saved transcript has no words from the pause.

## Several meetings at once

The default is 1. An earlier note in `setup.sh` said this server could not carry two, so measure first.

1. During a real meeting run:

   ```bash
   free -m
   nproc
   docker stats --no-stream
   ```

   Write down the memory and processor use of `vexa` and `whisper`, the free memory, and what the production databases
   on the same server use.
2. Set `MAX_MEETINGS=2` in `.env` (1 to 5).
3. Run `sh setup.sh` when no meeting is on. It refuses, and changes nothing, without enough free memory: 1500 MB per
   extra meeting plus 1000 MB. The 1500 MB is an estimate, never measured with two real calls.
4. Hold two test meetings at once. Check how late the text is, that pausing one does not pause the other, and that each
   saved transcript holds only its own meeting. Watch `free -m`, `docker stats` and the databases.
5. To go back, set `MAX_MEETINGS=1` and run `sh setup.sh` when no meeting is on.

- A meeting that people start while the notetaker is at the limit is tried again for 10 minutes after it starts, then
  missed.
- All meetings share one speech model, so text comes later.
- The Bangla rewrite waits until no meeting is on, and audio older than a day is not rewritten. It is deleted, with
  saving to SharePoint on only once a recording has been made.

## Bangla rewrite

The `bangla` service needs two models in `~/teams-notetaker/models`; the top of `deploy/bilingual.py` says which. It
rewrites only while no meeting is on. If it fails 3 times, or the audio is older than a day, the live transcript stays.
The audio is then deleted; with saving to SharePoint on, only once a recording has been made (tried for up to a week).
See `docker compose logs --tail 50 bangla`.

## Protect the Microsoft access

This is the app that lets the notetaker join meetings people start. It is not Cortex's Graph app.

**What it can reach.** `Chat.Read.All` and `User.Read.All` reach the whole organisation. The code reads the recent chat
lists of everyone except people on the private lists (guests and disabled accounts are not asked). Those lists carry a
preview of each chat's last message, of which the code uses only the time. It reads messages only of meeting chats
active in the last 10 minutes, and chat members only when the list of people or departments is not empty. Tell your
people first.

**Look after the secret.**

- It is in `microsoft.json` in the panel volume, readable only by the file's owner, and the page never shows it.
- Use an app registration for this alone, not shared with Cortex's Graph app. Give it only the two permissions:
  connecting is refused if it has more. For an app already connected, extra ones are only reported on the page.
- Give the secret a short lifetime and set a calendar reminder. To replace it: create a new secret in Entra, press
  **Turn off** on the page, **Turn on** with the new one, then delete the old one in Entra.
- If it leaks, delete the secret in Entra at once.
- Anyone with the page's shared password can change the private lists, so give it to few people.
- Conditional Access for workload identities can limit where the app signs in from. It needs an extra Microsoft licence;
  check the current licence terms.

**Narrower options.** None of these has been tried here.

| Option | What it costs |
|---|---|
| A calendar link instead | Needs no Microsoft permission, but covers only that calendar |
| Microsoft's per-chat permission (`ChatMessage.Read.Chat`) | Needs a Teams app installed in each chat, so it cannot see every new meeting |
| Meeting call events (`OnlineMeetings.Read.All`) | Needs each meeting's link beforehand and a public webhook |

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
- Through an ssh tunnel (see the README), the page at http://localhost:18600 accepts the administrator token.
- Hold a test meeting that starts after the switch-on. A few minutes after the bot leaves, the notetaker page shows
  "Sent to Cortex", `docker compose logs notetaker` has `cortex: meeting <number> sent`, and the record in Cortex
  becomes `ready` with speakers and times.

If the run says `its code is not here yet`, run the workflow once more.

To replace a Cortex token, delete its line from `.env` and run `sh setup.sh` when no meeting is on.

Optional settings on the server are `CORTEX_LLM_URL` and `CORTEX_LLM_MODEL`. The default address points inside the
container, so a model needs an address the containers can reach. No other Cortex setting is passed through by
`deploy/compose.yaml`, apart from the sign-in and `GRAPH_*` settings below.

## Turn on sign-in

Not yet done against a real Entra tenant or on the server. Cortex must be on, with this code deployed.

Cortex listens only on the server itself. Until it has an HTTPS address (a domain, a certificate and a reverse proxy),
**which does not exist yet**, only someone with an ssh tunnel to the server can use it, at http://localhost:18600. Staff
need that address first.

1. Register the app in Entra: [developer guide](DEVELOPER_GUIDE.md#sign-in-with-microsoft-register-the-app).
2. Add to `.env` on the server. For a tunnel test:

   ```
   CORTEX_SIGNIN_TENANT_ID=...
   CORTEX_SIGNIN_CLIENT_ID=...
   CORTEX_SIGNIN_CLIENT_SECRET=...
   CORTEX_PUBLIC_URL=http://localhost:18600
   ```

   `CORTEX_PUBLIC_URL` is the address people type, without a path: `https://...`, or `http://localhost:PORT`.
3. Run `docker compose up -d cortex-api`.
4. `curl -s http://127.0.0.1:18600/auth/status` prints `{"enabled":true,"misconfigured":false}`. With `misconfigured`
   true, a value is missing or malformed.
5. Open the tunnel and then http://localhost:18600, not `127.0.0.1`: sign-in returns to `localhost`.

### First administrator

1. Press **Sign in with Microsoft**. You are told that an administrator needs to give you access. Press **Sign out**.
2. Open **Use the administrator token** and enter `CORTEX_ADMIN_TOKEN` from `.env`.
3. Under **People**, set your own role to admin. Sign out, then sign in with Microsoft.

Appoint a second administrator too. You cannot change your own role while signed in as yourself.

### Give access

Each person signs in once, then appears under **People**. Set the role (the [Cortex
README](../cortex/README.md#sign-in-and-access) says what each can do) and, for a member, grants: a candidate, a
department or a single record. Department grants need the department set on the candidates. A member sees a record only
when all its confirmed candidates are granted to them, so links have to be confirmed under **Identity review**. Changes
apply to the person's next request.

**Restricted:** for HR, legal and similar, open the record and press **Restrict**. It then opens only for
administrators and for people granted that one record. Summaries of other records that used it are withheld from those
who cannot open it, until those are analysed again.

### Remove someone

1. Under **People**, set their role to **none** and remove their grants (or they return with a role later).
2. Disable or remove the account in Entra.

Both matter. A session lasts 8 hours, and disabling the account in Entra alone does not end a running one; role none
stops it at once.

After a restore from backup, roles and grants are those of the backup. Check **People**.

To switch sign-in off, remove the four lines and run `docker compose up -d cortex-api`. Session cookies are then not
accepted, and only the tokens work.

### The administrator token

It stays, for appointing the first administrator and for when sign-in is broken (an expired secret, an Entra outage).
It is shared, can do everything, and the audit log shows it as `admin-token`, not as a person. Keep it to as few people
as possible and use your own sign-in otherwise. Rotate it after emergency use and when someone who knew it leaves:
delete its line from `.env` and run `sh setup.sh` when no meeting is on.

## Turn on Graph

The `cortex-graph` service reads from Microsoft 365 for Cortex. It is not what joins meetings. It is off unless asked for, has never run on the server or against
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

## Turn on saving to SharePoint

Nothing to change on the server: it is set up on the notetaker page, once this code is deployed. It has never been
tried against a real Microsoft tenant.

Before you start:

- Tell the people in your meetings that they are recorded and that the recording is stored.
- Pick a SharePoint site that only the right people can open. Everyone who can open it can hear the calls.
- Check the server's disk (`df -h`). Recordings wait there while SharePoint cannot be reached.

1. In [Entra](https://entra.microsoft.com) register an app, "Skarion Call Storage", for this organisation only. Use a
   separate app from the one that joins meetings.
2. API permissions, Add a permission, Microsoft Graph, **Application** permissions: `Sites.Selected` only. Grant admin
   consent. On its own this gives access to no site.
3. Give the app write access to the one site
   ([site: Create permission](https://learn.microsoft.com/en-us/graph/api/site-post-permissions)). An administrator
   (SharePoint Administrator or higher) who is a member of the site signs in to
   [Graph Explorer](https://developer.microsoft.com/graph/graph-explorer) and consents to `Sites.FullControl.All`.
   First get the site's id:

   ```
   GET https://graph.microsoft.com/v1.0/sites/yourcompany.sharepoint.com:/sites/YourSite
   ```

   Then, with that id:

   ```
   POST https://graph.microsoft.com/v1.0/sites/{id}/permissions

   {"roles": ["write"],
    "grantedToIdentities": [{"application": {"id": "APP ID", "displayName": "Skarion Call Storage"}}]}
   ```

   `APP ID` is the app's Application (client) ID. A success is `201 Created`.
4. Certificates & secrets, New client secret. Copy its **Value** at once. Note when it expires.
5. For alerts (optional): in a Teams channel open Workflows, choose "When a Teams webhook request is received", and
   copy the link. Keep it private: anyone with it can post there.
6. On the notetaker page, under **Save calls to SharePoint**, paste the tenant ID, client ID, secret Value, site link
   and alert link. Tick that people are told, and press **Turn on**.

Turning on makes the folders `Calls` and `Candidates`, which shows the app can write, and sends a test alert. If either
fails, nothing is saved and the page says why.

### Check with a test call

Start the call after turning on: earlier calls are never saved. Add a test candidate with a two-word name, and put that
name in the meeting's title or join under it.

1. Join with the notetaker, speak, pause, speak, resume, say a few words in Bangla, leave.
2. A few minutes later (longer with Bangla) the call under **Saved transcripts** has **Open in SharePoint**.
3. `Calls/<year>/` has one folder with `audio.m4a` and `transcript.txt`. Play the recording to the end. It has no
   paused speech. Voices are in order and can be understood.
4. If the file is `audio.wav`, the `.m4a` could not be made: see `docker compose logs bangla` for `no m4a`.
5. `Candidates/<name>/` has a link that opens that folder.
6. The alert channel got the test message.
7. `docker compose logs --tail 50 notetaker bangla` shows no `not saved` lines.
8. Delete the test call on the page and in SharePoint, and remove the test candidate from the list.

### Replace the secret

Secrets expire. Before or after that, make a new secret in Entra, press **Change details** on the page, paste
everything again with the same site link, and press **Save details**. Paste the alert link again too: left empty, alerts
stop. **Do not press Turn off** to do this. It deletes the recordings not yet uploaded, and calls from before the next
switch-on are never saved. Delete the old secret in Entra afterwards.

### Turn saving off

Press **Turn off** on the page. Recordings not uploaded yet are deleted, and calls not saved yet are never saved. What
is in SharePoint stays. The candidate list stays. Then delete the app, or its secret, in Entra.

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

## Notetaker data has no backup

Nothing backs up the notetaker. Its transcripts (volume `pgdata`) and the private lists, candidate list, Microsoft
settings and rewritten transcripts (volume `panel`) exist only on the server. With saving to SharePoint on, each saved
call also has a copy there. Use **Download .txt** for a transcript you must keep.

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

As an administrator, open the record in Cortex, press **Delete**, then **Confirm delete**. This removes the record, its
files, candidate links, corrections and commitments, and notes that this item must not be imported again. Coverage
entries linked to it become unreconciled.

Limits:

- There is no undo, also not for the "do not import again" note.
- Delete is refused while the record's job is running. Try again when it has finished.
- Summaries of other records that used the deleted one as history are not rewritten. Open them and use
  **Retry / reanalyze**.
- A backup made before the deletion still holds the item.
- The notetaker's copy of the transcript stays. Delete it under **Saved transcripts** on the notetaker page. Deleting
  there does not delete what was sent to Cortex.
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

Saving to SharePoint (`docker compose logs --tail 50 notetaker bangla`):

| Symptom | What to do |
|---|---|
| "Microsoft refuses the app's sign-in" | [Replace the secret](#replace-the-secret). Waiting recordings are then uploaded. |
| "No longer allowed to write to the SharePoint site" | Grant write again (step 3 of [turning on](#turn-on-saving-to-sharepoint)). |
| "The SharePoint site can no longer be found" | Restore the site. Moving to another site: **Change details**; earlier calls stay in the old one. |
| "Finished calls not saved to SharePoint yet" | Read the logs. Check that `bangla` and `vexa` run. It is retried by itself. |
| "Calls could not be checked or saved for over an hour" | Run `docker compose ps`. Usually Vexa or the network. |
| "Calls saved with their text but without audio" | No audio reached the server, or no recording could be made within a week. See the `bangla` log. |
| `meeting N: no m4a` in the `bangla` log | A `.wav` is saved instead. Report it: the image's `av` package did not work. |
| The disk fills up | Fix the access problem so that waiting recordings upload. **Turn off** deletes them. |
| A call is filed under the wrong person | Press **Remove** by the name on the page. The original stays in `Calls`. |

## Turn Cortex off

Remove `COMPOSE_PROFILES` (which also removes the Graph service) and `CORTEX_NOTICE` from `.env`, then run the workflow (or `sh setup.sh` when no meeting is
on). The containers are removed; the data stays in the volume `teams-notetaker_cortex-data`. Meetings held while it is
off are never sent, and neither are meetings still waiting to be sent when it was turned off.

To stop only the sending and keep Cortex running, remove `CORTEX_NOTICE` and run `docker compose up -d notetaker`.

## Trial a multilingual speech model (untested)

The model in use for live text, `Systran/faster-whisper-small.en`, understands English only. Bangla is written only
after the meeting (see [Bangla rewrite](#bangla-rewrite)). A candidate is the multilingual model of
the same size. Nobody has tried it here: its accuracy on Bangla and mixed speech, its speed and its memory use on this
server are unknown.

1. Note the current `WHISPER_MODEL` line in `.env`.
2. Set `WHISPER_MODEL=Systran/faster-whisper-small`.
3. Run `docker compose up -d whisper bangla`. The first start downloads the model.
4. In a test meeting check text quality, delay, `docker compose ps` and `docker compose logs --tail 50 whisper`.
5. To go back, restore the old line and run `docker compose up -d whisper bangla`.

Cortex receives only the text, so what this model gets wrong cannot be recovered there.

## Roll back

1. If Cortex is on, turn it off first.
2. Revert the change in Git and merge the revert to `main`. The deploy puts the earlier code back.
3. Check the same things as after the first deploy.

Volumes and `.env` are not touched by a rollback.

**Going back past the private lists and several meetings** (to a6d2c60 or earlier) needs one more step: that code cannot
read the present `state.json` and does not start. Just before merging the revert, when no meeting is on, run the
commands below. They forget any pause. Not tried yet.

```bash
docker compose stop notetaker
docker compose run --rm --no-deps notetaker rm -f /data/state.json
```

It also removes the lists' protection, and that code does not turn calendar meetings on one by one, so on the page turn
the calendar off and on again.

To return later, merge again; Cortex's data is still in its volume.
