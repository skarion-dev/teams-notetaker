# Rian: execution plan and acceptance gates

Work in parallel streams, merge only tested code. Estimates and technology choices are proposals, not commitments. Maintain original data and source provenance. Do not spend the first sprint styling a dashboard; validate capture and Banglish quality first.

| Chunk | Owner role | Work | Demo gate |
|---|---|---|---|
| 0 / P0 | Rian + admin | Review repo, sandbox tenant, governance approval; establish permissions and recording eligibility | Signed scope + coverage matrix, test IDs, no private data |
| 1 / P0 | Backend | Configure existing Graph adapters; validate transcripts, recordings, ad hoc and calls; add reliable artifact correlation | 10 authorized test calls imported or explicitly categorized, repeat sync no duplicate artifacts |
| 2 / P0 | ML | Run local ASR, diarization and LLM; compare Bangla/Banglish models, build corpus and glossary | Bilingual evaluation report with raw evidence; no claims without measured results |
| 3 / P0 | Backend | Postgres migration, durable queue, streaming object storage, retry and outbox | Crash/retry and backup restore demo; no lost source |
| 4 / P0 | Security/FE | Entra SSO, per-candidate/department ACLs, access audit and retention | Negative-access tests across two AMs, management and restricted case |
| 5 / P0 | Teams specialist | Native automatic recording pilot; investigate Microsoft supported visible media bot and policy recording | Show supported auto-capture in sandbox; stop on no consent; document unsupported calls |
| 6 / P1 | Backend + Ops | Candidate CRM import/sync, multi-candidate resolution, verified folder structure, SharePoint projection | Two candidates discussed in one meeting, no duplicate source, no wrong folder |
| 7 / P1 | ML + Ops | Evidence-backed commitments, SOP comparison, contradiction flags, candidate follow-up and review | Bilingual reviewed examples; no fabricated quotes or auto-escalation |
| 8 / P1 | Backend | Approved Outlook/Gmail/Teams chat/calendar connectors, incremental sync, source links | Scoped data, dedup, no unauthorized content |
| 9 / P1 | FE + ML | Search, persistent multilingual vectors, timelines, coverage exceptions and digest | English/Bangla/Romanized retrieval; every answer cites segment; accurate denominators |
| 10 / P2 | Desktop dev | Explicit Windows hotkey, signed installer, device tests, local dictation | Natural mixed-language dictation to clipboard with no always-on recording |
| 11 / P0 release | Rian + QA | Load, security, recoverability, audit, retention and consent rollout | Production approval after all P0 gates; phased users, rollback documented |

## Suggested implementation order
First demonstrate the existing pilot with the synthetic fixture. Next run an authorized real Banglish meeting with native Teams recording/transcription, ingest both artifacts, benchmark the local ASR against Teams VTT, correct errors, confirm candidate identities, and review extracted commitments. Reconcile against detected call metadata. This vertical slice proves the value chain before expanding coverage.

## Production data model
Keep provider event, call occurrence, recording artifact, transcript artifact, transcript segment, human correction, entity link, evidence, task and audit event as separate entities. One meeting can have multiple artifacts, multiple candidates, multiple speakers, and different access rules. Assign immutable internal IDs, track tenant/organizer/provider source and versions. Use DB relationships for permissions; folder projections are convenience links, never the authorization boundary.

## Agent contracts
Identity agent: return candidate IDs, reasons, confidence and ambiguous alternatives, never create verified identity without review. Context agent: retrieve only authorized previous records. Transcript QA: flag uncertain segments and suggest correction; preserve raw. Classification agent: label type/topic with evidence. Commitment agent: literal due phrase, owner only if stated, segment ID and exact quote. SOP agent: compare to versioned SOP, cite rule and evidence, mark as proposed exception. Contradiction agent: cite both sources and distinguish changing decisions from contradictions. Follow-up agent: detect unresolved explicit commitments and propose tasks. Coverage agent: reconcile detected calls and classify supported exclusions. Executive agent: aggregate verified cases and coverage limitations, do not infer blame. All agent writes must be structured, validated and reviewable.

## Release checklist
- [ ] Microsoft platform capability / licensing tested and approved
- [ ] Recording notice and consent workflow approved
- [ ] Real Banglish QA report and local model capacity benchmark
- [ ] Entra SSO, least privilege, restricted areas, retention/deletion, audit
- [ ] Source preservation, recovery, retries and monitoring
- [ ] Coverage matrix, manual review queue, false association checks
- [ ] Documented deployment, secret rotation, backup and rollback
