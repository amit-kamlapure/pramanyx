# Running Pramanyx locally

Follow the [quick start](../README.md#quick-start) to install. The scripts use Git if available and otherwise download a snapshot. The checkout and generated state can live in different places. Run `pramanyx doctor` before moving or deleting anything.

## Network and installation

Allow about 2 GB for dependencies plus space for your checkout, build, data and backups. The installer downloads uv if needed. It verifies the private Node distribution against the published checksum. Find installation logs under `.pramanyx/logs/` in the checkout.

If a proxy re-signs HTTPS traffic, use the CA bundle supplied by your administrator. Keep certificate verification enabled.

```sh
export CURL_CA_BUNDLE=/path/to/ca-bundle.pem
export SSL_CERT_FILE=/path/to/ca-bundle.pem
export NODE_EXTRA_CA_CERTS=/path/to/ca-bundle.pem
```

For an unattended installation, set `PRAMANYX_DIR` and `PRAMANYX_INDUSTRIES` before launching. Valid industry selections include `retail,saas`, `all` and `none`. Change packages later in **Settings → Organization** or with `pramanyx industries`.

## Models

Choose a backend and a model in **Settings → Models**. For headless setup, copy [.env.example](../.env.example) to a local .env file and keep it out of version control. Saved settings take precedence. A local example assumes Ollama is running with the named models installed.

```env
PRAMANYX_BACKEND=ollama
PRAMANYX_CODER_MODEL=qwen2.5-coder:14b
PRAMANYX_NARRATOR_MODEL=qwen2.5-coder:14b
OLLAMA_BASE_URL=http://localhost:11434/v1
PRAMANYX_EMBED_MODEL=nomic-embed-text
```

Use `PRAMANYX_FALLBACK_BACKENDS=none` to disable provider failover. Review the model call log for the provider that served a request. Check which context and row data may be shared in **Settings → Organization**.

## Updates and recovery

- Run `pramanyx update` from a Git installation. It stops if local edits outside data or local commits prevent a safe update. For a snapshot install, rerun the installer.
- Use `pramanyx backups` to list local recovery points. Stop the API before `pramanyx restore <name>`. Review the planned changes and exclusions before confirming. Keep vault keys separately. See [Cloud recovery](PRAMANYX_CLOUD.md) for remote archives and managed databases.
- Before uninstalling, copy your state, keys and backups to a secure location. Older installs can store state under `data/` in the checkout. Migrated installs use `~/.pramanyx/state` or `%LOCALAPPDATA%\pramanyx` on Windows. Use `pramanyx doctor` to locate the checkout, state and launcher. Remove only the installation you intend to retire.

## Optional dependencies

The installer includes the extras. For source development, include all needed extras in a single sync because uv removes unselected extras. See [pyproject.toml](../pyproject.toml) for dependencies.

```sh
uv sync --all-extras
```

| Extra | Purpose |
| --- | --- |
| `cloud` | S3 archives with boto3 |
| `shared-state` | PostgreSQL state for shared deployments |
| `warehouse` | Drivers for Trino, SQL Server, Snowflake, BigQuery and other warehouses |
| `semantic` | Semantic search with Qdrant |
| `fastread` | Bulk reads with Polars |
| `crm` | Stripe, HubSpot and Salesforce mirrors |
| `knowledge-sync` | Confluence and Notion document sources |
| `docs` | Document extraction |
| `export` | PDF and PowerPoint reports |
| `observability` | Trace exports |
| `train` | AI Factory training dependencies |
| `dev` | Test and development tools |
