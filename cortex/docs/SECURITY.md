# Security and rollout gates

Cortex is a **single-administrator pilot**, not an employee-monitoring product ready for deployment. The administrator
token can read and delete every record. Do not use it for real candidate or employee data on a shared address until the
gates below are implemented and approved.

## In place

- Bearer tokens of 24 characters or more, compared in constant time. A separate ingest token that can only add records.
- A strict content security policy and related headers; the pages insert content as text only.
- Body size limits; audio uploads streamed to disk, and refused before reading without a token.
- Manual deletion of a record with its derived data, and a backup and restore script.
- An audit log of ingest, record and media reads, reviews, corrections and deletions. Listing, searching and Ask are not
  logged, although Ask returns transcript text.
- Imported records and model output treated as untrusted; proposed commitments, decisions and concerns must quote their
  source segment. Summaries, translations and classification are not checked against it.
- Meetings leave the notetaker only when the operator sets `CORTEX_NOTICE=confirmed`.

## Still required

- **Scope and consent.** Only authorised business meetings and dedicated mailboxes. Give recording notice and obtain
  permission as the relevant laws and contracts require; a written policy alone does not cover every case. Declined
  consent, external restrictions and legitimate exclusions are not failures. Avoid personal, privileged HR or legal,
  medical and unrelated content. No hidden recording and no bypassing of recording indicators. Provide a clear way to
  correct and delete.
- **Identity.** Replace shared tokens with per-person sign-in (Microsoft Entra OIDC with MFA), roles, access lists per
  department and candidate, checks on every query and per-person audit entries. Apply permissions before search, model
  context, exports, playback and downloads. Keep restricted material separate, and do not expose candidate folders to
  broad audiences.
- **Credentials and supply chain.** Separate least-privilege service identities, rotation, a key vault or certificates,
  TLS, limits on outgoing network access. A local or organisation-controlled model server. Pinned models and
  dependencies, scanned images, sandboxed media parsing. Model output may propose tasks only; never message candidates
  or discipline staff automatically.
- **Storage.** Encrypted database, files and backups with key rotation, strict permissions, retention periods and legal
  hold. SQLite and a local folder are a development choice. Deletion must also follow through to other records'
  summaries, the notetaker's own transcripts and backups, which it does not today (see [limits](../README.md#limits)).
- **Operations.** Request limits at a proxy, rate limiting, CSRF protection if sign-in moves to cookies, monitoring, and
  a tamper-evident audit log (the present one is an ordinary table).
- **Use of results.** No judgement of employee performance from missing recordings, uncertain sentiment or incomplete
  call data. Escalation is for human review only. Access reviews, incident response and named report recipients.
