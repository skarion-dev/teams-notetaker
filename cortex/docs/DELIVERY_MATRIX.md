# Delivered vs outstanding

| Capability | Status in ZIP | Required before production |
|---|---|---|
| Base repository | Extended original 4 Python modules; no private records | Review schema migrations/backups |
| Local API/UI | Implemented and API-tested | Entra SSO, granular RBAC, TLS, browser UAT |
| Audio transcription | faster-whisper code path | Real audio/model/GPU evaluation |
| Banglish meaning | Local LLM prompts, translations, evidence validation | Real bilingual holdout evaluation, romanization and retry improvements |
| Speaker labels | Native VTT + optional diarization | Real model tests; no biometric identities |
| Candidate context | Suggested links, review, multi-candidate references, approved historical context | CRM sync, calibrated match thresholds |
| Corrections | Append-only raw/edited separation, rerun analysis | Versioned decision and commitment evidence snapshots |
| Local folder archive | Canonical records and verified candidate pointers | SharePoint ACL-aware sync, retention, immutable storage |
| Teams transcripts | Graph polling code + mocked import test | Live tenant test, permissions, channel/external limitations |
| Teams recordings | Optional existing recording download code | Real download test, large streaming and artifact reconciliation |
| Teams automatic join / every call recording | NOT implemented | Supported native policy / Microsoft eligibility, visible custom media bot milestone |
| Call coverage | Metadata polling code, manual dispositions, sync health | Live validation, reliable occurrence matching, report delivery, coverage denominators |
| Outlook business mail | Optional Graph polling code | Mailbox scope and live test; mail source attribution improvements |
| Gmail, Teams chat, calendar | NOT live-integrated | Scoped adapters, incremental sync and explicit approval |
| AI intelligence | Local extraction, context, classification, source-grounded Q&A | Dedicated SOP, contradiction and follow-up scoring workflows; persistent embeddings and evaluation |
| Commitment tracking | Review and state updates | Date resolution, task integrations and reminders |
| Desktop | Explicit local mic GUI, clipboard and formatting code | Windows UAT, signed installer, global hotkey (explicit user trigger), accessibility |
| Security | Strong token gates, approved scope, audit, no external model requirement | SSO, per-user ACLs, retention/deletion, encryption and production threat model |
| Deploy | Docker definitions, local setup | Container builds/GPU and operational tests |

Test run included 11 passing automated tests using synthetic data and mocked Graph/LLM outputs. No claims of live capture, real model accuracy or production deployment. The original developer submission did not include API, UI, desktop, tests, Graph integration or documentation files beyond empty folders. This delivery adds functional pilot modules rather than pretending unimplemented functionality is complete.
