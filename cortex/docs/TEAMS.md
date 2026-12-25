# Microsoft Teams: integration and recording feasibility

Two things are separate here. The notetaker in this repository joins meetings as a guest: from a pasted link and, when
set up, by itself from a calendar or when people in the organisation start one. Its transcript can be sent to Cortex.
This page is about the other route: Cortex reading what Microsoft 365 already holds, and automatic recording. None of it
has been run against a live tenant. On the server it is off unless switched on.

## Stage A: existing artifact ingestion (implemented, tested only with a stand-in)

`cortex/graph.py` polls for, per approved user: transcripts of scheduled meetings that user organised; and, each only
when switched on, meeting titles and invitees, recordings, call records, transcripts of ad hoc calls in which the user
started the transcription, and mail of approved mailboxes. Setting it up, checking access and testing it are in the
[developer guide](../../docs/DEVELOPER_GUIDE.md); running it on the server is in
[operations](../../docs/OPERATIONS.md#turn-on-graph).

- **Access.** Application permissions with admin consent. The meeting APIs also need a Teams application access policy
  per user. The ad hoc transcript and call record permissions reach the whole tenant; only the code limits them to
  approved users. Mail is granted to dedicated mailboxes in Exchange.
- **Tenant settings.** Graph access to transcripts and speaker attribution are off by default. With attribution off the
  text is imported without names.
- **Not covered.** Channel meetings (the v1.0 list does not serve them), meetings organised by others, ad hoc
  recordings, and anything never transcribed or recorded. No bypass when Graph refuses.
- **Duplicates.** Overlapping lookback periods are deduplicated by meeting or call ID and artifact ID. A transcript and a
  recording are separate records, as are recurring occurrences. An item deleted in Cortex is not imported again. Do not
  merge on meeting ID or join link alone. The notetaker's transcript of the same meeting is a separate record.
- **Gaps.** Microsoft keeps call records for 30 days; the lookback is at most 29. Call records and transcripts are
  matched by hand until a reliable mapping is shown.
- **Recordings.** Streamed to disk, capped by `CORTEX_MAX_UPLOAD_MB`. A redirect or an oversized file is rejected and
  logged. They need a worker with speech recognition, which the server does not have. Before production use encrypted
  storage.

Before production prefer a certificate or managed identity to a client secret, and a separate app for mail. Never use
personal, privileged legal or HR channels as test data.

## Stage B: automatic recording for supported scheduled meetings (not implemented)

Validate native Teams recording settings and meeting templates/policies with Teams administrator. Test internal and external organizers, recurring occurrences, channel meetings, lobby and consent settings, recording off, recording restricted, transcription language. Use Microsoft-supported tenant controls where available; no impersonation, hidden recorder or simulated UI clicks. Admin-approved changes must be tested on a sandbox first. Native transcription may not recognize code-switching; use authorized audio recordings with local ASR when appropriate.

## Stage C: company-owned visible Teams bot with Microsoft's media APIs (blocking investigation; not built)

The notetaker is a browser-based guest bot. Even when set up to join by itself it is not a policy-recording application,
so it does not give the coverage this stage is about.

Build a separate C#/.NET Windows-hosted service only after Microsoft platform eligibility is confirmed. Study the official Graph communications SDK and policy recording sample; samples do not establish production certification or permission to record. Ask Microsoft whether an internal custom policy-recording application is eligible for certification/support in your tenant. Ordinary online-meeting bots cannot guarantee coverage of unscheduled peer-to-peer calls. Do not implement silent endpoint audio capture to fill gaps.

Developer tickets:
- T1: record Microsoft support/eligibility response, licensing, media SDK deployment and required permissions. Document explicit recording status and participant notices.
- T2: build approved scheduling/calendar adapter, deduplicate occurrence IDs, visible bot identity, policy and consent checks, bot join lifecycle (lobby, denied, leave, failures), and correlation metadata.
- T3: media callback prototype in sandbox; send supported recording-status updates before capture as required by Microsoft. Store only after authorized recording state. On refusal or external restriction, stop and log reason.
- T4: write encrypted audio segments, finalize after call, pass media to Cortex via trusted service credential; map occurrence and artifacts using reliable provider identifiers. Implement idempotency, backpressure, health metrics and retention.
- T5: test scheduled, recurring, channel, internal 1:1, group ad hoc, external organizer, denial, recording opt-out, simultaneous calls and network interruption. No launch until administrator approves supported coverage matrix. For unsupported scenarios, mark explicitly and preserve non-recording workflow.

## References (official)

Stage A was compared with these pages in December 2026.

- https://learn.microsoft.com/en-us/microsoftteams/platform/graph-api/meeting-transcripts/overview-transcripts
- https://learn.microsoft.com/en-us/graph/api/onlinemeeting-getalltranscripts?view=graph-rest-1.0
- https://learn.microsoft.com/en-us/graph/api/onlinemeeting-getallrecordings?view=graph-rest-1.0
- https://learn.microsoft.com/en-us/graph/api/adhoccall-getalltranscripts?view=graph-rest-1.0
- https://learn.microsoft.com/en-us/graph/api/calltranscript-get?view=graph-rest-1.0
- https://learn.microsoft.com/en-us/graph/api/callrecording-get?view=graph-rest-1.0
- https://learn.microsoft.com/en-us/graph/api/onlinemeeting-get?view=graph-rest-1.0
- https://learn.microsoft.com/en-us/graph/api/callrecords-cloudcommunications-list-callrecords?view=graph-rest-1.0
- https://learn.microsoft.com/en-us/graph/api/user-list-messages?view=graph-rest-1.0
- https://learn.microsoft.com/en-us/graph/cloud-communication-online-meeting-application-access-policy
- https://learn.microsoft.com/en-us/microsoftteams/meeting-transcript-api-access
- https://learn.microsoft.com/Exchange/permissions-exo/application-rbac
- https://learn.microsoft.com/en-us/graph/teams-changenotifications-callrecording-and-calltranscript
- https://learn.microsoft.com/en-us/microsoftteams/teams-recording-compliance
- https://learn.microsoft.com/en-us/microsoftteams/platform/bots/calls-and-meetings/requirements-considerations-application-hosted-media-bots
- https://github.com/microsoftgraph/microsoft-graph-comms-samples

Check documentation and current tenant licensing again at implementation. No live tenant credentials have been used.
