# Hosting Pramanyx on AWS

Start with a private pilot for one organization. One application host is a single point of failure. The browser checks used local services, a disposable OIDC issuer and retail fixtures. No AWS infrastructure has been provisioned or verified.

## Choose the boundary first

Use a separate installation for each customer. A second organization in a local unpinned installation could see a fixture metric and its approver even though the first owner's conversation was private. Set `PRAMANYX_DEPLOYMENT_ORG` to the customer's exact, administrator-controlled string claim. It checks signed claims before session issuance and scopes subsequent principal resolution, including delegated identities. This is an admission rule. It does not partition old data or clean up an installation previously shared by multiple organizations.

Start with fresh state, a dedicated database, secrets, DNS name and access policy for each organization. Never repoint an installation containing one organization's data to another. Restrict issuer enrollment and bootstrap the intended owner before admitting other users. Disable unneeded integrations and public callbacks.

## Private pilot

1. Use a private VPC and an internal HTTPS [Application Load Balancer](https://docs.aws.amazon.com/elasticloadbalancing/latest/application/application-load-balancers.html) with a certificate for one DNS name. Restrict client reachability to the organization's network. Allow the target port only from the load balancer security group. Use [Session Manager](https://docs.aws.amazon.com/systems-manager/latest/userguide/session-manager.html) for operator access. No public IP or inbound SSH is needed on the application host.
2. Run a reverse proxy, Next.js and one API process on a private EC2 host. Start with a single scheduler in that process. Bind Next and Uvicorn to loopback. Mount a dedicated encrypted [EBS volume](https://docs.aws.amazon.com/ebs/latest/userguide/ebs-volumes.html) for the state directory. Fail startup if the volume is missing. Keep the install, local files, embedded indexes and backup staging on persistent storage. Use a clean build artifact without development data or credentials.
3. Use private RDS PostgreSQL for supported shared stores with the Python `shared-state` extra. Restrict database traffic to the application security group. Use a dedicated database role that can create its store schemas. Verify TLS using the RDS hostname and a current CA bundle. Warehouse credentials should be separate and read-only. The existing Compose file starts optional development services only.
4. Give the instance role access to only this installation's [Secrets Manager](https://docs.aws.amazon.com/secretsmanager/latest/userguide/best-practices.html) secrets and required encryption keys. Restrict outbound destinations to selected warehouses, identity and inference endpoints and the AWS services actually needed. Do not log cookies, tokens, SQL, prompts or connection strings.

## Configure one browser origin

Example values below assume a TLS gateway at `https://analytics.example.org`. Replace the example hosts and claim with real values before deployment.

| Process | Variable | Example |
| --- | --- | --- |
| Next build and runtime | `NEXT_PUBLIC_API_URL` | `https://analytics.example.org/backend` |
| Next server only | `PRAMANYX_API_BASE` | `http://127.0.0.1:8000` |
| Next server only | `PRAMANYX_CHAT_ORIGIN` | `https://analytics.example.org` |
| API | `PRAMANYX_WEB_URL`, `PRAMANYX_CORS_ORIGINS` | `https://analytics.example.org` |
| API | `PRAMANYX_REQUIRE_IDENTITY` | `1` |
| API | `PRAMANYX_OIDC_ISSUER`, `PRAMANYX_OIDC_AUDIENCE` | Trusted HTTPS issuer and the registered client ID |
| API | `PRAMANYX_OIDC_ORG_CLAIM`, `PRAMANYX_DEPLOYMENT_ORG` | `tenant` and `retail-example` |
| API | `PRAMANYX_STATE_DIR` | `/srv/pramanyx/state` |
| API secret | `PRAMANYX_DB_URL` | PostgreSQL DSN with `sslmode=verify-full` and `sslrootcert` |
| API secret | `PRAMANYX_SECRET_KEY` | Stable installation-specific Fernet key with an independently recoverable copy |

Leave proxy identity disabled. Keep the encryption key out of Next. Changing it without re-encrypting stored secrets breaks decryption. This profile uses verified identity on a private network. If adding the optional shared API key, implement trusted server-side injection on **both** paths before enabling it. Never ship it to the browser.

- Send `/backend/` to the API, stripping only that prefix. Route `/api/chat`, its resume path and other app paths to Next. Keep redirects on the public origin. Preserve the session cookie and set the trusted forwarded protocol to HTTPS. Strip spoofable identity, key and forwarding headers at ingress. Preserve the active workspace and clock headers.
- Block direct access to internal model, runtime, scheduler, local Coworker registration and administrative bootstrap endpoints. Explicitly review the API's exempt routes before allowing any webhooks or third-party callbacks. Audit same-origin requests and restrict both host and origin. Disable shared caching and buffering on authenticated responses and event streams. Set idle timeouts above the longest permitted silent interval and test reconnects.
- Leave the browser backend override unset. The hosted chat relay accepts the configured origin and forwards only the Pramanyx session cookie and allowed context to its configured backend. Ask and Data Canvas can use this path. Generic OIDC currently uses an ID-token form. Provide a reviewed interactive login flow with the chosen identity provider before wider access.
- Keep the standalone Coworker shell off the load balancer. Its address registration expects loopback, and its local plugin routes need per-person authorization before network exposure. A shared public shell would also share files and delegation state. A hosted version needs authenticated routing to isolated per-user runtimes, short-lived delegations, expiry and teardown.

Build the web application with `npm ci` and `npm run build` from the web directory, then supervise `npm run start -- --hostname 127.0.0.1 --port 3000`. Install the API from the same revision with its required extras and supervise `python -m uvicorn pramanyx.api:app --host 127.0.0.1 --port 8000`. Run upgrades with a single process after backing up. Check both the UI and API. A passing health probe alone cannot establish sign-in or data access.

## Recovery and scaling

Enable automated backups and consider [RDS Multi-AZ](https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/Concepts.MultiAZSingleStandby.html) for database failover. Application backup rehearsal checks local files. PostgreSQL requires a separate [point-in-time restore](https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/USER_PIT.html). At a quiet write boundary record the database recovery point, encrypted volume snapshot, release digest and vault key version. Rehearse restoring all four into an isolated VPC with schedules and delivery disabled. Check access, audit history, published definitions, decryptability, stream offsets and protected answers before switching traffic. Keep the previous installation fenced from writes during rollback. Record actual time to recover and data lost.

Start with [single-host worker controls](INTERACTIVE_WORKERS.md). Budget retained and active PostgreSQL connections across all processes and deploy overlap. Monitor queue wait, timeouts, memory, disk, RDS connections, token spend, oldest checkpoint and scheduler heartbeat. Add [ECS Service Auto Scaling](https://docs.aws.amazon.com/AmazonECS/latest/developerguide/service-auto-scaling.html) only after packaging the application, moving host-local dependencies to durable services, separating the scheduler, and exercising cold replacement, session continuity and lease recovery. Multiple API workers do not distribute a single SQL statement.

## Pilot acceptance through the interface

- Confirm a signed-in owner can read an approved value in Ask and Data Canvas. Reopen the thread, sign out and check that a different organization cannot sign in. Repeat with a reader and after a membership revocation. Confirm the configured tenant claim comes from the issuer and users cannot edit it.
- In an isolated retail fixture, verify 60 returned items, inspect citations and run 24 concurrent reads. Compare the result and plan identity, watch for pool exhaustion, and check an intentional non-overlap across calendar years.
- Pause and resume a team, restart the host mid-run, validate retry budgets, and verify a stream resumes without duplicating events. Test the release gate with an intentionally unsafe fixture change. Rehearse rollback and confirm there is only one scheduler before enabling deliveries.
- Estimate costs in the selected region before provisioning. Include EC2, EBS and snapshots, RDS and backup retention, load balancing, network egress and endpoints, logs, inference and warehouse usage. Set a budget alert and destruction date for the pilot.
