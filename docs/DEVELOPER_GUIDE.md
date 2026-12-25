# Developer guide: integrate and test with Microsoft Graph

Work through this in order. Each step says what to do, what you should see, and what to do if you see something else.

The Graph code has only ever run against a stand-in. Nothing here has been run against a Microsoft tenant: the portal
steps and the expected results from step 4 on come from Microsoft's documentation and from reading the code. Where
what you see differs, what you see is right; note it in the pull request.

## 1. What this is

The repository holds a notetaker (a bot that joins Teams meetings) and Cortex (which stores and reviews
communications). Your job is the other way into Cortex: reading what Microsoft 365 already holds. The code is
`cortex/cortex/graph.py`.
The notetaker's own use of Graph, to join meetings (`deploy/org_meetings.py`), is separate and has its own app; see
[OPERATIONS](OPERATIONS.md#protect-the-microsoft-access).

| Read | For |
|---|---|
| [README](../README.md) | The two parts and the notetaker |
| [ARCHITECTURE](ARCHITECTURE.md) | Services, data, trust boundaries |
| [Cortex README](../cortex/README.md) | Cortex's settings and behaviour |
| [TEAMS](../cortex/docs/TEAMS.md) | What the Graph code reads, and its limits |
| [SECURITY](../cortex/docs/SECURITY.md) | What must exist before real data |
| [OPERATIONS](OPERATIONS.md) | Commands on the server |

### Code map

`graphify-out/` holds a graph of the code, made with [Graphify](https://github.com/Graphify-Labs/graphify): files,
classes and functions, and what calls or imports what. Of the documents it has the headings and links, not the meaning.

- [GRAPH_REPORT.md](../graphify-out/GRAPH_REPORT.md): the groups of related code and the most connected parts.
- `graph.html`: download it and open it in a browser. It loads its drawing library from unpkg.com.
- `graph.json`: for the `graphify` command and coding assistants.

```sh
pipx install graphifyy==0.9.133      # the name has two y's
graphify explain "Outbox"            # one part and its neighbours
graphify callers process_one         # every place that calls it
graphify affected notetaker_state    # what a change to State in notetaker.py could reach
```

After changing code, refresh it from the repository root and commit the result. It runs on your computer and sends
nothing anywhere:

```sh
GRAPHIFY_BACKEND=none graphify update .
```

The names of the groups were written by hand. After a change some may turn into the name of a file or function; put
better ones in `graphify-out/.graphify_labels.json` and run `graphify cluster-only .`.

It is a guide, not proof: a few connections are inferred, and calls between containers are not in it.

## 2. Set up your computer and run all tests

You need Git, Python 3.11 (what Cortex's image runs), Python 3.13 (what the server runs the notetaker with), Node 22
and, for the last commands, Docker with Compose. Commands are for macOS or Linux; on Windows use WSL.

```sh
git clone https://github.com/skarion-dev/teams-notetaker.git
cd teams-notetaker
pip install numpy av   # in a virtual environment; without them the recording tests are skipped
python3 -m unittest
node --test deploy/test_teams_patch.cjs deploy/test_which_meeting.cjs
for f in deploy/*.js deploy/*.cjs; do node --check "$f"; done
for f in deploy/*.sh; do sh -n "$f"; done
```

Expected: `OK` from the first, `fail 0` from the second and nothing from the last two. The first uses stand-ins for
Docker and takes a few minutes at most.

```sh
cd cortex
python3.11 -m venv .venv
. .venv/bin/activate
pip install -r requirements-dev.txt ruff
ruff check .
ruff format --check .
python -m pytest
```

Expected: `All checks passed!`, every file `already formatted`, and every test passed. CI does not check formatting, so
run that line yourself. The tests need no network and no credentials, and they ignore any `GRAPH_*` values in your
`.env`.

```sh
cd ..
docker compose -f deploy/compose.yaml config --quiet
docker compose -f deploy/compose.yaml --profile cortex --profile graph config --quiet
```

Expected: no errors. Warnings that variables such as `DB_PASSWORD` are not set are normal without a `deploy/.env`.

## 3. Run Cortex locally with the demo record

From `cortex/`, with the environment active:

```sh
cp .env.example .env
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

Put the printed value in `.env` as `CORTEX_ADMIN_TOKEN=`. Git ignores `.env`. Then:

```sh
python -m scripts.demo
uvicorn cortex.api:app --host 127.0.0.1 --port 8000
```

Expected: `Synthetic record: <id> status: ready`, then the server starts. Open http://127.0.0.1:8000, enter the token under
**Use the administrator token**, and find **Synthetic candidate follow-up** under **Communications**. With no language
model configured it says that translation and commitments are unavailable.

| If | Do |
|---|---|
| `That token was not accepted.` | The token you typed is not the one in `cortex/.env`, or that one has fewer than 24 characters, or your shell already sets another `CORTEX_ADMIN_TOKEN`. Restart `uvicorn` after changing it. |
| `The demo record was deleted earlier` | It is not imported again by design. Delete `cortex/data` to start over. |
| Port in use | Use another `--port`. |

Data is in `cortex/data`, which Git ignores. In a second terminal, `python -m cortex.worker` processes new records;
leave it running for the steps below.

## 4. Test tenant and safety rules

Settle these before creating anything in a tenant.

- Use a test tenant if you can get one. In the company tenant, approve **test users only**, made or chosen for this.
- Everyone in a test meeting is told beforehand that it is recorded or transcribed and stored, and agrees. No hidden
  recording.
- No real candidate, employee, HR, legal or medical content, anywhere, until the gates in
  [SECURITY](../cortex/docs/SECURITY.md) are met. [Sign-in per person](#sign-in-with-microsoft-register-the-app) is
  built but not tried against a tenant.
- Test meetings contain made-up content only.
- This repository is public. No IDs of the tenant, app or users, no addresses, names, secrets or transcripts in code,
  commits, pull requests or screenshots. Secrets go in `cortex/.env` on your computer or `deploy/.env` on the server,
  nowhere else.
- Ask the tenant administrator before changing tenant settings. The transcript settings in step 6 apply to the whole
  tenant, not only to your test users.
- `GRAPH_AUTHORIZED_POLICY=true` is a statement that an administrator has approved the users, the notices and the
  processing. Do not set it until that is true.

You will need people with these rights: an Entra administrator (app registration and admin consent), a Teams
administrator (policies) and, only for mail, an Exchange administrator.

## 5. Register the app in Entra

In the [Entra admin center](https://entra.microsoft.com):

1. **App registrations**, **New registration**. A name such as `Cortex Graph test`, **this organizational directory
   only**, no redirect URI. Copy **Directory (tenant) ID** and **Application (client) ID**.
2. **Certificates & secrets**, **New client secret**, with a short life. Copy the **Value** at once (not the Secret
   ID); it is shown only once. Note when it expires.
3. **API permissions**, **Add a permission**, **Microsoft Graph**, **Application permissions** (not delegated). Add
   only those for the features you are testing, then **Grant admin consent**. Each shows **Granted**.

Start with the first row. Add the next one when the one before works.

| Feature | Setting | Permission | Why, and what it reaches |
|---|---|---|---|
| Meeting transcripts (always on) | | `OnlineMeetingTranscript.Read.All` | List and download transcripts of meetings an approved user organised |
| Meeting title and invitees | `GRAPH_MEETING_DETAILS` | `OnlineMeetings.Read.All` | Without it a record is called "Teams meeting" and has no participants |
| Recordings | `GRAPH_RECORDINGS` | `OnlineMeetingRecording.Read.All` | Download recordings of the same meetings; they need a speech worker |
| Call records | `GRAPH_CALL_RECORDS` | `CallRecords.Read.All` | Which calls took place, for Coverage. Grants every call record in the tenant; the code asks only for approved participants |
| Ad hoc calls | `GRAPH_ADHOC` | `CallTranscripts.Read.All` | Transcripts of unscheduled calls. **Any user in the tenant**: the access policy in step 6 does not limit it |
| Business mail | `GRAPH_EMAIL` | `Mail.Read`, through Exchange only | See step 6 |

Microsoft stopped metering the Teams transcript and recording APIs in August 2025 ([overview](https://learn.microsoft.com/en-us/microsoftteams/platform/graph-api/meeting-transcripts/overview-transcripts)).
That page does not state licence requirements; your test users need a licence that includes Teams with transcription.

## 6. Tenant settings, access policy and users

**Transcript access (Teams admin center).** **Meetings**, **Meeting settings**, **Transcript API access**. Turn on
**Microsoft Graph access**, and **Include speaker attribution** if the administrator allows names. Both are **off by
default**. The same in PowerShell
([page](https://learn.microsoft.com/en-us/microsoftteams/meeting-transcript-api-access)):

```powershell
Set-CsTeamsMeetingConfiguration -EnableGraphTranscriptAccess $true -EnableAttributedTranscripts $true -Identity Global
```

With Graph access off, every transcript request is refused. With attribution off, Cortex fetches the text without
names and each line's speaker is `Unknown`. **Decide before the first sync**: an imported record is not fetched again
when the setting changes, also not after you delete it.

**Meeting policy.** In **Meetings**, **Meeting policies**, make sure the test organisers may transcribe, and record if
you test recordings.

**Application access policy** (needed for the three `OnlineMeeting...` permissions;
[page](https://learn.microsoft.com/en-us/graph/cloud-communication-online-meeting-application-access-policy)). In
PowerShell, as a Teams administrator:

```powershell
Install-Module MicrosoftTeams -Scope CurrentUser
Connect-MicrosoftTeams
New-CsApplicationAccessPolicy -Identity Cortex-Graph-Test -AppIds "<application (client) ID>" -Description "Cortex test users"
Grant-CsApplicationAccessPolicy -PolicyName Cortex-Graph-Test -Identity "<user object ID>"
```

Run the last line once per test user. Do **not** use `-Global`: it opens every user's meetings to the app. It can take
30 minutes to work. If another app already relies on such a policy for these users, ask the administrator before
granting this one.

**Approved users.** Entra admin center, **Users**, open a test user, copy **Object ID**. Put these GUIDs, comma
separated, in `GRAPH_APPROVED_USER_IDS`. Email addresses do not work.

**Mail, only if you test it.** Do not add `Mail.Read` in Entra: that would open every mailbox, and the Exchange scope
would not narrow it. Grant it in Exchange for dedicated test mailboxes
([RBAC for Applications](https://learn.microsoft.com/Exchange/permissions-exo/application-rbac)). The object ID here
is the one under **Enterprise applications**, not under App registrations.

```powershell
Connect-ExchangeOnline
New-ServicePrincipal -AppId "<client ID>" -ObjectId "<enterprise application object ID>" -DisplayName "Cortex Graph test"
Set-Mailbox "<test mailbox>" -CustomAttribute1 "cortex-test"
New-ManagementScope -Name "Cortex test mailboxes" -RecipientRestrictionFilter "CustomAttribute1 -eq 'cortex-test'"
New-ManagementRoleAssignment -App "<enterprise application object ID>" -Role "Application Mail.Read" -CustomResourceScope "Cortex test mailboxes"
Test-ServicePrincipalAuthorization -Identity "<client ID>" -Resource "<test mailbox>"
```

Check that the last command shows `InScope` as `True` for a test mailbox and `False` for another. It can take up to 2
hours to apply. Put the mailbox owners' object IDs in `GRAPH_APPROVED_MAILBOX_IDS`; they must also be in
`GRAPH_APPROVED_USER_IDS`. Use a mailbox that holds only test mail: the sync reads every message changed in the
lookback period.

## 7. Check access without importing anything

In `cortex/.env` set the three credentials, the approved users and the features you granted. Leave `GRAPH_ENABLED` and
`GRAPH_AUTHORIZED_POLICY` as `false`. Before this, hold one short transcribed test meeting organised by a test user, so
that there is something to find (transcripts appear some minutes after it ends).

```sh
python -m cortex.graph --check
```

It makes one small read per approved user and feature, stores nothing, and prints no token, title, name or content.
For a download it asks for the file and looks only at whether the request is allowed. The exit status is 0 when
everything that is turned on works. A good run looks like this:

```
settings: works
sign-in: works
user <object ID>: meeting transcripts: works
user <object ID>: meeting details: works
user <object ID>: recordings: turned off (GRAPH_RECORDINGS)
user <object ID>: call records: turned off (GRAPH_CALL_RECORDS)
user <object ID>: ad hoc call transcripts: turned off (GRAPH_ADHOC)
user <object ID>: mail: turned off (GRAPH_EMAIL)
syncing: still off (GRAPH_ENABLED and GRAPH_AUTHORIZED_POLICY are not both true)
```

| Line says | Do |
|---|---|
| `settings: ...` | Fix the named value in `.env`. Nothing was sent to Microsoft. |
| `sign-in: failed (... AADSTS7000215)` | Wrong secret. Copy the Value of a new one. |
| `sign-in: failed (... AADSTS7000222)` | The secret has expired. Make a new one. |
| `sign-in: failed (... AADSTS700016)` or `AADSTS90002` | Wrong client ID, or wrong tenant ID ([codes](https://learn.microsoft.com/entra/identity-platform/reference-error-codes)). |
| `sign-in: failed (ConnectError)` | Your network blocks `login.microsoftonline.com`. |
| `user ...: failed (ConnectError)` | Your network blocks `graph.microsoft.com`. |
| `not permitted ... Graph access to transcripts is turned off` | Step 6, transcript access. |
| `not permitted ... no Teams application access policy` | Step 6, the policy, for that user. Wait 30 minutes. |
| `not permitted ... most likely missing: <permission>` | Add it and grant admin consent. For the meeting APIs check the policy too. |
| `works, without speaker names` | Speaker attribution is off. See step 6 before syncing. |
| `there is nothing in the lookback period` | Listing is allowed, downloading is untested. Hold a test meeting, check again. |
| `meeting details: not tested` | The same: it needs a listed meeting. |
| `failed (HTTP 302): the download redirects` | Cortex does not follow redirects. Record it; see step 12. |
| `failed (HTTP 400 ...)` | Graph rejects the request itself. This is a code problem: record the line, see step 12. |
| `failed (HTTP 404 ...)` | Check the user's object ID. |

## 8. First sync

Only once step 4's approval exists. In `.env` set `GRAPH_ENABLED=true` and `GRAPH_AUTHORIZED_POLICY=true`, then:

```sh
python -m cortex.graph --once
```

Expected, one line per user and feature. The lines do not name the user:

```
meetings: ok: 1 imported; 0 errors
call_records: ok: 2 observed for approved user (not unique total)
```

With the worker and `uvicorn` from step 3 running, see:

- **Communications**: a record `Teams meeting` (its subject with meeting details on), `ready` once the worker has
  processed it, with speakers and times.
- **Coverage**: under **Sync health** the same lines with their times. With call records on, each call is listed as
  `unreconciled`; to link it to a record or give the reason, choose the state, fill in **Review justification** (always
  required) and press **Reconcile**. Call records and transcripts are not matched automatically.

A `partial` run also logs `artifact_error` lines. Those and `error` lines name the HTTP status and Graph's error code.
Within a run only throttled requests are retried, and recording downloads are not; the next run tries again.
`python -m cortex.graph` without `--once` repeats every `GRAPH_POLL_SECONDS` (900) and looks back
`GRAPH_LOOKBACK_DAYS` (7, at most 29).

Recordings need speech recognition: `pip install -r requirements-ml.txt`, then run the worker; the first job downloads
the model (set `CORTEX_ASR_MODEL=small` for a quick trial).

## 9. Test matrix

For each row: do it, wait for the transcript to appear in Teams, run `python -m cortex.graph --once`, and fill in the
last two columns. "Expected" is what the documentation and code lead to; it is not yet observed. Copy the table into
your pull request.

| # | Case | Expected | Observed | Pass |
|---|---|---|---|---|
| 1 | Scheduled meeting, organised by an approved user, transcribed | One record with speakers and times | | |
| 2 | Recurring meeting, two occurrences | Two records; neither replaces the other | | |
| 3 | Channel meeting | Nothing imported: the v1.0 list does not support channel meetings | | |
| 4 | Ad hoc 1:1 or group call, approved user starts the transcription (`GRAPH_ADHOC`) | One record "Teams ad hoc call" | | |
| 5 | The same, someone else starts the transcription | Not listed for the approved user | | |
| 6 | Meeting organised outside the tenant, approved user attends | Nothing imported: only the organiser's meetings are listed | | |
| 7 | Meeting organised by an unapproved user, approved user attends | Nothing imported | | |
| 8 | Meeting without transcription or recording | Nothing imported; with call records on, listed as `unreconciled` | | |
| 9 | Recording on (`GRAPH_RECORDINGS`) | A second record "Teams recording (ASR)" beside the transcript | | |
| 10 | A participant declines consent, or nobody may transcribe | Only what Graph returns is imported; write down exactly what that contains | | |
| 11 | Run `--once` again | `0 imported`; no duplicates | | |
| 12 | Delete a record in Cortex, run `--once` again | It stays deleted and is not downloaded | | |
| 13 | Put a wrong secret in `.env`, run `--check` and `--once` | `sign-in: failed (HTTP 401 invalid_client AADSTS7000215)`; `graph: error:` the same. An expired secret says `AADSTS7000222` | | |
| 14 | Remove one user from the access policy, wait 30 minutes, `--check` | `not permitted` for that user; others work | | |
| 15 | Turn speaker attribution off (only in a test tenant), new meeting | Imported with speaker `Unknown`, and the sync line says so | | |
| 16 | Throttling | Cannot be forced safely. If seen: `HTTP 429`, after waiting as Graph asks up to 3 times; the next run tries again | | |
| 17 | Mail to a test mailbox (`GRAPH_EMAIL`) | One record per message; none twice; no attachments | | |

## 10. The notetaker into Cortex, in a real meeting

This is separate from Graph and runs on the server: no Entra app is needed. Follow
[Turn Cortex on](OPERATIONS.md#turn-cortex-on), using a test meeting with test people: add the bot, speak, pause,
speak, resume, leave. The record in Cortex has the speakers and times, and no words from the pause.

If Graph syncing is on and Teams' own transcription runs in the same meeting, Cortex gets **two records** of it, one
from the notetaker and one from Graph. It does not merge them.

## 11. Run it on the server

Get your changes merged and deployed first (step 13), then follow [Turn on Graph](OPERATIONS.md#turn-on-graph). Run
`--check` there before allowing syncing, as on your computer. Keep `GRAPH_RECORDINGS=false` on the server: its image
has no speech recognition, so each recording would be downloaded and then fail.

## 12. Known open points

Only a live tenant can settle these. Record what you find.

| Point | Why it is open |
|---|---|
| The ad hoc list URL | The documented template is under `/users/{id}/` with the user ID unquoted, which the code follows; the documented example has no `/users/{id}/`. A [report on Microsoft Q&A](https://learn.microsoft.com/en-us/answers/questions/5684309/graph-api-value-cannot-be-null-parameter-source-fo) found neither shape working on beta. If `--check` says `failed (HTTP 400` or `404`, this is it. |
| Ad hoc on v1.0 | The API page is v1.0; the transcripts overview says ad hoc calls and channel meetings are supported "only in beta". |
| Call record filter | Filtering by participant and by start time are each documented; the two together are not shown. |
| Download redirects | The recording page shows a direct `200`. If Graph answers with a redirect, the download is refused and logged. Follow only Microsoft hosts, without the token, if you add it. |
| Transcript without names | The documented body has no `WEBVTT` line. The code accepts that shape; check a real one. |
| Licences, and meetings Graph does not serve | Not stated on the pages read. Microsoft says expired meetings, and meetings made with the create-onlineMeeting API without a calendar event, are not served. |
| Declined consent | What a real transcript contains then. |
| Call records | Kept 30 days by Microsoft, so a longer outage loses them. |
| Ad hoc recordings | Not built. |
| Secrets | A client secret is a pilot choice; a certificate or managed identity is better for production. |
| Change notifications | Not built; Cortex polls. |

## 13. Send changes

1. Make a branch from `main`. Keep changes small; add a test that models what Graph really answered, with made-up IDs
   and text.
2. Run the tests of step 2.
3. Push and open a pull request. GitHub runs the tests and builds Cortex's text-only image, not `Dockerfile.worker`.
4. **Merging to `main` deploys to the server.** Merge only when green, and never while the notetaker is in a meeting.
   How a deploy behaves and how to roll back: [README](../README.md#deploy-from-github) and
   [OPERATIONS](OPERATIONS.md#roll-back).

## Sign-in with Microsoft: register the app

This is for people signing in to Cortex, and is separate from Graph: use **its own app registration**, not the one of
step 5. It has been tested with a stand-in only; where the portal differs, the portal is right.

In the [Entra admin center](https://entra.microsoft.com):

1. **App registrations**, **New registration**. A name such as `Cortex sign-in`, **Accounts in this organizational
   directory only** (single tenant).
2. **Redirect URI**: platform **Web**, and one of
   - `http://localhost:18600/auth/callback` for a test through an ssh tunnel (port 8000 for Cortex run locally),
   - `https://ADDRESS/auth/callback` once there is an HTTPS address.

   Microsoft allows `http` only for `localhost`, and the portal does not accept `http://127.0.0.1`. So open the page as
   `http://localhost:18600`.
3. Copy **Directory (tenant) ID** and **Application (client) ID**.
4. **Certificates & secrets**, **New client secret**. Copy the **Value** (not the Secret ID), and note when it expires:
   sign-in stops then.
5. Add **no Graph permissions**. Cortex asks only for `openid profile`; the `profile` scope is needed for `oid`, which
   is how a person is identified.
6. Optional: under **Enterprise applications**, the app, **Properties**, set **Assignment required** to **Yes**, and add
   the people under **Users and groups**. An administrator then has to grant consent for the app, since people cannot.

Whether multi-factor authentication is asked for is set in the tenant; Cortex does not check it.

Put the values in `cortex/.env` (local) or `deploy/.env` (server) as `CORTEX_SIGNIN_TENANT_ID`,
`CORTEX_SIGNIN_CLIENT_ID`, `CORTEX_SIGNIN_CLIENT_SECRET` and `CORTEX_PUBLIC_URL`. Never commit them. On the server,
follow [Turn on sign-in](OPERATIONS.md#turn-on-sign-in).

Check with test accounts: a new person sees nothing; a member sees only what is granted; setting the role to none takes
effect at once; a second tenant's account is refused.
