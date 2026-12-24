# Microsoft Teams: integration and recording feasibility

Two things are separate here. The notetaker in this repository joins a meeting as a guest when someone asks it to, and
its transcript can be sent to Cortex. This page is about the other route: Cortex reading what Microsoft 365 already
holds, and automatic recording. None of it has been run against a live tenant, and the server does not run it.

## Stage A: existing artifact ingestion (implemented, tested only with a stand-in)

1. Create a dedicated Entra app registration for the pilot in Skarion's tenant. Prefer certificate/managed identity in production; client secret is supported in this pilot. Assign only required application permissions, with admin consent. Test approved organizer users in a sandbox or separate business cohort; never use personal, privileged legal or HR channels as test data.
2. Meeting transcript polling: `OnlineMeetingTranscript.Read.All`; configure applicable Teams application access policy and tenant transcript Graph-access settings. Optional meeting metadata: `OnlineMeetings.Read.All` plus application access policy. Optional recordings: `OnlineMeetingRecording.Read.All`. Optional ad hoc: `CallTranscripts.Read.All` (broader tenant scope, separately authorize). Optional call records: `CallRecords.Read.All` (tenant-wide grant, app applies server-side approved-participant filter). Optional mail: `Mail.Read` with Exchange Application RBAC scoping to dedicated business mailboxes; separate service principal recommended. Do not grant broad app mail access when narrower access can be configured.
3. Add approved Entra user object GUIDs (not emails) to `GRAPH_APPROVED_USER_IDS`. `GRAPH_APPROVED_MAILBOX_IDS` must be a separately approved subset for mail. Set tenant/client/secret. Turn `GRAPH_ENABLED=true`, `GRAPH_AUTHORIZED_POLICY=true` only after administrator validates notices, recording authorization, access controls and cohort. Enable optional flags separately.
4. From `cortex/`, run `python -m cortex.graph --once` and inspect **Coverage**, Sync health. Then `python -m cortex.graph`
   for periodic sync, or `docker compose --profile graph up --build` in `cortex/`. Graph access may be blocked by admin settings or restricted by meeting type/licensing. No bypass on 403. Repeated overlapping lookback windows deduplicate by provider artifact ID; monitor missed periods longer than lookback. Call records expire after 30 days; investigate gaps promptly. A provider artifact and call record have different IDs; manual reconciliation is deliberately used until mapping is validated. An item deleted in Cortex is not imported again. Recording and transcript are separate artifacts (multiple recording segments or recurring meetings can share an onlineMeeting ID). Do not merge solely on meeting ID/join URL.
5. Native recording download is optional, streamed to disk and capped by `CORTEX_MAX_UPLOAD_MB`. A download that needs a
   redirect or is too large is rejected and logged, not fetched from an unchecked address. Before production, use encrypted
   storage and follow approved Microsoft redirect targets. Recordings also need a worker with speech recognition.

## Stage B: automatic recording for supported scheduled meetings (not implemented)

Validate native Teams recording settings and meeting templates/policies with Teams administrator. Test internal and external organizers, recurring occurrences, channel meetings, lobby and consent settings, recording off, recording restricted, transcription language. Use Microsoft-supported tenant controls where available; no impersonation, hidden recorder or simulated UI clicks. Admin-approved changes must be tested on a sandbox first. Native transcription may not recognize code-switching; use authorized audio recordings with local ASR when appropriate.

## Stage C: company-owned visible Teams bot with Microsoft's media APIs (blocking investigation; not built)

The notetaker is a browser-based guest bot. It joins only on request and is not a policy-recording application, so it
does not give the coverage this stage is about.

Build a separate C#/.NET Windows-hosted service only after Microsoft platform eligibility is confirmed. Study the official Graph communications SDK and policy recording sample; samples do not establish production certification or permission to record. Ask Microsoft whether an internal custom policy-recording application is eligible for certification/support in your tenant. Ordinary online-meeting bots cannot guarantee coverage of unscheduled peer-to-peer calls. Do not implement silent endpoint audio capture to fill gaps.

Developer tickets:
- T1: record Microsoft support/eligibility response, licensing, media SDK deployment and required permissions. Document explicit recording status and participant notices.
- T2: build approved scheduling/calendar adapter, deduplicate occurrence IDs, visible bot identity, policy and consent checks, bot join lifecycle (lobby, denied, leave, failures), and correlation metadata.
- T3: media callback prototype in sandbox; send supported recording-status updates before capture as required by Microsoft. Store only after authorized recording state. On refusal or external restriction, stop and log reason.
- T4: write encrypted audio segments, finalize after call, pass media to Cortex via trusted service credential; map occurrence and artifacts using reliable provider identifiers. Implement idempotency, backpressure, health metrics and retention.
- T5: test scheduled, recurring, channel, internal 1:1, group ad hoc, external organizer, denial, recording opt-out, simultaneous calls and network interruption. No launch until administrator approves supported coverage matrix. For unsupported scenarios, mark explicitly and preserve non-recording workflow.

## References (official)
- https://learn.microsoft.com/en-us/microsoftteams/platform/graph-api/meeting-transcripts/overview-transcripts
- https://learn.microsoft.com/en-us/graph/api/onlinemeeting-getalltranscripts?view=graph-rest-1.0
- https://learn.microsoft.com/en-us/graph/api/onlinemeeting-getallrecordings?view=graph-rest-1.0
- https://learn.microsoft.com/en-us/graph/api/adhoccall-getalltranscripts?view=graph-rest-1.0
- https://learn.microsoft.com/en-us/graph/api/callrecords-cloudcommunications-list-callrecords?view=graph-rest-1.0
- https://learn.microsoft.com/en-us/graph/teams-changenotifications-callrecording-and-calltranscript
- https://learn.microsoft.com/en-us/microsoftteams/teams-recording-compliance
- https://learn.microsoft.com/en-us/microsoftteams/platform/bots/calls-and-meetings/requirements-considerations-application-hosted-media-bots
- https://github.com/microsoftgraph/microsoft-graph-comms-samples

Check documentation and current tenant licensing again at implementation. No live tenant credentials have been used.
