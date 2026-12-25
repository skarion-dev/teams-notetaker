# Graph Report - teams-notetaker  (2026-12-25)

## Corpus Check
- 62 files · ~71,014 words
- Verdict: corpus is large enough that graph structure adds value.
- Unclassified: 11 file(s) not represented in the graph (top: (none) 5, .example 1, .worker 1)

## Summary
- 1705 nodes · 3847 edges · 83 communities (61 shown, 22 thin omitted)
- Extraction: 98% EXTRACTED · 2% INFERRED · 0% AMBIGUOUS · INFERRED: 93 edges (avg confidence: 0.86)
- Token cost: 0 input · 0 output

## Graph Freshness
- Built from commit: `f655bff9`
- Run `git rev-parse HEAD` and compare to check if the graph is stale.
- Run `graphify update .` after code changes (no API cost).

## Community Hubs (Navigation)
- Cortex: Microsoft Graph polling and its tests
- Cortex: sign-in, language model and desktop dictation
- Cortex API: importing and reviewing
- Notetaker: sending finished meetings to Cortex
- Joining meetings people start, and private lists
- Bangla rewrite and recording
- Tests: joining meetings people start
- Notetaker: talking to Vexa
- CI/CD workflow
- Tests: deploy scripts
- Cortex worker: jobs and recovery, with tests
- Joining: requests to Microsoft, and helper scripts
- Cortex: delete, clean-up and their tests
- Teams bot patches and their tests
- Cortex: uploads and their tests
- Cortex: database, records and people
- Cortex compose file
- Tests: notetaker page and calendar
- Compose: Vexa service
- Notetaker: pause state of each meeting
- Notetaker: page and relay servers
- Cortex: backup and restore
- Cortex: web page script
- Compose: notetaker settings
- Calendar: approving meetings one by one
- Saving calls to SharePoint
- Docs: operations
- Relay: silencing paused speech
- Tests: pause and relay audio
- Compose: Graph settings
- Compose: Postgres service
- Docs: developer guide
- Tests: private lists
- Compose: logging
- Relay: clip length and uploads
- Docs: README
- Notetaker: calendar connection
- Cortex: who may see what
- Tests: saving to SharePoint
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
- Cortex tests: setup and imports
- Teams page fixes in the bot's browser
- Docs: Teams and Graph
- Cortex tests: access rules
- Tests: stand-in for Vexa
- Docs: security
- Tests: stand-in for Microsoft
- Publish script
- Tests: page script
- Cortex tests: sign-in
- Cortex: speech recognition
- Cortex API: audit, coverage and delete
- Cortex tests: main flows
- Cortex API: lists, corrections and Ask
- Cortex API: roles, grants and restrictions
- Tests: recording
- Cortex: request guard
- Cortex API: who is asking
- Tests: stand-in for SharePoint
- Docs: Cortex sign-in and access

## God Nodes (most connected - your core abstractions)
1. `Tests` - 66 edges
2. `db()` - 61 edges
3. `Meetings` - 34 edges
4. `Deploy` - 32 edges
5. `get()` - 31 edges
6. `process_one()` - 31 edges
7. `Archive` - 30 edges
8. `el()` - 29 edges
9. `Sending` - 27 edges
10. `State` - 25 edges

## Surprising Connections (you probably didn't know these)
- `What is stored where` --references--> `db()`  [INFERRED]
  docs/ARCHITECTURE.md → cortex/cortex/store.py
- `test_graph_mock_import()` --calls--> `Fake`  [INFERRED]
  cortex/tests/test_core.py → test_archive.py
- `test_graph_sync_skips_deleted_items_without_downloading()` --calls--> `Fake`  [INFERRED]
  cortex/tests/test_delete_backup.py → test_archive.py
- `start_archive()` --uses--> `Archive`  [INFERRED]
  notetaker.py → deploy/archive.py
- `main()` --uses--> `OrgMeetings`  [INFERRED]
  notetaker.py → deploy/org_meetings.py

## Import Cycles
- None detected.

## Communities (83 total, 22 thin omitted)

### Community 0 - "Cortex: Microsoft Graph polling and its tests"
Cohesion: 0.05
Nodes (55): approved(), approved_mailboxes(), calls_filter(), check(), check_user(), calls(), mail(), recordings() (+47 more)

### Community 1 - "Cortex: sign-in, language model and desktop dictation"
Cohesion: 0.06
Nodes (27): analyze(), answer(), llm(), matches(), contains(), rerank(), callback(), claims() (+19 more)

### Community 2 - "Cortex API: importing and reviewing"
Cohesion: 0.15
Nodes (14): bad(), candidate(), Candidate, Disposition, disposition(), ingest_text(), ingested(), lifespan() (+6 more)

### Community 3 - "Notetaker: sending finished meetings to Cortex"
Cohesion: 0.05
Nodes (10): as_vtt(), cortex_on(), moment(), Outbox, start_sending(), ended(), said(), Sending (+2 more)

### Community 4 - "Joining meetings people start, and private lists"
Cohesion: 0.07
Nodes (8): NoSignIn, SiteGone, iso(), OrgMeetings, Refused, request(), _clean(), Privacy

### Community 5 - "Bangla rewrite and recording"
Cohesion: 0.07
Nodes (27): attempt(), busy(), detector(), detect(), epoch(), keep(), load(), look() (+19 more)

### Community 6 - "Tests: joining meetings people start"
Cohesion: 0.21
Nodes (6): chat(), event(), Meetings, said(), stamp(), thread()

### Community 7 - "Notetaker: talking to Vexa"
Cohesion: 0.07
Nodes (19): all_meetings(), as_text(), being_checked(), calendar_twin(), final_lines(), final_path(), finished_meetings(), keep_arming() (+11 more)

### Community 8 - "CI/CD workflow"
Cohesion: 0.06
Nodes (38): cancel-in-progress, group, defaults, runs-on, steps, timeout-minutes, run, concurrency (+30 more)

### Community 10 - "Cortex worker: jobs and recovery, with tests"
Cohesion: 0.18
Nodes (20): claim(), heartbeat(), beat(), owned(), process_one(), renew(), add(), die() (+12 more)

### Community 11 - "Joining: requests to Microsoft, and helper scripts"
Cohesion: 0.07
Nodes (15): distance(), main(), words(), match(), NoRedirect, read_json(), write_json(), press() (+7 more)

### Community 12 - "Cortex: delete, clean-up and their tests"
Cohesion: 0.11
Nodes (22): add_analysis_sources(), add_columns(), delete(), init(), remove_files(), root(), sweep(), main() (+14 more)

### Community 13 - "Teams bot patches and their tests"
Cohesion: 0.08
Nodes (17): fs, zlib, dataIndex(), descriptions(), isData(), keepDataAt(), split(), zlib (+9 more)

### Community 14 - "Cortex: uploads and their tests"
Cohesion: 0.11
Nodes (17): stage(), UploadRejected, call_asgi(), count(), Recording, stored_files(), test_audio_job_without_speech_packages_fails_readably(), test_body_without_length_is_cut_off() (+9 more)

### Community 15 - "Cortex: database, records and people"
Cohesion: 0.11
Nodes (31): hashed(), start_session(), add_grant(), audit(), Busy, correct(), coverage(), db() (+23 more)

### Community 16 - "Cortex compose file"
Cohesion: 0.07
Nodes (28): build, env_file, environment, ports, restart, volumes, context, dockerfile (+20 more)

### Community 18 - "Compose: Vexa service"
Cohesion: 0.07
Nodes (28): context, dockerfile, postgres, ADMIN_API_TOKEN, ADMIN_TOKEN, BOT_SPEAKER_SUBMIT_INTERVAL_SEC, DB_HOST, DB_NAME (+20 more)

### Community 20 - "Notetaker: page and relay servers"
Cohesion: 0.12
Nodes (10): add_to_meeting(), Base, join_started(), Panel, Relay, running_bots(), teams_link(), try_arming() (+2 more)

### Community 21 - "Cortex: backup and restore"
Cohesion: 0.16
Nodes (6): add(), backup(), ids(), write(), check(), restore()

### Community 22 - "Cortex: web page script"
Cohesion: 0.21
Nodes (42): add(), api(), ask(), associations(), audit(), btn(), can(), candidateForm() (+34 more)

### Community 23 - "Compose: notetaker settings"
Cohesion: 0.09
Nodes (24): environment, CORTEX_NOTICE, CORTEX_TOKEN, CORTEX_URL, DATA_DIR, ENABLE_UI, HF_HUB_OFFLINE, MAX_MEETINGS (+16 more)

### Community 24 - "Calendar: approving meetings one by one"
Cohesion: 0.26
Nodes (4): arm_calendar(), patch(), connect_and_sync(), join()

### Community 25 - "Saving calls to SharePoint"
Cohesion: 0.06
Nodes (8): Archive, card(), clean(), Dropped, Graph, http_json(), Stop, words()

### Community 26 - "Docs: operations"
Cohesion: 0.10
Nodes (20): Back up Cortex, Bangla rewrite, Check with a test call, Delete something, First deploy of Cortex's code (Cortex off), Notetaker data has no backup, Operations, Protect the Microsoft access (+12 more)

### Community 27 - "Relay: silencing paused speech"
Cohesion: 0.13
Nodes (6): empty_result(), pcm_of(), silence_pauses(), strip_paused(), with_hints(), without_noise()

### Community 28 - "Tests: pause and relay audio"
Cohesion: 0.18
Nodes (5): follow(), cut(), noise(), send(), wav_upload()

### Community 29 - "Compose: Graph settings"
Cohesion: 0.13
Nodes (15): environment, GRAPH_ADHOC, GRAPH_APPROVED_MAILBOX_IDS, GRAPH_APPROVED_USER_IDS, GRAPH_AUTHORIZED_POLICY, GRAPH_CALL_RECORDS, GRAPH_CLIENT_ID, GRAPH_CLIENT_SECRET (+7 more)

### Community 30 - "Compose: Postgres service"
Cohesion: 0.13
Nodes (15): POSTGRES_DB, POSTGRES_PASSWORD, POSTGRES_USER, interval, retries, test, environment, healthcheck (+7 more)

### Community 31 - "Docs: developer guide"
Cohesion: 0.12
Nodes (16): 10. The notetaker into Cortex, in a real meeting, 11. Run it on the server, 12. Known open points, 13. Send changes, 1. What this is, 2. Set up your computer and run all tests, 3. Run Cortex locally with the demo record, 4. Test tenant and safety rules (+8 more)

### Community 33 - "Compose: logging"
Cohesion: 0.21
Nodes (14): logging, logging, logging, logging, driver, options, logging, max-file (+6 more)

### Community 34 - "Relay: clip length and uploads"
Cohesion: 0.22
Nodes (5): audio_seconds(), call(), flac_upload(), listed(), heard()

### Community 35 - "Docs: README"
Cohesion: 0.13
Nodes (15): Deploy from GitHub, If something goes wrong, If Teams changes and the bot is dropped again, Limits, Manage it (on the server, in `~/teams-notetaker/deploy`), Meetings it never joins by itself, Repository layout, Save calls to SharePoint (+7 more)

### Community 36 - "Notetaker: calendar connection"
Cohesion: 0.24
Nodes (7): calendar_off(), calendar_on(), calendar_status(), calendars(), planned_meetings(), private_meeting(), vexa_or_raise()

### Community 37 - "Cortex: who may see what"
Cohesion: 0.09
Nodes (22): analysis_visible(), candidate_visible(), commitment_visible(), granted(), history_source(), Person, visible(), session_person() (+14 more)

### Community 38 - "Tests: saving to SharePoint"
Cohesion: 0.16
Nodes (5): Saving, of(), Server, path(), talk()

### Community 40 - "Docs: Cortex README"
Cohesion: 0.17
Nodes (12): API, Behaviour to know, Cortex, Desktop dictation, Docker, Limits, More, Run it locally (+4 more)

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
Cohesion: 0.18
Nodes (11): Capabilities, Design notes for later phases, Notetaker: joining and privacy (built), Phase 1: one working system (built; Cortex not yet switched on), Phase 2: prove it on real calls (needs people), Phase 3: more than one user, Phase 4: wider coverage, Plan (+3 more)

### Community 46 - "Server setup and deploy scripts"
Cohesion: 0.31
Nodes (7): main(), ci-deploy.sh script, MAX_MEETINGS, on(), setting(), setup.sh script, VEXA_MEMORY

### Community 47 - "Compose: volumes and top level"
Cohesion: 0.22
Nodes (8): name, services, volumes, cortex-data, models, panel, pgdata, state

### Community 48 - "Compose: notetaker service"
Cohesion: 0.25
Nodes (8): command, image, mem_limit, oom_score_adj, ports, restart, volumes, notetaker

### Community 49 - "Compose: shared Cortex settings"
Cohesion: 0.20
Nodes (10): x-cortex, cpus, image, init, logging, mem_limit, oom_score_adj, profiles (+2 more)

### Community 51 - "Compose: Cortex tokens and model"
Cohesion: 0.29
Nodes (12): environment, environment, CORTEX_ADMIN_TOKEN, CORTEX_DATA, CORTEX_INGEST_TOKEN, CORTEX_LLM_MODEL, CORTEX_LLM_URL, CORTEX_PUBLIC_URL (+4 more)

### Community 52 - "Compose: Whisper service"
Cohesion: 0.25
Nodes (8): whisper, cpus, image, logging, mem_limit, oom_score_adj, restart, volumes

### Community 55 - "Cortex: security headers and size limits"
Cohesion: 0.25
Nodes (4): ingest_audio(), upload_limit(), refuse(), secure_send()

### Community 56 - "Docs: architecture"
Cohesion: 0.22
Nodes (9): After the meeting, Architecture, Components, Data flow, Failure behaviour, Sign-in and access, The notetaker to Cortex contract, Trust boundaries (+1 more)

### Community 57 - "Cortex tests: setup and imports"
Cohesion: 0.16
Nodes (9): search(), client(), env(), send(), test_bad_timestamp_is_refused(), test_notetaker_intake(), test_order_follows_time_not_text(), test_search_finds_corrected_text() (+1 more)

### Community 59 - "Docs: Teams and Graph"
Cohesion: 0.40
Nodes (5): Microsoft Teams: integration and recording feasibility, References (official), Stage A: existing artifact ingestion (implemented, tested only with a stand-in), Stage B: automatic recording for supported scheduled meetings (not implemented), Stage C: company-owned visible Teams bot with Microsoft's media APIs (blocking investigation; not built)

### Community 60 - "Cortex tests: access rules"
Cohesion: 0.11
Nodes (26): assert_only(), assert_withheld(), call(), canary(), draws_on(), hidden_requests(), names(), record() (+18 more)

### Community 63 - "Docs: security"
Cohesion: 0.50
Nodes (4): In place, Limits of the access rules, Security and rollout gates, Still required

### Community 70 - "Cortex tests: sign-in"
Cohesion: 0.14
Nodes (24): begin(), configure(), cookies(), finish(), forged(), Microsoft, microsoft(), public_pem() (+16 more)

### Community 71 - "Cortex: speech recognition"
Cohesion: 0.12
Nodes (6): diarizer(), model(), transcribe(), Unavailable, voices(), delete_transcript()

### Community 72 - "Cortex API: audit, coverage and delete"
Cohesion: 0.16
Nodes (9): audit(), coverage(), delete(), favicon(), health(), home(), me(), remove_grant() (+1 more)

### Community 73 - "Cortex tests: main flows"
Cohesion: 0.20
Nodes (10): ingest(), put(), test_auth_and_consent(), test_correction_preserves_raw(), test_coverage(), test_graph_mock_import(), test_graph_scope(), test_ingest_process_review_search() (+2 more)

### Community 74 - "Cortex API: lists, corrections and Ask"
Cohesion: 0.23
Nodes (10): ask(), audio(), candidates(), commitments(), communications(), Correction, correction(), detail() (+2 more)

### Community 75 - "Cortex API: roles, grants and restrictions"
Cohesion: 0.24
Nodes (10): add_grant(), Ask, commitment(), Grant, restrict(), Restriction, Role, set_role() (+2 more)

### Community 78 - "Cortex API: who is asking"
Cohesion: 0.38
Nodes (4): from_session(), ingester(), matches_token(), person()

### Community 80 - "Docs: Cortex sign-in and access"
Cohesion: 0.40
Nodes (5): First administrator, Give access, Remove someone, The administrator token, Turn on sign-in

## Knowledge Gaps
- **2 isolated node(s):** `MAX_MEETINGS`, `VEXA_MEMORY`
  These have ≤1 connection - possible missing edges or undocumented components. (Counts symbols only; 643 node(s) total have ≤1 connection when file, concept and rationale nodes are included.)
- **22 thin communities (<3 nodes) omitted from report** — run `graphify query` to explore isolated nodes.

## Suggested Questions
_Questions this graph is uniquely positioned to answer:_

- **Why does `db()` connect `Cortex: database, records and people` to `Cortex: Microsoft Graph polling and its tests`, `Cortex: sign-in, language model and desktop dictation`, `Cortex worker: jobs and recovery, with tests`, `Cortex: delete, clean-up and their tests`, `Cortex: uploads and their tests`, `Cortex: backup and restore`, `Cortex: who may see what`, `Docs: architecture`, `Cortex tests: setup and imports`, `Cortex tests: access rules`, `Cortex tests: sign-in`, `Cortex API: audit, coverage and delete`, `Cortex tests: main flows`, `Cortex API: lists, corrections and Ask`?**
  _High betweenness centrality (0.081) - this node is a cross-community bridge._
- **What connects `MAX_MEETINGS`, `VEXA_MEMORY` to the rest of the system?**
  _2 weakly-connected nodes found - possible documentation gaps or missing edges._
- **Should `Cortex: Microsoft Graph polling and its tests` be split into smaller, more focused modules?**
  _Cohesion score 0.05364314400458979 - nodes in this community are weakly interconnected._
- **Why does `What is stored where` connect `Docs: architecture` to `Cortex: database, records and people`?**
  _High betweenness centrality (0.072) - this node is a cross-community bridge._
- **Should `Cortex: sign-in, language model and desktop dictation` be split into smaller, more focused modules?**
  _Cohesion score 0.06060606060606061 - nodes in this community are weakly interconnected._
- **Why does `Architecture` connect `Docs: architecture` to `Docs: links between documents`?**
  _High betweenness centrality (0.072) - this node is a cross-community bridge._
- **Should `Notetaker: sending finished meetings to Cortex` be split into smaller, more focused modules?**
  _Cohesion score 0.05341614906832298 - nodes in this community are weakly interconnected._