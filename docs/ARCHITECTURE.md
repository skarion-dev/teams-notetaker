# Architecture

## Components

| Service | Runs | Does |
|---|---|---|
| `vexa` | Vexa, with the fixes in `deploy/` | The meeting bot, its API and its transcripts |
| `postgres` | Postgres | Vexa's database |
| `whisper` | faster-whisper server, on the processor | Speech to text |
| `notetaker` | `notetaker.py` | The page (port 18500), pause relay (port 18501), joining, sending to Cortex, saving to SharePoint |
| `bangla` | `deploy/bilingual.py` | After a meeting: the Bangla rewrite, and the recording that is saved |
| `cortex-api` | `cortex/`, text only | Cortex's API and web page (server port 18600) |
| `cortex-worker` | same image | Processes queued communications |
| `cortex-graph` | same image | Polls Microsoft Graph, when switched on |

`cortex-api` and `cortex-worker` exist only with `cortex` in `COMPOSE_PROFILES`, `cortex-graph` only with
`cortex,graph`. All are in `deploy/compose.yaml`. `cortex/compose.yaml` is a separate setup for running Cortex on its
own, with a speech worker and optional Graph polling; the server does not use it.

## Data flow

1. Someone pastes a Teams link on the notetaker page, or a meeting is found in a connected calendar or in Teams
   (`deploy/org_meetings.py`). Vexa sends a bot, with recording off.
2. The bot sends audio to the relay. While paused, the relay answers with an empty result and Whisper gets nothing.
   After Resume it drops words that fall in a pause, because Vexa resends unconfirmed audio.
3. Vexa stores the transcript. The page reads it from Vexa.
4. With sending on, the notetaker looks every 60 seconds for finished meetings and sends each to Cortex once its text
   has stopped growing.
5. Cortex saves the text and queues a job. The worker splits it into timed segments, suggests candidate links, and, only
   if a language model is configured, adds a summary, translations and proposed commitments. A person confirms links and
   commitments.

With Graph switched on, `cortex-graph` also asks Microsoft 365 every 15 minutes for what approved users' meetings left
behind and stores it the same way as step 5 takes it over. It connects out to `login.microsoftonline.com` and
`graph.microsoft.com` only, and nothing connects to it.

### After the meeting

The relay keeps each speaker's audio in the `panel` volume, not what is said while paused. `bangla` works while no
meeting is on (after 24 hours it no longer waits).

1. It rewrites the transcript if someone spoke Bangla. It gives up after 3 failures.
2. With saving on, it mixes all tracks on one timeline into one mono recording: AAC in `.m4a`, or `.wav` if that fails.
3. It deletes the raw audio.

`deploy/archive.py`, in the `notetaker` container, looks every 60 seconds. It saves a finished call once `bangla` is
done with it and its text has not changed since the last look:

1. Makes `Calls/<year>/<call>` in the site's default document library. The time in the name is in the time zone of the
   browser that turned saving on.
2. Uploads `transcript.txt`, then the recording in pieces. The recording is done when SharePoint reports the same size.
3. Records the call in `calls.json`, and only then deletes the local recording.
4. Matches the candidates against the title, speaker names and text, and puts a `.url` link in `Candidates/<name>/` for
   each sure match. Unclear ones wait for a person on the page.

A call with no text and no recording is given up on after 10 unchanged looks. It connects out to
`login.microsoftonline.com`, `graph.microsoft.com`, the site's upload addresses and, if set, the alert link.

## What is stored where

| Where | Contents |
|---|---|
| Volume `pgdata` | Meetings and transcripts (Vexa) |
| Volume `state` | Vexa's own state |
| Volume `models` | Downloaded speech model |
| Volume `panel` | `state.json` (pause state) and, once sending has been on, `cortex.json` (when it was switched on, and what became of each meeting) |
| Volume `panel`, `audio/<meeting>/` | Raw audio, until `bangla` is done with it |
| Volume `panel`, `transcripts/` | Rewritten transcripts of meetings with Bangla |
| Volume `panel`, `archive/` | `settings.json` (app secret, site, alert link), `audio/` (recordings not uploaded yet), `calls.json`, `candidates.json` |
| The chosen SharePoint site | `Calls/` (recordings and transcripts) and `Candidates/` (links) |
| Volume `cortex-data` | `cortex.db`; `communications/<id>/` with the source text or media and exported files; `candidates/<id>/communications/` with pointers for confirmed links |
| `deploy/.env` on the server | Passwords, tokens and settings |
| Inside the `vexa` container | Bot logs, lost when it is rebuilt |

Volume names are prefixed with `teams-notetaker_`. Raw transcripts in Cortex are never altered; corrections are kept
beside them.

## Trust boundaries

- The compose ports are bound to the server itself. The notetaker page is published to the web by the server's own
  setup, outside this repository, and asks for a sign-in. Cortex is not published.
- The relay accepts audio only with the relay token.
- Every Cortex API call needs a token, also from inside the compose network. `/health` and the static page
  need none. The administrator token can do everything. The ingest token can only add communications.
- Meeting text, mail and model output are untrusted. The web pages insert them as text, never as HTML, and Cortex sends
  headers that allow scripts only from itself.
- The language model address is trusted: transcripts are sent to it. Keep it local.
- The storage app has `Sites.Selected` and write access to one site, so its secret reaches that site only. The secret
  and the alert link are in `settings.json` (mode 600). The page never shows them again.
- The Microsoft token is never sent to an upload address, and redirects are not followed with it.
- Who may hear a saved call is decided by the SharePoint site's members, not by the notetaker.
- Alerts and the saving log carry counts, reasons and error types, no names, titles or links.
- The app for joining meetings is separate, and its secret can read the organisation's chats.
- Cortex's Microsoft credentials are given only to `cortex-graph`. Some of its permissions reach the whole tenant; the
  code alone limits them to approved users.
- The deploy key can only run the deploy script, but that script runs what is on `main`.

## Failure behaviour

| What fails | What happens |
|---|---|
| Cortex is down or refuses the token | Meetings are still transcribed. Sending is retried with growing gaps, up to one hour. |
| Cortex rejects a meeting (other 4xx) | It is marked "Refused by Cortex" and not tried again. |
| Cortex does not build or start during a deploy | The notetaker is deployed; the run is marked failed. |
| A Cortex test fails in CI | Nothing is deployed, the notetaker included. |
| Microsoft refuses or throttles a Graph request | The error code is shown in Sync health and the next run tries again. The deploy does not notice. |
| The worker dies during a job | Its lease runs out after up to 2 minutes and the job is queued again. After 3 attempts it is marked failed; **Retry** starts over. |
| No speech recognition, or a configured language model that cannot be reached | The job is marked failed; **Retry** starts it again. With no language model configured, the record is stored without analysis. |
| The notetaker restarts | A pause stays in force. Sending continues from its record on disk. |
| The notetaker's record of what was sent is unreadable | Sending starts again from that moment; earlier unsent meetings stay unsent. |

Saving to SharePoint:

| What fails | What happens |
|---|---|
| One upload fails | Tried again with growing gaps, up to one hour. Other calls go on. A retry makes no second folder or copy. |
| Microsoft throttles | The round ends and the wait Microsoft asks for is kept. |
| The secret expired, or write access was removed | Nothing is lost: recordings wait on the server. The page says why, and an alert is sent. |
| The recording cannot be made | Raw audio is kept and tried again for 7 days, and the call is not saved meanwhile. Then the audio is deleted and the text is saved without it, with an alert. |
| `.m4a` cannot be made | A `.wav` is saved instead. It is about five times larger. |
| Vexa cannot be reached | Nothing is saved. After an hour an alert is sent. |
| A finished call stays unsaved | An alert after 3 hours, or 27 hours while `bangla` still has its audio. |
| The notetaker restarts | It goes on from `calls.json`. |

Each kind of alert is sent at most once a day while it lasts. "Saved without audio" is sent once for each such call.
The page shows problems also with no alert link.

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
