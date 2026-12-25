# Architecture

## Components

| Service | Runs | Does |
|---|---|---|
| `vexa` | Vexa, with the changes in `deploy/` | The meeting bots, their API, transcripts and calendar |
| `postgres` | Postgres | Vexa's database |
| `whisper` | faster-whisper server, on the processor | Speech to text |
| `notetaker` | `notetaker.py`, with `deploy/org_meetings.py` and `deploy/privacy.py` | The notetaker page (port 18500), the pause relay (port 18501), joining by itself and the sending to Cortex |
| `bangla` | `deploy/bilingual.py` | Rewrites a finished meeting's transcript when someone spoke Bangla |
| `cortex-api` | `cortex/`, text only | Cortex's API and web page (server port 18600) |
| `cortex-worker` | same image | Processes queued communications |
| `cortex-graph` | same image | Polls Microsoft Graph, when switched on |

`cortex-api` and `cortex-worker` exist only with `cortex` in `COMPOSE_PROFILES`, `cortex-graph` only with
`cortex,graph`. All are in `deploy/compose.yaml`. `cortex/compose.yaml` is a separate setup for running Cortex on its
own, with a speech worker and optional Graph polling; the server does not use it.

## Data flow

1. A bot is sent, with recording off, in one of three ways:
   - Someone pastes a Teams link on the notetaker page.
   - With a Microsoft app connected, `org_meetings.py` reads the recent chat lists of the organisation's people, at
     least 10 seconds apart. In a meeting chat active in the last 10 minutes it reads the last messages for "Meeting
     started", checks the private lists and asks for a bot.
   - With a calendar link connected, Vexa reads the calendar. It is connected with automatic joining off. Every 30
     seconds the notetaker turns joining on, meeting by meeting, for those the private lists allow.
2. Each bot sends audio to the relay with its meeting's number in the address. Pause is kept per meeting. While paused,
   the relay answers with an empty result and Whisper gets nothing. After Resume it drops words that fall in a pause,
   because Vexa resends unconfirmed audio.
3. Vexa stores the transcript. The page reads it from Vexa.
4. The relay also keeps each meeting's audio. Once it has stopped arriving and no meeting is on, `bangla` looks for
   Bangla. If there is any, it writes a Bangla and English transcript that the page and Cortex use in place of the live
   one. Then the audio is deleted.
5. With sending on, the notetaker looks every 60 seconds for finished meetings and sends each to Cortex once any rewrite
   is over and its text has stopped growing.
6. Cortex saves the text and queues a job. The worker splits it into timed segments, suggests candidate links, and, only
   if a language model is configured, adds a summary, translations and proposed commitments. A person confirms links and
   commitments.

With Graph switched on, `cortex-graph` also asks Microsoft 365 every 15 minutes for what approved users' meetings left
behind and stores it the same way as step 6 takes it over. It connects out to `login.microsoftonline.com` and
`graph.microsoft.com` only, and nothing connects to it.

## What is stored where

| Where | Contents |
|---|---|
| Volume `pgdata` | Meetings and transcripts (Vexa) |
| Volume `state` | Vexa's own state |
| Volume `models` | Downloaded speech model |
| Volume `panel`: `state.json` | Per meeting: pauses, meeting link ID and title. Dropped 48 hours after it last ran. |
| Volume `panel`: `private.json` | The private meeting lists, once saved |
| Volume `panel`: `microsoft.json` | The Microsoft app's IDs and secret, and which calls were already joined |
| Volume `panel`: `audio/` | Meeting audio, until the rewrite has looked at it (at most about a day) |
| Volume `panel`: `transcripts/` | Rewritten transcripts |
| Volume `panel`: `cortex.json` | Once sending has been on: when it was switched on, and what became of each meeting |
| `models/` beside `deploy/` on the server | The two models the rewrite needs |
| Volume `cortex-data` | `cortex.db`; `communications/<id>/` with the source text or media and exported files; `candidates/<id>/communications/` with pointers for confirmed links |
| `deploy/.env` on the server | Passwords, tokens and settings |
| Inside the `vexa` container | Bot logs, lost when it is rebuilt |

**Delete** on the page removes a meeting from Vexa, its audio and its rewritten transcript. The calendar link is kept by Vexa.

Volume names are prefixed with `teams-notetaker_`. Raw transcripts in Cortex are never altered; corrections are kept
beside them.

## Trust boundaries

- The compose ports are bound to the server itself. The notetaker page is published to the web by the server's own
  setup, outside this repository, and asks for a sign-in. Cortex is not published.
- The relay accepts audio only with the relay token.
- The page has one shared sign-in. Whoever has it can read and delete transcripts, change the private lists and connect
  or disconnect the calendar and Microsoft.
- The Microsoft app for joining can read every chat and user in the organisation. The code alone limits what is read.
  Its secret is in the `panel` volume, readable only by the file's owner, not encrypted. The `bangla` service mounts the
  same volume. See [Protect the Microsoft access](OPERATIONS.md#protect-the-microsoft-access).
- The private lists stop the notetaker joining by itself. They do not stop a person pasting a link, and do not restrict
  who can read a saved transcript.
- Meeting titles and chats come from others. The page inserts them as text, never as HTML.
- Every Cortex API call needs a token or a session, also from inside the compose network. `/health`, the static page and
  the sign-in addresses under `/auth/` need none. The administrator token can do everything. The ingest token can only
  add communications. Sign-in is described [below](#sign-in-and-access).
- Meeting text, mail and model output are untrusted. The web pages insert them as text, never as HTML, and Cortex sends
  headers that allow scripts only from itself.
- The language model address is trusted: transcripts are sent to it. Keep it local.
- Cortex's Graph credentials are given only to `cortex-graph`, and its sign-in ones only to `cortex-api`. Some of the
  Graph permissions reach the whole tenant; the code alone limits them to approved users.
- The deploy key can only run the deploy script, but that script runs what is on `main`.

## Sign-in and access

With the four sign-in settings, `cortex-api` sends the browser to Microsoft (authorization code with PKCE) and, on the
way back, fetches the token and Microsoft's signing keys from `login.microsoftonline.com`. A person is keyed by `oid`.
The session is a random value in a cookie, kept as a hash in the database for 8 hours. It needs the address people open
(`CORTEX_PUBLIC_URL`); staff need HTTPS there, which the server does not provide yet.

Roles (`none`, `member`, `manager`, `admin`) and grants (candidate, department, single record) are read from the database
on every request. One rule in `access.py` decides which records a person sees, and every read path applies it; see the
[Cortex README](../cortex/README.md#sign-in-and-access). Because a record's analysis uses summaries of other records,
the worker draws history only from unrestricted records about a subset of the same candidates, notes which it used, and
the analysis is withheld from anyone who cannot open one of them.

## Failure behaviour

| What fails | What happens |
|---|---|
| Cortex is down or refuses the token | Meetings are still transcribed. Sending is retried with growing gaps, up to one hour. |
| Cortex rejects a meeting (other 4xx) | It is marked "Refused by Cortex" and not tried again. |
| Cortex does not build or start during a deploy | The notetaker is deployed; the run is marked failed. |
| A Cortex test fails in CI | Nothing is deployed, the notetaker included. |
| Sign-in fails | The page says so; the log has only the kind of error. The administrator token still works. |
| Microsoft refuses or throttles a Graph request | The error code is shown in Sync health and the next run tries again. The deploy does not notice. |
| The worker dies during a job | Its lease runs out after up to 2 minutes and the job is queued again. After 3 attempts it is marked failed; **Retry** starts over. |
| No speech recognition, or a configured language model that cannot be reached | The job is marked failed; **Retry** starts it again. With no language model configured, the record is stored without analysis. |
| The notetaker restarts | Pauses stay in force. Sending continues from its record on disk. |
| The private lists cannot be read | Nothing is joined by itself until they are saved again. Pasted links still work. |
| Microsoft refuses or throttles the joining app, or its secret expires | The page shows the error on the Microsoft line. It tries again. Meetings started meanwhile can be missed. |
| Who is in a meeting's chat cannot be read, with people or departments listed | It does not join. After 3 tries it gives up on that meeting. |
| A meeting starts when the limit is reached | One started by people is tried again for 10 minutes, then missed. A pasted link is refused. |
| A calendar setting cannot be changed | It is logged and tried again in 30 seconds. A meeting not yet allowed is not joined. |
| Vexa cannot be asked which meetings are on | The page says so. Pause and Resume still work. Untagged audio follows every known pause. |
| The Bangla rewrite fails | Tried 3 times, then the audio is deleted and the live transcript stays. |
| The disk is full | Audio is not kept. The live transcript goes on. |
| The notetaker's record of what was sent is unreadable | Sending starts again from that moment; earlier unsent meetings stay unsent. |

## The notetaker to Cortex contract

`POST <CORTEX_URL>/api/ingest/text`, with `Authorization: Bearer <CORTEX_TOKEN>`. Redirects are not followed.

```json
{
  "title": "Teams meeting 2027-01-05 14:00 UTC",
  "text": "WEBVTT\n\n00:00:03.000 --> 00:00:05.500\n<v Speaker name>What was said\n",
  "participants": [],
  "kind": "meeting",
  "consent": true,
  "occurred": "2027-01-05T14:00:00+00:00",
  "external_id": "17-1799157600",
  "source": "notetaker"
}
```

- `external_id` is Vexa's meeting number and the start time in seconds, because Vexa numbers meetings from 1 again if its
  database is made anew. Cortex keeps one record per `source` and `external_id`. Sending the same one
  again returns the existing record and does not change its text.
- A success is any 2xx: `{"id": "...", "created": true}`, or `{"id": null, "created": false, "deleted": true}` for one
  that was deleted in Cortex.
- 401, 403, 404, 405, 408, 429, 5xx and network errors are retried. Any other 4xx is final. The transcript may be at most
  2,000,000 characters.
- `consent` is `true` because the operator set `CORTEX_NOTICE=confirmed`.

The defaults for `CORTEX_URL` and `CORTEX_TOKEN` in `deploy/compose.yaml` point at the Cortex beside the notetaker when
`COMPOSE_PROFILES` is set. Setting them in `.env` points the notetaker at another Cortex.
