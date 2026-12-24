# Skarion Cortex v2 — developer handover

**Status: runnable administrator-only pilot, not a production release.** Built directly on the supplied `cortex/store.py`, `speech.py`, `intelligence.py` and `worker.py` foundation. No Recall.ai, Fireflies, Granola, paid transcription API or hosted LLM API required. Microsoft licensing, supported Graph access, recording policies and infrastructure remain external dependencies.

## What is here

- FastAPI + same-origin web UI: communications, upload, candidate directory/timeline, identity review, transcript corrections, commitment review, coverage reconciliation, Ask Cortex, audit.
- SQLite WAL persistent job queue, canonical file archive, raw source, immutable ASR text, append-only correction versions, verified candidate folder pointers. Single-machine pilot only.
- Local faster-whisper multilingual speech pipeline; optional local diarization, local Ollama JSON extraction and embeddings. No model weights or private data included.
- Microsoft Graph polling for approved users' existing scheduled-meeting transcripts, optional ad hoc transcripts and scheduled recordings, call metadata, and approved business mailboxes. Disabled by default. No bypass of participant consent, Microsoft permissions, or tenant restrictions.
- Cortex Flow: local, explicit Windows-compatible microphone dictation GUI with copy-to-clipboard; not an always-listening recorder or OS-wide injection tool.
- Synthetic Banglish VTT, candidate CSV import, WER benchmark script, interrupted job recovery, Docker and tests.

## Quickstart (no ML or Microsoft credentials needed)

Python 3.11 recommended; run from this repository root.

```sh
python -m venv .venv
# Windows PowerShell: .venv\Scripts\Activate.ps1
# macOS/Linux: source .venv/bin/activate
pip install -r requirements-dev.txt
# Copy .env.example to .env (PowerShell: Copy-Item .env.example .env)
python -c "import secrets; print(secrets.token_urlsafe(32))"
# Set CORTEX_ADMIN_TOKEN in .env to the generated value; separate ingestion token optional.
python -m pytest -q
python -m scripts.demo
uvicorn cortex.api:app --host 127.0.0.1 --port 8000
```

Open http://127.0.0.1:8000 and enter the admin token. The synthetic record appears with original Banglish and source times. With no LLM configured, the system explicitly reports that translation and commitment extraction are unavailable. Start `python -m cortex.worker` in another terminal for continuous processing. API docs: `/docs`. Do not expose this pilot to the public internet. Set a strong ingestion token only for a trusted uploader. The ingestion token cannot read records.

## Enable self-hosted speech and intelligence

```sh
pip install -r requirements-ml.txt
# Install FFmpeg if using optional diarization; follow pyannote and GPU installation docs.
# Install Ollama locally, then (example models, verify licenses and local capacity):
ollama pull qwen3:8b
ollama pull bge-m3
```

Set `CORTEX_LLM_MODEL=qwen3:8b`, optionally `CORTEX_EMBED_MODEL=bge-m3`, and `CORTEX_LLM_URL=http://127.0.0.1:11434` in `.env`. This URL is an administrator-controlled trusted model endpoint; do not point it at a public service. Set `CORTEX_ASR_MODEL=large-v3` (or a vetted local CTranslate2 directory), `CORTEX_ASR_DEVICE=cpu`, `CORTEX_ASR_COMPUTE=int8`. For CUDA consult the current CTranslate2 compatibility requirements; benchmark before changing. Initial model downloads require internet; use pinned, pre-downloaded vetted weights for offline operation. Optional pyannote requires compatible packages, model terms acceptance and a download token; it labels speakers, never identifies them biometrically. The app doesn't train a model or prove Banglish accuracy by itself.

Run the worker and upload an authorized WAV/MP3/M4A/MP4/FLAC/OGG/WebM. Review raw ASR, corrections, English interpretation and evidence-linked commitments. For production candidates, import CSV with columns `id,name,email,aliases,owner`, aliases pipe-separated: `python -m scripts.import_candidates candidates.csv`. Verify associations in the review queue, then reanalyze to include confirmed historical context.

## Docker

After creating `.env`, run `docker compose up --build`. The browser binds to loopback. Set the local model URL to an internal reachable model host if using Docker; localhost within a container is not the host machine. Default CPU speech worker; GPU runtime setup is not included. `docker compose --profile graph up --build` starts Graph only after its explicit gates and permissions are set. Docker build was not executed in the handover environment.

## Teams

Read `docs/TEAMS.md` before adding secrets or granting permissions. Start with test users, not the entire tenant. Graph collects **existing authorized artifacts**, not audio from a meeting that was never recorded. It polls call records to reveal unreconciled calls, not to assert wrongdoing. It does not auto-join meetings or secretly record microphones. The supported auto-recording / policy recording feasibility work is specified as a separate blocking milestone.

## Desktop

On Windows with Python/Tk and working microphone: `pip install -r desktop/requirements.txt`, then `python -m desktop.flow` from repo root. Click Start, dictate, Stop, review, Copy. Optional local LLM rewrites to English or polished text. No automatic upload, global hotkey, Windows installer, system audio capture, or background recording. GUI shortcuts work only while focused. Test microphone and models on target Windows devices.

## Tests and limitations

The included unit/integration suite exercises API authentication, authorization attestation, import deduplication, Banglish VTT parsing, worker processing, candidate confirmation/rejection, correction preservation, coverage disposition, mock Graph import and source-quote validation. Live Graph, real ASR, real Ollama, desktop microphones, Docker and production concurrency were not verified here. See `docs/DELIVERY_MATRIX.md`, `docs/DEVELOPER_PLAN.md`, `docs/SECURITY.md` and `docs/BANGLISH_QA.md` for remaining work and go/no-go gates.
