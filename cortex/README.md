# Cortex

**A pilot, not a production release.** It stores communications (meeting transcripts, audio, mail), links them to
candidates, and supports review, corrections, commitments, coverage and search. People can sign in with Microsoft and
see what their role and grants allow. It needs no paid transcription or hosted model service. How it runs beside the
notetaker is in the [repository README](../README.md).

## What is here

| Path | What it is |
|---|---|
| `cortex/api.py`, `cortex/static/` | API and web page |
| `cortex/signin.py`, `cortex/access.py` | Sign-in with Microsoft; who may see what |
| `cortex/store.py` | SQLite database and files; delete |
| `cortex/worker.py` | Job processing with recovery |
| `cortex/web.py` | Security headers and request size limits |
| `cortex/speech.py`, `cortex/intelligence.py` | Transcript parsing, optional speech recognition and local language model |
| `cortex/graph.py` | Optional Microsoft Graph polling, off by default ([Teams](docs/TEAMS.md)) |
| `desktop/flow.py` | Local microphone dictation window |
| `scripts/` | `demo`, `import_candidates`, `backup`, `restore`, `benchmark_asr` |
| `fixtures/banglish.vtt` | Synthetic transcript |
| `tests/` | Tests on synthetic data |

## Run it locally

Python 3.11, from this folder. No model or Microsoft credentials needed.

```sh
python -m venv .venv
. .venv/bin/activate              # Windows PowerShell: .venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
cp .env.example .env              # PowerShell: Copy-Item .env.example .env
python -c "import secrets; print(secrets.token_urlsafe(32))"
# put that value in .env as CORTEX_ADMIN_TOKEN (at least 24 characters)
python -m pytest
python -m scripts.demo
uvicorn cortex.api:app --host 127.0.0.1 --port 8000
```

Open http://127.0.0.1:8000, open **Use the administrator token** if it is closed, and enter the token. It is kept only
in the page, so a reload asks again. The demo adds one synthetic record; with no language model configured it says that
translation and commitments are unavailable. Run `python -m cortex.worker` in a second terminal to process new records.
There is no `/docs` page: it needs scripts from another site, which the security headers forbid.

Candidates can be imported from a CSV with the columns `id,name,email,aliases,owner` and, optionally, `department`
(aliases separated by `|`): `python -m scripts.import_candidates candidates.csv`. Confirm suggested links under
**Identity review**, then use **Retry / reanalyze** to include the confirmed history.

## Settings

Read from the environment or `.env`.

| Setting | Default | Meaning |
|---|---|---|
| `CORTEX_ADMIN_TOKEN` | none | Full access, to appoint the first administrator and for emergencies. 24 characters or more, or it is refused. |
| `CORTEX_INGEST_TOKEN` | none | Can only add communications. Optional, 24 characters or more. |
| `CORTEX_SIGNIN_TENANT_ID`, `CORTEX_SIGNIN_CLIENT_ID`, `CORTEX_SIGNIN_CLIENT_SECRET` | empty | Entra app for sign-in |
| `CORTEX_PUBLIC_URL` | empty | Address people open: `https://...`, or `http://localhost:PORT` for a test. No path. |
| `CORTEX_DATA` | `./data` | Database and files |
| `CORTEX_MAX_UPLOAD_MB` | `250` | Largest audio upload or Graph recording |
| `CORTEX_LLM_URL` | `http://127.0.0.1:11434` | Ollama-compatible model server |
| `CORTEX_LLM_MODEL` | empty | Model name. Empty means no AI analysis. |
| `CORTEX_EMBED_MODEL` | empty | Optional reranking model for Ask |
| `CORTEX_ASR_MODEL` | `large-v3` | Speech model, or a local model directory |
| `CORTEX_ASR_DEVICE`, `CORTEX_ASR_COMPUTE` | `cpu`, `int8` | Speech hardware settings |
| `CORTEX_DIARIZATION_MODEL`, `HF_TOKEN` | empty | Optional speaker separation |
| `GRAPH_*` | off | See the [developer guide](../docs/DEVELOPER_GUIDE.md) and `.env.example` |

Sign-in is on only when all four of its settings are there and well formed. The server's deployment passes on only the
two tokens and the two `CORTEX_LLM_*` settings, the four sign-in settings to its API service alone, and the `GRAPH_*`
settings to its Graph service alone.

## API

Programs send `Authorization: Bearer <token>`. The web page uses the session of the person signed in, who gets what
their [role](#sign-in-and-access) allows.

| Who | Addresses |
|---|---|
| anyone | `GET /health`, the page, and sign-in under `/auth/` |
| ingest token, manager, admin | `POST /api/ingest/text` (JSON, see [the contract](../docs/ARCHITECTURE.md#the-notetaker-to-cortex-contract)), `POST /api/ingest/audio` (form) |
| administrator token | Everything under `/api/`. The routes, with the roles each allows, are in `cortex/api.py`. |

## Speech and language models

```sh
pip install -r requirements-ml.txt
ollama pull qwen3:8b              # example models; check licences and capacity
ollama pull bge-m3
```

Set `CORTEX_LLM_MODEL=qwen3:8b` and optionally `CORTEX_EMBED_MODEL=bge-m3`. Transcripts are sent to
`CORTEX_LLM_URL`, so it must be a server you control. Speech models are downloaded on first use; pre-download them for
offline use. Speaker separation needs FFmpeg, `pyannote.audio` (not in the requirements file) and acceptance of the
model's terms; it labels speakers and does not identify people. No real model has been run or measured here; see
[Bangla and Banglish quality](docs/BANGLISH_QA.md).

## Docker

Two different setups:

- **This folder's `compose.yaml`**, after creating `.env`: `docker compose up --build`. API and page on
  `127.0.0.1:8000`, a worker with speech recognition, and with `--profile graph` the Graph polling. Inside a container
  `127.0.0.1` is not your computer, so point `CORTEX_LLM_URL` at an address the containers can reach. This setup has not
  been built or run.
- **The server's `deploy/compose.yaml`**: text only, no speech or ML packages, 256 MB per service, port `18600` on the
  server itself. See [operations](../docs/OPERATIONS.md).

## Sign-in and access

How to switch it on: [operations](../docs/OPERATIONS.md#turn-on-sign-in). A new person can sign in and sees nothing
until an administrator gives them a role under **People**. A change applies to their next request.

| Role | Sees | May also |
|---|---|---|
| none | nothing | |
| member | unrestricted records whose confirmed candidates are all granted to them, and records granted one by one | correct transcripts, update commitments, ask |
| manager | every unrestricted record, and restricted ones granted to them one by one | import, edit candidates, confirm links, retry |
| admin | everything | delete, restrict, coverage, audit, people |

- A grant names a candidate, a department (of candidates) or a single record.
- A record with no confirmed candidate reaches a member only by a single-record grant, so what members see depends on
  links being confirmed.
- **Restricted** (for HR, legal and similar) is set on a record by an administrator.
- What someone may not see answers as if it did not exist.
- A summary that used a record its reader cannot open is withheld, with its translations and commitments. Ask for the
  record to be analysed again (**Retry / reanalyze**, manager or admin).

## Behaviour to know

- **Duplicates.** A record is identified by its source and external identifier. Manual imports without one are
  identified by their content, title, participants, date and kind.
- **Recovery.** A worker holds a job with a 2 minute lease that it renews. If it stops, the job is queued again when
  the lease ends. A restart counts as an attempt; after 3 the job is failed until you press **Retry / reanalyze**.
- **Delete.** **Delete** then **Confirm delete** on a record removes it, its files and derived data, and prevents it
  from being imported again (also by hand, with identical content).
- **Backup.** `python -m scripts.backup OUTPUT.tar.gz` while services run. `python -m scripts.restore INPUT.tar.gz`
  into an empty `CORTEX_DATA`, with every Cortex service stopped.
- **Headers.** Every response has a strict content security policy and headers against framing, type sniffing and
  referrers; API and sign-in responses are not cached. Request bodies are limited in size, and an audio upload is
  refused before it is read if the caller may not import.

## Limits

- Sign-in and the access rules are tested with a stand-in for Microsoft only: no real Entra tenant, and no acceptance
  test in a browser on the server.
- The shared administrator token still exists: whoever has it can read and delete everything.
- A single-record grant shows that record's own text, even where it is about other candidates too.
- A transcript can mention other candidates by name; access follows the confirmed links, not the words.
- No real candidate data on a shared address until the [gates](docs/SECURITY.md) are met.
- Deleting a record does not rewrite summaries of other records that used it as history.
- A backup made before a deletion still holds the item.
- The "do not import again" note left by a delete has no undo.
- Delete is refused while the record's job runs.
- No paging. Communications shows the newest 100 (search for older ones); Identity review, Commitments and Audit show
  500 rows; Coverage shows 500 calls and 30 sync runs. Ask looks at the newest 1,000 ready records.
- One machine: SQLite and a local folder. No rate limiting, encryption at rest or retention periods.
- Search matches words; it does not match Bangla script with Romanized Bangla.

## Desktop dictation

On Windows with Python, Tk and a microphone: `pip install -r desktop/requirements.txt` (it includes the other two
requirement files), then `python -m desktop.flow` from this folder. Start, dictate (5 minutes at most), Stop, review,
Copy. Nothing is recorded in the background, and the audio stays on the computer. With a language model configured, the
modes **english**, **polished email** and **polished Teams message** send the text to `CORTEX_LLM_URL`. Not tested on a
real device.

## More

[Developer guide](../docs/DEVELOPER_GUIDE.md) · [Security](docs/SECURITY.md) · [Teams](docs/TEAMS.md) ·
[Bangla and Banglish quality](docs/BANGLISH_QA.md) · [Plan](../docs/PLAN.md)
