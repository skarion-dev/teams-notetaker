# Architecture

## Components

| Service | Runs | Does |
|---|---|---|
| `vexa` | Vexa, with the fixes in `deploy/` | The meeting bot, its API and its transcripts |
| `postgres` | Postgres | Vexa's database |
| `whisper` | faster-whisper server, on the processor | Speech to text |
| `notetaker` | `notetaker.py` | The notetaker page (port 18500), the pause relay (port 18501) and the sending to Cortex |
| `cortex-api` | `cortex/`, text only | Cortex's API and web page (server port 18600) |
| `cortex-worker` | same image | Processes queued communications |
| `cortex-graph` | same image | Polls Microsoft Graph, when switched on |

`cortex-api` and `cortex-worker` exist only with `cortex` in `COMPOSE_PROFILES`, `cortex-graph` only with
`cortex,graph`. All are in `deploy/compose.yaml`. `cortex/compose.yaml` is a separate setup for running Cortex on its
own, with a speech worker and optional Graph polling; the server does not use it.

## Data flow

1. Someone pastes a Teams link on the notetaker page. The panel asks Vexa to send a bot, with recording off.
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

## What is stored where

| Where | Contents |
|---|---|
| Volume `pgdata` | Meetings and transcripts (Vexa) |
| Volume `state` | Vexa's own state |
| Volume `models` | Downloaded speech model |
| Volume `panel` | `state.json` (pause state) and, once sending has been on, `cortex.json` (when it was switched on, and what became of each meeting) |
| Volume `cortex-data` | `cortex.db`; `communications/<id>/` with the source text or media and exported files; `candidates/<id>/communications/` with pointers for confirmed links |
| `deploy/.env` on the server | Passwords, tokens and settings |
| Inside the `vexa` container | Bot logs, lost when it is rebuilt |

Volume names are prefixed with `teams-notetaker_`. Raw transcripts in Cortex are never altered; corrections are kept
beside them.

## Trust boundaries

- The compose ports are bound to the server itself. The notetaker page is published to the web by the server's own
  setup, outside this repository, and asks for a sign-in. Cortex is not published.
- The relay accepts audio only with the relay token.
- Every Cortex API call needs a token or a session, also from inside the compose network. `/health`, the static page and
  the sign-in addresses under `/auth/` need none. The administrator token can do everything. The ingest token can only
  add communications. Sign-in is described [below](#sign-in-and-access).
- Meeting text, mail and model output are untrusted. The web pages insert them as text, never as HTML, and Cortex sends
  headers that allow scripts only from itself.
- The language model address is trusted: transcripts are sent to it. Keep it local.
- The Graph credentials are given only to `cortex-graph`, and the sign-in ones only to `cortex-api`. Some of its
  permissions reach the whole tenant; the code alone limits them to approved users.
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
| The notetaker restarts | A pause stays in force. Sending continues from its record on disk. |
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
