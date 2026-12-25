# Graph Report - teams-notetaker  (2026-12-25)

## Corpus Check
- 56 files · ~51,476 words
- Verdict: corpus is large enough that graph structure adds value.
- Unclassified: 11 file(s) not represented in the graph (top: (none) 5, .example 1, .worker 1)

## Summary
- 1321 nodes · 2871 edges · 70 communities (51 shown, 19 thin omitted)
- Extraction: 98% EXTRACTED · 2% INFERRED · 0% AMBIGUOUS · INFERRED: 64 edges (avg confidence: 0.86)
- Token cost: 0 input · 0 output

## Graph Freshness
- Built from commit: `6d588cba`
- Run `git rev-parse HEAD` and compare to check if the graph is stale.
- Run `graphify update .` after code changes (no API cost).

## Community Hubs (Navigation)
- Cortex: Microsoft Graph polling and its tests
- Cortex: speech, language model and desktop dictation
- Cortex: API routes
- Notetaker: sending finished meetings to Cortex
- Joining meetings people start, and private lists
- Bangla rewrite: watching for finished meetings
- Tests: joining meetings people start
- Notetaker: talking to Vexa
- CI/CD workflow
- Tests: deploy scripts
- Cortex tests: processing and recovery
- Joining: requests to Microsoft, and helper scripts
- Cortex: delete, clean-up and their tests
- Teams bot patches and their tests
- Cortex: uploads and their tests
- Cortex: database and records
- Cortex compose file
- Tests: notetaker page and calendar
- Compose: Vexa service
- Notetaker: pause state of each meeting
- Notetaker: page and relay servers
- Cortex: backup and restore
- Cortex: web page script
- Compose: notetaker settings
- Calendar: approving meetings one by one
- Bangla rewrite: transcribing
- Docs: operations
- Relay: silencing paused speech
- Tests: pause and relay audio
- Compose: Graph settings
- Compose: Postgres service
- Docs: developer guide
- Tests: private lists
- Compose: logging
- Tests: relay uploads
- Docs: README
- Notetaker: calendar connection
- Notetaker: joining and matching links
- Cortex worker: job leases
- Docs: links between documents
- Docs: Cortex README
- Compose: Cortex API service
- Compose: Cortex Graph service
- Compose: Cortex worker service
- Compose: Bangla rewrite service
- Docs: plan
- Server setup and deploy scripts
- Compose: volumes and top level
- Compose: notetaker service
- Compose: shared Cortex settings
- Tests: Bangla rewrite wording
- Compose: Cortex tokens and model
- Compose: Whisper service
- Notetaker: keeping meeting audio
- Tests: finished meetings and rewrite limits
- Cortex: security headers and size limits
- Docs: architecture
- Cortex tests: setup
- Teams page fixes in the bot's browser
- Docs: Teams and Graph
- Relay: clip length
- Tests: stand-in for Vexa
- Docs: security
- Tests: stand-in for Microsoft
- Publish script

## God Nodes (most connected - your core abstractions)
1. `Tests` - 66 edges
2. `db()` - 51 edges
3. `Meetings` - 34 edges
4. `Deploy` - 32 edges
5. `process_one()` - 28 edges
6. `Sending` - 27 edges
7. `State` - 25 edges
8. `get()` - 23 edges
9. `root()` - 23 edges
10. `chat()` - 23 edges

## Surprising Connections (you probably didn't know these)
- `What is stored where` --references--> `db()`  [INFERRED]
  docs/ARCHITECTURE.md → cortex/cortex/store.py
- `main()` --uses--> `OrgMeetings`  [INFERRED]
  notetaker.py → deploy/org_meetings.py
- `main()` --uses--> `Privacy`  [INFERRED]
  notetaker.py → deploy/privacy.py
- `test_graph_scope()` --calls--> `run_once()`  [EXTRACTED]
  cortex/tests/test_core.py → cortex/cortex/graph.py
- `test_coverage()` --calls--> `db()`  [EXTRACTED]
  cortex/tests/test_core.py → cortex/cortex/store.py

## Import Cycles
- None detected.

## Communities (70 total, 19 thin omitted)

### Community 0 - "Cortex: Microsoft Graph polling and its tests"
Cohesion: 0.05
Nodes (55): approved(), approved_mailboxes(), calls_filter(), check(), check_user(), calls(), mail(), recordings() (+47 more)

### Community 1 - "Cortex: speech, language model and desktop dictation"
Cohesion: 0.05
Nodes (24): analyze(), answer(), llm(), matches(), contains(), rerank(), diarizer(), model() (+16 more)

### Community 2 - "Cortex: API routes"
Cohesion: 0.09
Nodes (34): ask(), Ask, audio(), audit(), auth(), bad(), candidate(), Candidate (+26 more)

### Community 3 - "Notetaker: sending finished meetings to Cortex"
Cohesion: 0.09
Nodes (6): as_vtt(), moment(), Outbox, ended(), said(), Sending

### Community 4 - "Joining meetings people start, and private lists"
Cohesion: 0.07
Nodes (5): iso(), OrgMeetings, Refused, _clean(), Privacy

### Community 5 - "Bangla rewrite: watching for finished meetings"
Cohesion: 0.09
Nodes (11): attempt(), busy(), epoch(), look(), peak_memory(), vexa(), waiting(), who_spoke() (+3 more)

### Community 6 - "Tests: joining meetings people start"
Cohesion: 0.21
Nodes (6): chat(), event(), Meetings, said(), stamp(), thread()

### Community 7 - "Notetaker: talking to Vexa"
Cohesion: 0.07
Nodes (16): all_meetings(), as_text(), being_checked(), cortex_on(), final_lines(), final_path(), keep_arming(), main() (+8 more)

### Community 8 - "CI/CD workflow"
Cohesion: 0.06
Nodes (38): cancel-in-progress, group, defaults, runs-on, steps, timeout-minutes, run, concurrency (+30 more)

### Community 10 - "Cortex tests: processing and recovery"
Cohesion: 0.13
Nodes (27): get(), search(), process_one(), ingest(), put(), test_auth_and_consent(), test_correction_preserves_raw(), test_coverage() (+19 more)

### Community 11 - "Joining: requests to Microsoft, and helper scripts"
Cohesion: 0.11
Nodes (11): distance(), main(), words(), main(), meeting(), press(), send(), call_event() (+3 more)

### Community 12 - "Cortex: delete, clean-up and their tests"
Cohesion: 0.11
Nodes (22): lifespan(), Busy, delete(), init(), remove_files(), root(), sweep(), main() (+14 more)

### Community 13 - "Teams bot patches and their tests"
Cohesion: 0.08
Nodes (17): fs, zlib, dataIndex(), descriptions(), isData(), keepDataAt(), split(), zlib (+9 more)

### Community 14 - "Cortex: uploads and their tests"
Cohesion: 0.11
Nodes (17): stage(), UploadRejected, call_asgi(), count(), Recording, stored_files(), test_audio_job_without_speech_packages_fails_readably(), test_body_without_length_is_cut_off() (+9 more)

### Community 15 - "Cortex: database and records"
Cohesion: 0.17
Nodes (23): audit(), candidates(), correct(), coverage(), db(), disposition(), dump(), effective() (+15 more)

### Community 16 - "Cortex compose file"
Cohesion: 0.07
Nodes (28): build, env_file, environment, ports, restart, volumes, context, dockerfile (+20 more)

### Community 18 - "Compose: Vexa service"
Cohesion: 0.07
Nodes (28): context, dockerfile, postgres, ADMIN_API_TOKEN, ADMIN_TOKEN, BOT_SPEAKER_SUBMIT_INTERVAL_SEC, DB_HOST, DB_NAME (+20 more)

### Community 20 - "Notetaker: page and relay servers"
Cohesion: 0.15
Nodes (8): add_to_meeting(), Base, delete_transcript(), Panel, Relay, running_bots(), try_arming(), vexa()

### Community 21 - "Cortex: backup and restore"
Cohesion: 0.12
Nodes (6): add(), backup(), ids(), write(), check(), restore()

### Community 22 - "Cortex: web page script"
Cohesion: 0.36
Nodes (24): add(), api(), ask(), audit(), btn(), candidates(), card(), comm() (+16 more)

### Community 23 - "Compose: notetaker settings"
Cohesion: 0.09
Nodes (24): environment, CORTEX_NOTICE, CORTEX_TOKEN, CORTEX_URL, DATA_DIR, ENABLE_UI, HF_HUB_OFFLINE, MAX_MEETINGS (+16 more)

### Community 24 - "Calendar: approving meetings one by one"
Cohesion: 0.20
Nodes (5): arm_calendar(), patch(), follow(), connect_and_sync(), join()

### Community 25 - "Bangla rewrite: transcribing"
Cohesion: 0.13
Nodes (10): detector(), detect(), load(), rewrite(), sound(), speaker_at(), transcriber(), say() (+2 more)

### Community 26 - "Docs: operations"
Cohesion: 0.12
Nodes (16): Back up Cortex, Bangla rewrite, Delete something, First deploy of Cortex's code (Cortex off), Notetaker data has no backup, Operations, Protect the Microsoft access, Recover from failures (+8 more)

### Community 27 - "Relay: silencing paused speech"
Cohesion: 0.13
Nodes (6): empty_result(), pcm_of(), silence_pauses(), strip_paused(), with_hints(), without_noise()

### Community 28 - "Tests: pause and relay audio"
Cohesion: 0.21
Nodes (4): cut(), noise(), send(), wav_upload()

### Community 29 - "Compose: Graph settings"
Cohesion: 0.13
Nodes (15): environment, GRAPH_ADHOC, GRAPH_APPROVED_MAILBOX_IDS, GRAPH_APPROVED_USER_IDS, GRAPH_AUTHORIZED_POLICY, GRAPH_CALL_RECORDS, GRAPH_CLIENT_ID, GRAPH_CLIENT_SECRET (+7 more)

### Community 30 - "Compose: Postgres service"
Cohesion: 0.13
Nodes (15): POSTGRES_DB, POSTGRES_PASSWORD, POSTGRES_USER, interval, retries, test, environment, healthcheck (+7 more)

### Community 31 - "Docs: developer guide"
Cohesion: 0.13
Nodes (15): 10. The notetaker into Cortex, in a real meeting, 11. Run it on the server, 12. Known open points, 13. Send changes, 1. What this is, 2. Set up your computer and run all tests, 3. Run Cortex locally with the demo record, 4. Test tenant and safety rules (+7 more)

### Community 33 - "Compose: logging"
Cohesion: 0.21
Nodes (14): logging, logging, logging, logging, driver, options, max-file, max-size (+6 more)

### Community 34 - "Tests: relay uploads"
Cohesion: 0.18
Nodes (4): call(), flac_upload(), listed(), heard()

### Community 35 - "Docs: README"
Cohesion: 0.14
Nodes (14): Deploy from GitHub, If something goes wrong, If Teams changes and the bot is dropped again, Limits, Manage it (on the server, in `~/teams-notetaker/deploy`), Meetings it never joins by itself, Repository layout, Status (+6 more)

### Community 36 - "Notetaker: calendar connection"
Cohesion: 0.24
Nodes (7): calendar_off(), calendar_on(), calendar_status(), calendars(), planned_meetings(), private_meeting(), vexa_or_raise()

### Community 37 - "Notetaker: joining and matching links"
Cohesion: 0.18
Nodes (6): calendar_twin(), join_started(), short_link(), teams_link(), why_not(), PanelAndJoining

### Community 38 - "Cortex worker: job leases"
Cohesion: 0.24
Nodes (7): claim(), heartbeat(), beat(), owned(), recover(), renew(), slow()

### Community 40 - "Docs: Cortex README"
Cohesion: 0.18
Nodes (11): API, Behaviour to know, Cortex, Desktop dictation, Docker, Limits, More, Run it locally (+3 more)

### Community 41 - "Compose: Cortex API service"
Cohesion: 0.18
Nodes (11): build, cpus, image, init, mem_limit, oom_score_adj, ports, profiles (+3 more)

### Community 42 - "Compose: Cortex Graph service"
Cohesion: 0.18
Nodes (11): command, cpus, image, init, mem_limit, oom_score_adj, profiles, pull_policy (+3 more)

### Community 43 - "Compose: Cortex worker service"
Cohesion: 0.18
Nodes (11): command, cpus, image, init, mem_limit, oom_score_adj, profiles, pull_policy (+3 more)

### Community 44 - "Compose: Bangla rewrite service"
Cohesion: 0.20
Nodes (10): command, cpu_shares, cpus, entrypoint, image, mem_limit, oom_score_adj, restart (+2 more)

### Community 45 - "Docs: plan"
Cohesion: 0.20
Nodes (10): Capabilities, Design notes for later phases, Notetaker: joining and privacy (built), Phase 1: one working system (built; Cortex not yet switched on), Phase 2: prove it on real calls (needs people), Phase 3: more than one user, Phase 4: wider coverage, Plan (+2 more)

### Community 46 - "Server setup and deploy scripts"
Cohesion: 0.31
Nodes (7): main(), ci-deploy.sh script, MAX_MEETINGS, on(), setting(), setup.sh script, VEXA_MEMORY

### Community 47 - "Compose: volumes and top level"
Cohesion: 0.22
Nodes (8): name, services, volumes, cortex-data, models, panel, pgdata, state

### Community 48 - "Compose: notetaker service"
Cohesion: 0.22
Nodes (9): command, image, logging, mem_limit, oom_score_adj, ports, restart, volumes (+1 more)

### Community 49 - "Compose: shared Cortex settings"
Cohesion: 0.22
Nodes (9): x-cortex, cpus, image, init, mem_limit, oom_score_adj, profiles, restart (+1 more)

### Community 51 - "Compose: Cortex tokens and model"
Cohesion: 0.54
Nodes (8): environment, environment, CORTEX_ADMIN_TOKEN, CORTEX_DATA, CORTEX_INGEST_TOKEN, CORTEX_LLM_MODEL, CORTEX_LLM_URL, environment

### Community 52 - "Compose: Whisper service"
Cohesion: 0.25
Nodes (8): whisper, cpus, image, logging, mem_limit, oom_score_adj, restart, volumes

### Community 55 - "Cortex: security headers and size limits"
Cohesion: 0.33
Nodes (4): upload_limit(), Guard, refuse(), secure_send()

### Community 56 - "Docs: architecture"
Cohesion: 0.29
Nodes (7): Architecture, Components, Data flow, Failure behaviour, The notetaker to Cortex contract, Trust boundaries, What is stored where

### Community 59 - "Docs: Teams and Graph"
Cohesion: 0.40
Nodes (5): Microsoft Teams: integration and recording feasibility, References (official), Stage A: existing artifact ingestion (implemented, tested only with a stand-in), Stage B: automatic recording for supported scheduled meetings (not implemented), Stage C: company-owned visible Teams bot with Microsoft's media APIs (blocking investigation; not built)

### Community 63 - "Docs: security"
Cohesion: 0.67
Nodes (3): In place, Security and rollout gates, Still required

## Knowledge Gaps
- **2 isolated node(s):** `MAX_MEETINGS`, `VEXA_MEMORY`
  These have ≤1 connection - possible missing edges or undocumented components. (Counts symbols only; 520 node(s) total have ≤1 connection when file, concept and rationale nodes are included.)
- **19 thin communities (<3 nodes) omitted from report** — run `graphify query` to explore isolated nodes.

## Suggested Questions
_Questions this graph is uniquely positioned to answer:_

- **Why does `db()` connect `Cortex: database and records` to `Cortex: Microsoft Graph polling and its tests`, `Cortex: API routes`, `Cortex tests: processing and recovery`, `Cortex: delete, clean-up and their tests`, `Cortex: uploads and their tests`, `Cortex: backup and restore`, `Cortex worker: job leases`, `Docs: architecture`?**
  _High betweenness centrality (0.110) - this node is a cross-community bridge._
- **What connects `MAX_MEETINGS`, `VEXA_MEMORY` to the rest of the system?**
  _2 weakly-connected nodes found - possible documentation gaps or missing edges._
- **Should `Cortex: Microsoft Graph polling and its tests` be split into smaller, more focused modules?**
  _Cohesion score 0.05393000573723465 - nodes in this community are weakly interconnected._
- **Why does `Architecture` connect `Docs: architecture` to `Docs: links between documents`?**
  _High betweenness centrality (0.102) - this node is a cross-community bridge._
- **Should `Cortex: speech, language model and desktop dictation` be split into smaller, more focused modules?**
  _Cohesion score 0.05389610389610389 - nodes in this community are weakly interconnected._
- **Why does `What is stored where` connect `Docs: architecture` to `Cortex: database and records`?**
  _High betweenness centrality (0.102) - this node is a cross-community bridge._
- **Should `Cortex: API routes` be split into smaller, more focused modules?**
  _Cohesion score 0.08734693877551021 - nodes in this community are weakly interconnected._