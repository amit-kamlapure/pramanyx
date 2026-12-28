# Production evaluations

Open **Evals → Suites → Production evaluations → Review chat workload**. Pick a connection and an agent in the active workspace. Select up to five eligible questions from your own chat history, review them for sensitive content and replay them. These checks use real questions, live read-only queries and billable inference. The [simulation watch](ENTERPRISE_SIMULATION.md) uses synthetic records and has separate controls.

## Personal plan trials

The local operator can compare a candidate on an already configured personal ChatGPT route. Use the local browser and API on loopback with application identity enforcement off and plan usage authorized. Hosted installations, delegated requests and service principals cannot start personal trials.

1. Start with a verified replay on the live version. Use **Select model-assisted question** when available. A governed answer can match without providing version evidence.
2. Open **Administrator version details**. Match a published option to its provider and model. This separate administrator view also identifies the requested versions in recent visible reports. Check the verification status for evidence that the intended version generated the query.
3. Open **Regression controls · Manual trials only**. Select the verified baseline and a published alternative. Review the questions after selecting the version, approve plan usage and possible paid fallback calls, then choose **Run manual trial**.
4. Compare the **Manual trial** report against its baseline. Each trial requires a fresh selection and approval. It cannot be promoted, scheduled or used as a live baseline. The configured model stays unchanged.

Evals reads only the current API process's five-minute cache of published options. It never contacts the provider to discover models. A cold or expired cache, disabled catalogue access, missing plan permission or no eligible alternative leaves the selector empty. The Inference settings picker populates the cache independently. After switching accounts, refresh the catalogue there before reviewing options in Evals. No model setting needs to be saved. The normal inference router may attempt a fallback and incur charges. Evals rejects detected fallback results and stops the remaining questions.

## Start and stop a schedule

1. Open **Regression controls and schedule**. Choose a saved live baseline with complete references. Each check replays the same questions against the current data.
2. Choose the minimum consistency, allowed regressions and hourly, daily or weekly interval. Leave **Pause on failure** checked to pause on any gate that does not pass. **First check on next tick** makes the schedule due immediately.
3. Review the questions and approve recurring work. Choose **Start schedule**. Sign-out ends the browser session. The schedule continues under the original person's current permissions.
4. Use **Refresh history** to see the outcome and next due time. **Stop schedule** revokes future work. An in-flight call may finish. A stopped or unauthorized claim cannot continue past its next access check.

An unchanged governed answer may match without verifying a version. Promotion requires query-generation evidence for every question in both runs. A schedule never promotes or rolls back a version.

## Availability

* Run a long-lived API process with the dedicated production evaluation job on the automation heartbeat. It checks for due work every minute. Disabled or paused schedulers, external cron alone and standalone metric workers cannot run this job.
* Enable scheduled model work under **Settings → Organization**. Configure a shared inference route. Personal sign-in on the primary or enabled fallback chain blocks scheduling. A detected fallback invalidates the result and pauses the schedule.
* With identity off, only the local operator on the same machine can submit. Hosted installations require enforced identity. For signed-in schedules use a direct [OIDC sign-in](CLOUD_AUTH.md) and explicit organization roles granting resource read, analysis run and resource write. A default role, proxy-only identity, agent, service principal or delegated session cannot authorize a schedule.
* All API replicas need the same persistent evaluation, identity, policy and workspace stores and the same vault key. Each due check has one database lease. An abandoned lease pauses after one hour to avoid repeating uncertain spend.

## Authorization and revocation

The server takes the actor, organization, workspace and row-policy scope from the authenticated request. It seals a digest of that authority, the approved settings and routing in the schedule record. It stores no session, bearer, personal inference token or delegated credential. Existing schedules without this proof require fresh authorization. Stop and recreate them from a reviewed baseline.

The scheduler starts each claim in an isolated context. It restores the actor and row-policy user, then checks current organization roles, directory status, workspace membership or explicit catalog access, connection ownership, evaluation entitlement, data policy, organization consent and routing. It repeats checks before model work, before executing generated SQL and before saving results. Missing records, unreadable authorization stores, changed authority and lost leases fail closed regardless of **Pause on failure**.

On managed installations SCIM must show an active, subject-bound account. Suspension, deletion or reactivation invalidates the old authorization. A pinned installation also checks retained SCIM records after provisioning is switched off. Without SCIM, account changes at the identity provider alone are invisible to an unattended job. Revoke the person's Pramanyx role or disable their directory entry when offboarding.

## Trained Responder releases in a private workspace

This pilot applies to a dedicated workspace with an existing trained Responder and an alternative trained build. It uses a private local MLflow registry and the native Ollama runtime. Leave existing installations unchanged until a separately authorized pilot has a reviewer and a recovery plan.

1. Use an absolute, service-only directory for `PRAMANYX_ML_REGISTRY_DIR` on one host. The offline test uses MLflow's local file store with `MLFLOW_ALLOW_FILE_STORE=true`, `MLFLOW_DISABLE_TELEMETRY=true` and `DO_NOT_TRACK=1`. Keep both the registry and the application ledger in the recovery plan. Give only the service write access.
2. Set `PRAMANYX_ML_REVIEWERS` to the reviewer IDs by organization and workspace. A synthetic example is `{"default":{"study39":["reviewer39"]}}`. The reviewer needs an existing explicit organization administrator assignment and a personal sign-in. Designation alone grants no permissions. Neither the requester nor the trainers or publishers of either build can approve.
3. Run the live baseline and the candidate on the same reviewed workload. After a passing comparison, choose **Promote version** and **Request ML review**. The live alias stays in place.
4. The designated reviewer opens the same workspace and connection, refreshes history, checks the versions and fingerprints and approves or declines. Private replay answers stay with the requester.
5. The requester refreshes history and confirms the reviewed change before the one-hour expiry. The switch affects new Responder jobs across the workspace. Use **Cancel release request** for an obsolete proposal. A different build or changed scope needs a new review.
6. To restore a prior release, choose **Roll back** and request a separate review. Verify the destination and check a fresh answer receipt. A missing active runtime tag can still be rolled back when the previous registered build is healthy.

Approvals depend on the original role grants and directory membership. Suspending and reinstating the reviewer invalidates the earlier approval. Refresh history and ask the designated reviewer to sign in and review again. If requester authority changed, cancel and submit a new request.

If a change is interrupted, the next locked verification checks the recorded move against MLflow and deployment history. An unexplained alias mismatch blocks use. Preserve both records for reconciliation. Avoid manual alias edits. See [the private verification record](../../Roadmap-evidence/phase-4/39.md) for what still needs live testing.

## UI checks for administrators

Use a test workspace and a provisioned account with the required roles. Schedule a reviewed replay for the next tick, sign out and confirm the result after signing back in. Repeat with a future check and revoke access before it is due. Verify that no new result appears. Restore access and review the paused schedule in its original scope. Repeat with SCIM suspension and reactivation before the next tick. The old schedule must require a fresh review. Check that a different user or workspace cannot see or stop it.
