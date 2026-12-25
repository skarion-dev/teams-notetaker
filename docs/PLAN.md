# Plan

One repository, two parts:

- **Notetaker** (`notetaker.py`, `deploy/`): a bot that joins Teams meetings (a pasted link, a calendar, or meetings
  people start) and saves their transcripts. Live. It can also save calls to SharePoint (built, not proven live).
- **Cortex** (`cortex/`): stores communications, links them to candidates, and supports review, commitments and search.
  A pilot with per-person sign-in and access rules. Not live.

A finished notetaker meeting can become a Cortex communication. Everything else in Cortex works from there.

## Principles

1. The live notetaker keeps working. Cortex is off unless switched on in the server's `.env`, and a problem in Cortex
   on the server never stops a meeting from being transcribed or a deploy of the notetaker from finishing. A failing
   test in CI does hold back a deploy.
2. Raw transcripts are never altered. Corrections, translations and analysis are kept beside them.
3. AI output is a proposal. A person confirms candidate links and commitments.
4. This repository is public. No credentials or real people's data go in it, and no more server details than the deploy
   files already hold.

## Notetaker: joining and privacy (built)

Joining from a calendar and from meetings people start, the private meeting lists, several meetings at once (default 1),
the Bangla and English rewrite after a meeting, and Delete for transcripts.

Verified:

- The automated tests, with stand-ins.
- The real Vexa v012 image, set up by `setup.sh` with a stand-in speech model and calendar, ran two bots side by side, with separate audio addresses and
  separate pause, and refused a third. Coming meetings with a private word in the title stayed switched off.

It has been on the server since 2026-12-25 (UTC), at one meeting at a time.

Not verified:

- Two real Teams calls at once.
- A real tenant with the private lists.
- The memory two calls need.

Next: the upgrade checks and the measurements in [OPERATIONS.md](OPERATIONS.md#several-meetings-at-once).

## Phase 1: one working system (built; Cortex not yet switched on)

| Work | Done when |
|---|---|
| Cortex in this repository, tested by CI | Both test suites run on every pull request |
| Notetaker sends finished meetings to Cortex | Speakers and times survive; retries never duplicate; paused speech is never sent; off by default |
| Optional Cortex services in the deployment | Notetaker-only deploys are unchanged when it is off; memory-capped; bound to the server itself |
| Ready for a Graph trial | A preflight names what is missing; the poller can be switched on on the server, off by default; [developer guide](DEVELOPER_GUIDE.md) |
| Recovery | A job interrupted by a crash is retried by itself, with a limit |
| Large uploads | Streamed to disk, never held whole in memory |
| Deletion and backup | One action removes a communication and what was derived from it; a backup can be restored |
| Browser protection | Strict security headers; no way to run script from a transcript |

Verified, in CI or on a development machine only:

- The automated tests, which pass on GitHub for every pull request and before every deploy, on synthetic data, with
  stand-ins for Docker on the server, Vexa, Whisper, the language model and Microsoft Graph.
- The Cortex image was built (with a temporary change for that machine's network) and run with the deploy compose
  file: health check, adding a text record, processing, backup, restore and turn-off.

Not verified:

- Cortex has not been run together with the real bot, speech model and database.
- No check against a live Vexa that finished meetings are found and sent correctly.
- No real speech model or language model has been run in Cortex.
- The `cortex-graph` service has not been run in a container.
- No live Microsoft Graph tenant. The requests were compared with Microsoft's documentation only.
- Sign-in has not been run against a real Entra tenant, and no acceptance test in a browser has been done on the server.
- Cortex on the server. Its code is there and it has never been switched on.

The next steps are the checks after the deploy and switching Cortex on, in [OPERATIONS.md](OPERATIONS.md), and the Graph
trial with test users, in the [developer guide](DEVELOPER_GUIDE.md).

## Saving calls to SharePoint (built, not proven live)

Each call's audio and transcript are saved to one SharePoint site and linked from a folder for each candidate. Filing
by candidate uses a list kept on the notetaker page and works without Cortex.

- Tested with automated tests against a stand-in for Microsoft Graph only, never a real tenant.
- The audio library (`av`) in the bot server's image, used by `bangla`, is unverified there. A `.wav` is made if it
  fails.
- Not verified: a real call saved end to end, the site permission steps, the Teams alert link, and memory and time for
  long recordings on the server.

Next: turn it on and run the [test call](OPERATIONS.md#check-with-a-test-call).

## Capabilities

| Capability | Now | Needed before production |
|---|---|---|
| Joining Teams meetings | Notetaker bot joins as a guest: pasted link, calendar, or meetings people start | Recording and consent approval |
| Private meetings | Lists of title words, people and departments stop it joining by itself | A trial on a real tenant; per-person access to transcripts |
| Audio and transcript in SharePoint | Built, off by default; only calls the bot is in | Live test, retention policy |
| Recording calls the bot is not in | Not built. The notetaker joins only meetings it can see | See [TEAMS.md](../cortex/docs/TEAMS.md) |
| Cortex web page and API | Built, per-person sign-in and access rules; shared administrator token remains | Real tenant, HTTPS address, browser acceptance testing |
| Audio transcription in Cortex | faster-whisper code path, not on the server | Real audio, model and capacity evaluation |
| Bangla in notetaker transcripts | Rewritten after the meeting; live text is English only | Measured accuracy on real meetings |
| Bangla and Banglish meaning | Prompts and evidence checks for a local model | Bilingual evaluation on held-out recordings |
| Speaker labels | Kept from transcripts; optional diarization | Real tests; never biometric identities |
| Candidate links | Suggested, then confirmed or rejected by a person | CRM import, tuned match thresholds |
| Corrections | Kept beside the raw text | Versioned evidence for commitments and decisions |
| Commitments | Proposed; state can be changed | Date resolution, task integration, reminders |
| Search and Ask | Word matching; optional local reranking | Stored multilingual embeddings and evaluation |
| Teams transcripts and recordings by Graph | Polling code and preflight, tested with a stand-in | Tenant consent and live test |
| Call coverage | Call metadata and manual dispositions | Live validation, reliable matching of calls to records |
| Outlook business mail | Optional polling code | Mailbox scope and live test |
| Gmail, Teams chat, calendar in Cortex | Not built (the notetaker reads chats and calendar only to join) | Scoped connectors and explicit approval |
| Desktop dictation | Local microphone window | Windows testing, signed installer |
| Deletion and backup | Manual delete; manual backup and restore | Retention policy, scheduled and encrypted backups |

## Phase 2: prove it on real calls (needs people)

| Work | Needs | Gate |
|---|---|---|
| Multilingual model for the live text | A trial on the server; the live model understands English only | Acceptable accuracy and delay in test meetings |
| Bangla and Banglish quality report | Authorised recordings and a bilingual reviewer, see [BANGLISH_QA.md](../cortex/docs/BANGLISH_QA.md) | A report with measured results and raw evidence |
| Local language model for translation and commitments | A machine with the memory for it | Reviewed bilingual examples, no invented quotes |

## Phase 3: more than one user

| Work | Needs | Gate |
|---|---|---|
| Sign-in per person, and access per candidate or department (**built**, Microsoft Entra) | An Entra app, an HTTPS address, people to try it | Negative-access tests across two account managers, management and a restricted case: automated ones exist, **not yet done with real accounts** |
| Retention periods, access audit | A policy decision | Deletion covers originals, derived data and backups as the policy says |
| Postgres, a job queue and object storage | Only once one machine is not enough | A crash, retry and restore demonstration with no lost source |

## Phase 4: wider coverage

| Work | Needs | Gate |
|---|---|---|
| Microsoft Graph transcripts and call records | Tenant administrator consent, see [TEAMS.md](../cortex/docs/TEAMS.md) | Ten authorised test calls imported or explicitly categorised; repeated sync makes no duplicates |
| Automatic recording of supported meetings | Microsoft eligibility and a sandbox | Stops without consent; unsupported cases documented |
| CRM, verified candidate folders | Approved scope | A meeting about two candidates gives no duplicate source and no wrong folder |
| Mail, calendar, chat | Approved scope for each | Only approved content, without duplicates |
| Follow-ups, SOP comparison, contradiction flags | The phase 2 results | Every item cites its source and is reviewed; nothing escalates by itself |

Cortex must not hold real candidate data on a shared address until the phase 3 sign-in gate is passed by people, on an
HTTPS address.

## Release checklist for real data

- [ ] Recording notice and consent workflow approved
- [ ] Microsoft platform capability and licensing confirmed for anything beyond the guest bot
- [ ] Bangla and Banglish quality report, and a capacity test of the chosen models
- [ ] Per-person sign-in, least privilege, restricted areas, access audit (built; not yet tried with a real tenant)
- [ ] HTTPS address for Cortex
- [ ] Retention and deletion, encryption at rest, rate limiting
- [ ] Source preservation, recovery, retries and monitoring shown to work
- [ ] Coverage rules, manual review queue, checks for false candidate links
- [ ] Deployment, secret rotation, backup and rollback documented and tried

## Design notes for later phases

- Keep provider event, call occurrence, recording, transcript, segment, human correction, entity link, evidence, task and
  audit event as separate things. One meeting can have several recordings, candidates, speakers and access rules.
- Folder views of candidates are conveniences, never the permission boundary.
- Automated steps return structured, reviewable results with their evidence. Identity suggestions include reasons and
  alternatives and never verify themselves. Coverage reporting does not infer blame.
