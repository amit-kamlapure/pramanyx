# Run the same-host retail pilot

This profile supports an isolated macOS test installation. Run as a private unprivileged account. Keep backups and operator scripts outside the checkout. Use only invented data. Do not connect a customer, configure outbound transports, put secrets into a build or rely on this as hosted recovery.

## Prepare

Use Python 3.11 with the reviewed checkout's locked environment, Node matching web/package.json, and an existing compatible web/node_modules. Build Next once in a clean checkout with telemetry disabled, no dotenv, and the loopback API base. Keep the native table libraries in a separate environment as described in OWNED_TABLES.md. Missing build or runtime inputs require operator action. Nothing in the release commands downloads them.

Use the trusted tools outside the target. Set PY to the absolute API interpreter path. Set MODULES to the canonical preinstalled web/node_modules directory, and SRC to the clean source. Choose new archive and release names under a private directory. Restrict the network using the included macOS profile, including on child processes. Run CLI steps in a clean environment with a private HOME, TMPDIR and umask 077.

```sh
"$PY" -IB scripts/local_release.py build --source "$SRC" --output "$ARCHIVE"
# Retain and authenticate the reported SHA-256 separately as PIN.
"$PY" -IB scripts/local_release.py preflight "$ARCHIVE" --sha256 "$PIN" --node-modules "$MODULES"
"$PY" -IB scripts/local_release.py install "$ARCHIVE" --sha256 "$PIN" --node-modules "$MODULES" --dest "$NEW"
shasum -a 256 "$NEW/release-manifest.json"
```

Retain the installed manifest checksum as MANIFEST_PIN. Protect it separately. Pin each release separately by hash even if both share a project version. The manifest inventories Python versions, web packages, migrations and payload checksums. The web and Python runtimes are trusted local prerequisites. Only use reviewed builds. Version matching cannot attest the binaries.

## Operate and upgrade

Set ROOT to a private absolute directory outside the release containing a mode 0700 data directory and issuer.pem for the local TLS issuer. Supply a verified local OIDC issuer with tenant claim default and audience pipeline-ui. Use a private operator-managed SCIM token for provisioning, never a command-line argument. Keep the same encryption key available on every start. If omitted, protect the local key file. The private rehearsal supplies its own temporary issuer and role fixtures. These do not provision a real administrator.

```sh
"$PY" -IB scripts/local_upgrade.py prepare --root "$ROOT" --release "$NEW"
/usr/bin/sandbox-exec -f deploy/local-only.sb "$PY" -IB scripts/local_api.py --root "$ROOT" --issuer "$ISSUER" --manifest-sha256 "$MANIFEST_PIN"
# In another private shell
"$PY" -IB scripts/local_doctor.py
```

The API binds only 127.0.0.1 port 18381. The pilot uses a local HTTPS issuer, localhost port 3001 for the browser and local files. Run the verified web launcher in another terminal with the same private environment and an external temporary directory. Next.js writes route caches into a disposable copy. Starting Next directly in the installation would alter the pinned file list.

```sh
/usr/bin/sandbox-exec -f deploy/local-only.sb "$PY" -IB scripts/local_web.py --release "$NEW" --manifest-sha256 "$MANIFEST_PIN" --node-modules "$MODULES"
```

Keep operator and service directories private. Scheduled activity and dotenv are disabled. No external integrations are enabled by this launcher. Anonymous diagnostics expose only fixed checks. Inactive backup scheduling is reported separately.

Stop web, API and workers. Keep both releases. Install the candidate under a new name and verify its manifest. Export a quiesced copy first. Upgrade migrates a copied SQLite pipeline journal, creates the owned table journal if missing and adds an actor index. An interrupted migration rolls back to the original data and code. After activation, rollback restores the prior release and pipeline journal while preserving current access records and other live data. Reconcile journal changes from the displaced copy before resuming work. Avoid new writes until checks pass. A failed migration blocks startup until rollback. Keep the original absolute data path for Iceberg. Recheck health, permissions, report and decision history after starting.

```sh
"$PY" -IB scripts/local_upgrade.py upgrade --root "$ROOT" --release "$CANDIDATE"
# Only on a failed check or interrupted change
"$PY" -IB scripts/local_upgrade.py rollback --root "$ROOT"
```

## Reopen after rolling back an activated release

Use the current operator tools throughout recovery, including when running older code. With writers stopped and before rollback, use the active manifest pin and the same issuer and root settings as startup with an additional `--inventory-output` path in a separate private directory. Check that roster against current users and grants. Protect the inventory as private information.

A completed rollback returns a new `review_generation` and blocks startup. A bound administrator must sign in again and supply a mode 0600 JSON review file in a separate private directory with `reviewer` (administrator email), `generation` (the returned value) and `current_access` (the checked inventory object). Run the current local_api.py with the rolled-back manifest pin, issuer, root and `--review` file. Supply the fresh administrator identity token via standard input. Keep the managed directory configured. If the roster differs, keep the service closed for reconciliation. Approval invalidates sessions and delegations. Verify fresh sign-in, offboarding and report history before allowing writes.

## Export before removal

With everything stopped, choose a fresh private EXPORT away from the releases and data. Export includes local state, possibly sensitive key material and retained copies. Protect it as strictly as the live system. Preserve external databases, keys, issuer configuration, file-backed sources and release archives separately. A retirement plan compares this copy against current data. It deletes nothing. Require a separate administrator decision before removal. Never reopen a hosted backup using this local tool. A hosted restore requires fresh access reconciliation and session invalidation.

```sh
"$PY" -IB scripts/local_upgrade.py export --root "$ROOT" --export "$EXPORT"
"$PY" -IB scripts/local_upgrade.py retire-plan --root "$ROOT" --export "$EXPORT"
```
