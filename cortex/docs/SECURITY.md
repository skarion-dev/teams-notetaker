# Security and rollout gates

Cortex is a **pilot**, not an employee-monitoring product ready for deployment. It has per-person sign-in and access
rules, tested with a stand-in for Microsoft only, and it still has a shared administrator token that can read and delete
every record. Do not use it for real candidate or employee data on a shared address until the gates below are met and
approved.

## In place

- Sign-in with Microsoft Entra (OpenID Connect, authorization code with PKCE, one tenant). The person is identified by
  the `oid` in a token whose signature, audience, issuer, tenant, expiry and nonce are checked.
- Sessions of 8 hours in an HttpOnly, SameSite=Strict cookie, marked Secure on an HTTPS address; the database holds only
  a hash. Requests that change something need a header that another site cannot send.
- Roles none, member, manager and admin, with grants by candidate, department or single record, and restricted records.
  Checked on every request for lists, search, records, audio, commitments, candidates and Ask; what is hidden answers
  like what does not exist. Summaries drawn from a record the reader cannot open are withheld.
- Audit entries name the person, or the admin token, ingest token or worker.
- Bearer tokens of 24 characters or more, compared in constant time: one for administration, and an ingest token that
  can only add records.
- A strict content security policy and related headers; the pages insert content as text only.
- Body size limits; audio uploads streamed to disk, and refused before reading from a caller who may not import.
- Manual deletion of a record with its derived data, and a backup and restore script.
- An audit log of sign-ins, access changes, ingest, record and media reads, questions asked (not their text), reviews,
  corrections and deletions. Listing and searching are not logged.
- Imported records and model output treated as untrusted; proposed commitments, decisions and concerns must quote their
  source segment. Summaries, translations and classification are not checked against it.
- Meetings leave the notetaker only when the operator sets `CORTEX_NOTICE=confirmed`.

## Limits of the access rules

- A single-record grant shows that record's own text, even where it covers other candidates.
- A transcript can mention other candidates by name. Access follows confirmed links, not the words.
- A wrong or unconfirmed link decides who sees a record; confirming links is a manager's or administrator's job.
- Switching someone off in Entra does not end their running session. Set their role to none as well.
- Sign-in protects the page and API only. Backups and the data volume hold everything in readable form.

## Still required

- **Scope and consent.** Only authorised business meetings and dedicated mailboxes. Give recording notice and obtain
  permission as the relevant laws and contracts require; a written policy alone does not cover every case. Declined
  consent, external restrictions and legitimate exclusions are not failures. Avoid personal, privileged HR or legal,
  medical and unrelated content. No hidden recording and no bypassing of recording indicators. Provide a clear way to
  correct and delete.
- **Identity.** Try sign-in against the real tenant, with MFA required there, and negative-access tests with real
  accounts in a browser on the server. Replace the shared administrator token, or lock it away and rotate it. Put the
  server behind HTTPS (see below). Do not expose the candidate folders on disk, which no access rule covers.
- **Credentials and supply chain.** Separate least-privilege service identities, rotation, a key vault or certificates,
  TLS, limits on outgoing network access. The server has no HTTPS address for Cortex yet. A local or
  organisation-controlled model server. Pinned models and dependencies, scanned images, sandboxed media parsing. Model
  output may propose tasks only; never message candidates or discipline staff automatically.
- **Storage.** Encrypted database, files and backups with key rotation, strict permissions, retention periods and legal
  hold. SQLite and a local folder are a development choice. Deletion must also follow through to other records'
  summaries, the notetaker's own transcripts and backups, which it does not today (see [limits](../README.md#limits)).
- **Operations.** Request limits at a proxy, rate limiting (there is none, on sign-in or elsewhere), monitoring, and a
  tamper-evident audit log (the present one is an ordinary table).
- **Use of results.** No judgement of employee performance from missing recordings, uncertain sentiment or incomplete
  call data. Escalation is for human review only. Access reviews, incident response and named report recipients.
