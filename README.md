<div align="center">
  <h1>
    <picture>
      <source media="(prefers-color-scheme: dark)" srcset="docs/assets/brand/pramanyx-lockup-white.png" />
      <img src="docs/assets/brand/pramanyx-lockup-black.png" width="380" alt="Pramanyx" />
    </picture>
  </h1>
  <p>
    <a href="https://github.com/amit-kamlapure/pramanyx/actions/workflows/ci.yml"><img src="https://github.com/amit-kamlapure/pramanyx/actions/workflows/ci.yml/badge.svg" alt="CI" /></a>
    <a href="LICENSE"><img src="https://img.shields.io/badge/license-Apache--2.0-black" alt="License: Apache-2.0" /></a>
    <img src="https://img.shields.io/badge/status-alpha-orange" alt="Status: alpha" />
    <img src="https://img.shields.io/badge/python-3.11+-blue" alt="Python 3.11+" />
  </p>
  <p><strong>Open-source analytics for teams that need to explain their numbers.</strong></p>
  <p><a href="#quick-start">Quick start</a> · <a href="docs/readme/pramanyx-tour.mp4?raw=true">98-second tour</a> · <a href="FEATURES.md">Features</a> · <a href="docs/PRAMANYX_CLOUD.md">Hosting</a></p>
</div>

Ask a question in **Coworker**, inspect the SQL, then explore the result in **Data Canvas**.
Pramanyx connects to your warehouse and lets analysts and agents reuse approved metric definitions
across conversations, dashboards and scheduled checks.

![Pramanyx Briefing with synthetic retail data](docs/readme/hero.png)

## What's inside

Suppose sales fell last week. Did customers buy less, did a filter change, or did someone redefine revenue?

| Task | Where to start |
| --- | --- |
| Investigate the drop | Ask or Coworker can break a question into steps, delegate work to specialists and show the supporting queries. |
| Check the calculation | Open the metric in the Semantic Layer. Review its source, grain, joins and filters. Inspect related business concepts in Ontology. |
| Explain two answers | Compare their definitions and filters. Where compatible snapshots exist, replay the alternatives to quantify the effect of underlying data changes. |
| Test a proposed change | Simulate the impact on dependent answers. Protect critical questions so a failed replay can block release. |
| Keep watch | Schedule a governed answer, review a monitor or inspect agent runs and evaluation results. |

[How it works](https://amit-kamlapure.github.io/pramanyx/how-it-works.html) · [Capability reference](FEATURES.md) · [Roadmap](ROADMAP.md)

## Quick start

Review the installer for your platform, then run it in a terminal.

**macOS or Linux** · [install.sh](install.sh)

```sh
curl -LsSf https://raw.githubusercontent.com/amit-kamlapure/pramanyx/main/install.sh | sh
```

**Windows PowerShell** · [install.ps1](install.ps1)

```powershell
powershell -ExecutionPolicy ByPass -c "irm https://raw.githubusercontent.com/amit-kamlapure/pramanyx/main/install.ps1 | iex"
```

1. Choose industry packages or press Enter to keep them all. Open [localhost:3000](http://localhost:3000). The API defaults to port 8000.
2. Connect a read-only source. For a first run without a warehouse, run `pramanyx seed` from the checkout before starting the app. **Seeding replaces the demo database.**
3. Select a model under **Settings → Models**. On the seeded dataset, try *Which region had the largest one-day revenue drop?* Open the sources and check the query.

### What it installs, and where

The installer puts the checkout in `~/pramanyx` by default, sets up Python 3.11 through uv and uses Node.js 20.9+ or installs a private Node 24. Set `PRAMANYX_DIR` to change the location.
For unattended setup, set `PRAMANYX_INDUSTRIES` or pass `--industries all --no-start`.

```sh
pramanyx up       # start the app again
pramanyx doctor   # inspect ports, dependencies and state location
pramanyx backups  # list available local backups
pramanyx update   # update a clean installation
```

For corporate proxies, see [certificate settings](docs/LOCAL_SETUP.md#network-and-installation) including `SSL_CERT_FILE` and `NODE_EXTRA_CA_CERTS`.
WSL2 support is unverified, so this project does not claim it.

## Pick your models

Choose a local runtime such as Ollama or a hosted provider such as OpenAI, Gemini or OpenRouter.
You can choose separate models for SQL and narration. Hosted calls can send context outside your network.
Review provider settings and organization permissions before connecting sensitive data.

Personal ChatGPT sign-in supports interactive work. Scheduled evaluations require a shared inference route.
See [model configuration](docs/LOCAL_SETUP.md#models) and [evaluation controls](docs/PRODUCTION_EVALUATIONS.md).

## Configuration

| Environment | Guide |
| --- | --- |
| Local installation | [Setup, updates and recovery](docs/LOCAL_SETUP.md) · [Environment variables](.env.example) |
| Private AWS pilot | [Architecture](docs/AWS_HOSTING.md) · [Installation](docs/AWS_INSTALL.md) · [OIDC and SCIM](docs/CLOUD_AUTH.md) |
| Agents | [Team routing](docs/COWORKER_TEAMS.md) · [Enterprise simulation](docs/ENTERPRISE_SIMULATION.md) · [Session workflow proposal](docs/AGENT_SESSION_WORKFLOWS.md) |
| Business simulation | [Year-one UI harness](docs/YEAR_ONE.md) · 54 local checkpoints, 15 signed personas, 52 weekly closes and an offline evidence report |
| Operations | [Workers](docs/CLOUD_WORKERS.md) · [Interactive capacity](docs/INTERACTIVE_WORKERS.md) · [Recovery and acceptance evidence](docs/PRAMANYX_CLOUD.md) · [Trino lab](deploy/trino-lab/README.md) |

**Alpha.** Keep the API on loopback for local use. Before exposing it, read [Security](SECURITY.md).
Hosted deployments require verified identity and one installation per organization.
Pin the organization claim with `PRAMANYX_DEPLOYMENT_ORG` and enable `PRAMANYX_REQUIRE_IDENTITY`.
The AWS pilot has a single application host. Production failover and capacity validation remain open.

## Contributing and security

Start with [Contributing](CONTRIBUTING.md) and the [repository conventions](AGENTS.md).
Report vulnerabilities [privately](SECURITY.md).

## License

[Apache 2.0](LICENSE) · [Third-party notices](NOTICE)
