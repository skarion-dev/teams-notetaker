# Plan

One repository, two parts:

- **Notetaker** (`notetaker.py`, `deploy/`): a bot that joins a Teams meeting on request and saves its transcript. Live.
- **Cortex** (`cortex/`): stores communications, links them to candidates, and supports review, commitments and search.
  A single-administrator pilot. Not live.

A finished notetaker meeting becomes a Cortex communication. Everything else in Cortex works from there.

## Principles

1. The live notetaker keeps working. Cortex is off unless switched on in the server's `.env`, and a problem in Cortex
   never stops a meeting from being transcribed or a deploy of the notetaker from finishing.
2. Raw transcripts are never altered. Corrections, translations and analysis are kept beside them.
3. AI output is a proposal. A person confirms candidate links and commitments.
4. This repository is public. No server details, credentials, or real people's data go in it.

## Phase 1: one working system (this change)

| Work | Done when |
|---|---|
| Cortex in this repository, tested by CI | Both test suites run on every pull request |
| Notetaker sends finished meetings to Cortex | Speakers and times survive; retries never duplicate; paused speech is never sent; off by default |
| Optional Cortex services in the deployment | Notetaker-only deploys are unchanged when it is off; memory-capped; bound to the server itself |
| Recovery | A job interrupted by a crash is retried by itself, with a limit |
| Large uploads | Streamed to disk, never held whole in memory |
| Deletion and backup | One action removes a communication and everything derived from it; a backup can be restored |
| Browser protection | Strict security headers; no way to run script from a transcript |

## Phase 2: prove it on real calls (needs people)

| Work | Needs |
|---|---|
| Multilingual speech model on the notetaker | A trial on the server; the present model understands English only |
| Bangla and Banglish quality report | Authorised recordings and a bilingual reviewer, see `cortex/docs/BANGLISH_QA.md` |
| Local language model for translation and commitments | A machine with the memory for it; the present server is not sized for one |

## Phase 3: more than one user

| Work | Needs |
|---|---|
| Sign-in per person, and access per candidate or department | A choice of identity provider |
| Retention periods | A policy decision |
| Postgres and a separate job queue | Only once one machine is not enough |

## Phase 4: wider coverage

| Work | Needs |
|---|---|
| Microsoft Graph transcripts and call records | Tenant administrator consent, see `cortex/docs/TEAMS.md` |
| Mail, calendar and CRM | Approved scope for each |

Cortex must not hold real candidate data on a shared address until phase 3 sign-in exists.
