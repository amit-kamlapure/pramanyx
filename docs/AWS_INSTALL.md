# Install one private Pramanyx stack

Use this workflow for one new organization in a commercial AWS region. Follow the isolation, recovery and acceptance criteria in [AWS hosting](AWS_HOSTING.md). The internal ALB serves **https://your-host/coworker**. The main Pramanyx workspace remains available at the same origin. One EC2 host runs the TLS-terminated gateway target, Next and exactly one API with its scheduler. Host replacement interrupts service.

## Prepare the boundary

- Reserve one AWS account or isolated workload boundary, stack name, private Route 53 zone, ACM certificate, remote Terraform state key, ECR repository and OIDC client. Use a new state key and stack for every organization. Keep the issuer, audience, claim and organization immutable. Restrict issuer enrollment to the intended first owner until that account has signed in.
- Supply two existing private subnets in different AZs in the same VPC, with DNS enabled, no direct internet route and no public IP assignment. The first subnet hosts EC2 and the persistent volume. Allow client HTTPS only from the corporate network. Use private endpoints for ECR API and Docker, SSM, ssmmessages, STS and Secrets Manager, plus the regional S3 gateway endpoint. Allow inbound HTTPS to those endpoints from the app subnet. Include their addresses and approved private or firewall-routed issuer, inference and warehouse destinations in `https_egress_cidrs`. Only TCP 443 and the dedicated RDS path are enabled. Add narrowly scoped rules before using non-HTTPS warehouses.
- Use a patched x86-64 Nitro-compatible Amazon Linux 2023 AMI with cloud-init, Docker Engine, AWS CLI v2, current SSM agent, jq, util-linux, e2fsprogs and NVMe by-id udev links. The private host needs no package downloads, SSH key or public IP. Budget for private endpoints, a 4-vCPU host, encrypted storage, snapshots, Multi-AZ PostgreSQL and ALB. Set a pilot end date.
- Follow [hosted authentication](CLOUD_AUTH.md). Register authorization code with S256 PKCE, verified email, the exact HTTPS issuer and a signed, administrator-controlled string claim matching `deployment_org`. Register GET callback `https://your-host/backend/auth/oidc/callback` and post-logout URL `https://your-host/`. Public clients use method `none`. For a confidential client supply a protected file containing only its secret.
- The example requires SCIM. Give the provisioning connector private HTTPS access through `client_cidrs`. Configure its base URL as `https://your-host/backend/scim/v2` and a dedicated random bearer of at least 32 printable ASCII characters without spaces. Store just that token in a protected file outside the checkout. For OIDC alone set `scim_required` to false and omit the token file.
- Choose a verified email for the initial owner. The API binds the org, volume and database, reads the production policy and preassigns this owner only on an empty installation. It records the grant and a persistent initialization marker. Later restarts preserve revocations. Automatic first-login elevation is disabled. Other users start as viewers.

The HTTPS gateway sends `/coworker`, `/cloud` and streaming `/api/chat` requests to Next. It strips `/backend` for FastAPI. Sign-in uses GET `/backend/auth/config`, GET `/backend/auth/oidc/login`, the callback above and same-origin POST `/backend/auth/oidc/logout`. The only writes allowed without a browser Origin are SCIM POST to `Users` and PUT, PATCH or DELETE to `Users/{id}`. The connector can also read those resources and `ServiceProviderConfig`. SCIM receives the bearer without cookies and rejects browser-originated requests. Local Coworker, delegation, external hooks and runtime controls remain closed.

## Prepare a release

Use an approved clean checkout with the hosted auth, cloud boundary and Coworker UI changes included. Review the allowlisted Docker context. Build on a trusted release runner with Buildx and a current, independently verified AWS RDS CA bundle. Next fetches fonts at build time. The UI and gateway are specific to the DNS name.

```sh
PUBLIC_HOST=analytics.example.org RELEASE=release-001 RDS_CA=/secure/global-bundle.pem ./deploy/build.sh
```

This builds local linux/amd64 images only. The API includes Git, Chromium and the locked cloud (boto3), shared-state, warehouse, semantic, CRM, document and export dependencies. Use the approved release pipeline to scan, sign and publish the three images to one private ECR repository under distinct immutable tags. Record the per-image SHA-256 digests. The installation workflow only pulls by digest. Use digest-pinned base image overrides in release CI and retain the matching RDS bundle. The example input deliberately contains invalid placeholders.

## Install

On a secure POSIX operator workstation install Python 3.11+, Terraform 1.10+ with AWS provider 6.x, AWS CLI v2, Session Manager plugin and PostgreSQL 16 client. Use a short-lived operator role for Terraform provisioning, passing the stack roles, state access, SSM remote-host forwarding, reading the RDS-managed admin secret, setting the new installation secret and checking target health. Disable shell tracing and AWS CLI history. Never put credentials in Terraform input, build arguments or source control.

Copy [example.tfvars.json](../deploy/aws/example.tfvars.json) outside the checkout. Replace all inputs. Create a backend file in the same protected directory for a pre-existing encrypted, versioned state bucket, for example

```hcl
bucket       = "company-private-terraform-state"
key          = "pramanyx/retail-pilot.tfstate"
region       = "us-east-1"
encrypt      = true
use_lockfile = true
```

Run from the source root, once per installation. Review the Terraform plan at the confirmation prompt.

```sh
python3 deploy/aws/install.py /secure/retail.tfvars.json \
  --backend /secure/retail.hcl --ca /secure/global-bundle.pem \
  --initial-owner-email owner@example.org --scim-token-file /secure/scim-token
```

For a confidential client add `--client-secret-file /secure/oidc-secret --token-method client_secret_basic` or choose `client_secret_post` on first install. The installer checks inputs before apply, forwards PostgreSQL over SSM with hostname-verified TLS, creates the application role and initializes the encrypted installation secret through standard input. It waits for both web and API health checks through the ALB target. The EC2 role cannot read the RDS master secret. New hosts retry until the installation secret exists.

Only the API mounts the installation secret. Its entrypoint loads `scim_token` into `PRAMANYX_SCIM_TOKEN`, the confidential client settings, Fernet key and database URL before validating the deployment. Terraform sets the nonsecret `PRAMANYX_SCIM_REQUIRED` flag. When enabled, a missing token prevents startup. Provision the owner through the connector before signing in. Match SCIM userName to the verified email.

Never run two installers at once. On interruption reuse the same backend and settings. After the first secret version exists omit the owner, token and client-secret flags. To rotate, update just the relevant fields in Secrets Manager, preserve the database password and Fernet key, coordinate with the provider and restart `pramanyx.service`. To add SCIM to an existing installation add `scim_token` to that secret and set `scim_required` to true before reapplying. Back up first. Changes to the host configuration or image digests replace the host and interrupt service.

## Verify and operate

1. Open the printed private URL, sign in as the intended owner, select a connection and ask a question. Reopen the thread, then sign out. Confirm rejection for another organization and test reader permissions. Check the full acceptance list in [AWS hosting](AWS_HOSTING.md).
   With SCIM enabled, suspend a second user in the provider and verify their existing session loses access. In a pilot workspace open `/cloud` as owner. Preview a harmless column restriction, commit and stage it, and confirm live queries still follow production. Publish and repeat the query, then roll back and confirm access returns. Git history lives on the encrypted data volume and the published policy lives in PostgreSQL.
2. In Backup and recovery, take and verify a backup, rehearse it and inspect its audit entry. Exercise the cloud archive export and isolated recovery separately. The versioned, private S3 bucket uses the installation KMS key. Only the API receives rotating archive credentials. The archive role can list the bucket and read or write recovery objects, with no delete permission. Bucket versioning does not automatically export local backups. Set an approved archive retention policy before long-term use.
3. Retain the vault key independently. RDS keeps 14 days of automated backups. DLM retains 14 daily encrypted EBS snapshots. These points are independent. Fence writes and record a coordinated database point, EBS snapshot, secret version and image digests for recovery. Rehearse on isolated copies with outbound actions and scheduling disabled. Never transfer a used stack to a different organization.
4. For failed startup use Session Manager to inspect `systemctl status pramanyx`, the mount and Docker health. The supervisor retries failed services. Container output and gateway access logging are disabled to protect payloads. Check endpoint routing and private DNS, AMI tools, OIDC configuration, image digests and the installed RDS CA. Restart the service after rotating secrets. Never regenerate the Fernet key as a troubleshooting step. Terraform protects stateful resources and ALB and RDS deletion protection is on. Decommission only through a reviewed retention and teardown plan.

## Reopening after a hosted restore

Keep ingress, the API, schedulers, outbound delivery and other writers stopped. Use a trusted maintenance shell with the installation's normal mounted state, database, verified issuer and secret settings. Never log a token or pass it on the command line. A local file restore does not restore RDS. Verify both stores belong to this installation and use coordinated points.

The AWS launcher passes the independently verified mounted EBS ID as `PRAMANYX_STATE_VOLUME_ID`. Use the same checked ID in the offline maintenance environment. The API image requires the updated launcher. A new installation binds its first volume to its ledger. A changed ID or an existing installation without an ID binding blocks startup. **Plan a one-time offline review before upgrading an existing stack.** Follow the external restore procedure below for these stacks. If a pending review moves to another disk, quarantine it again and use the new generation.

1. A confirmed Pramanyx restore writes a new local recovery generation before swapping files. A failed or interrupted swap leaves startup blocked. Complete a fresh verified restore to recover from that state. Never delete the marker. For an external volume and database restore, **before starting any service**, run `python -m pramanyx.cloud.recovery_gate --quarantine-snapshot` on the isolated restored copy. This remains essential for in-place rollbacks that preserve the volume ID, database-only rollbacks and hosts without an independent volume ID. Restored files alone cannot prove freshness.
2. Run `python -m pramanyx.cloud.recovery_gate` for the pending generation. A current administrator must reconcile the restored directory and grants against an independent record from the identity provider and authorization owners. Apply required removals and regrants offline using the provisioning and grant stores. Disabling a person alone can leave grants behind. Check service credential rotation with the issuer, external source access, pending work and queued deliveries separately.
3. Prepare a private JSON file outside the recovery volume with fields `generation`, `reviewer` (administrator email) and `current_access`. Use the independent current record, never an export of the restored state. The schema is defined by [inventory](../pramanyx/cloud/recovery_gate.py). It contains the organization ID, directory rows ordered by email (email, active flag, issuer joined with subject by a newline or null for an unbound account), sorted active People rows (email, team, manager), sorted departures (person, successor), sorted roles (user, role), group IDs with sorted member IDs, services keyed by name with their access scopes, active flag and creation and rotation times, sorted grants (principal, securable, privilege, source) and workspace IDs with sorted catalog connections. Include empty lists and dictionaries. No service keys belong in this file.
4. Run `python -m pramanyx.cloud.recovery_gate --approve /path/to/private-review.json`. The named administrator enters a fresh ID token from the pinned issuer at the hidden prompt. The token must be issued after staging and within five minutes. Only a previously bound active identity with an explicit organization management role qualifies. If no such reviewer remains, keep the installation fenced and recover a verified identity and role through the authorized identity administrator. Never bootstrap an owner to bypass this step.
5. Keep traffic and outgoing actions disabled. Restart the API. Confirm the matching approval receipt, refusal of all old sessions and delegations, current role-specific reads, fresh sign-in and known source totals. Check external credentials, work queues and delivery destinations before resuming them. Repeat reconciliation after each subsequent restore.

The approval records the reviewer, organization, time, generation, mounted volume ID when supplied and inventory digest. The administrator is responsible for the independence and freshness of the reference. The digest detects differences from the supplied record. It cannot certify that an operator obtained it from an independent source.
