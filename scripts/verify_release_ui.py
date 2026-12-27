"""#39. Run with a private Next build on 3001, API 18381 and a new output directory.

Disposable workspaces and signed browser users only. Real UI, permission checks,
evaluation storage, MLflow and routing. Use verify_native_release.py for native
inference. Direct invocation uses inert files and synthetic inference.
"""

import json
import os
import sys
from pathlib import Path
from urllib.parse import urlsplit

MAKER = "maker39@example.invalid"
REVIEWER = "reviewer39@example.invalid"


def environment():
    import verify_model_lifecycle as lab

    root = Path.cwd()
    assert (
        root.name.startswith("reader-scope-")
        and Path.home().resolve() == root
        and Path(os.environ["PRAMANYX_STATE_DIR"]).resolve() == root / "data"
    )
    (root / "registry").mkdir(exist_ok=True, mode=0o700)
    lab.ACTOR = MAKER
    os.environ.update(
        lab.SAFE,
        PRAMANYX_BACKEND="ollama",
        OLLAMA_BASE_URL=lab.ENDPOINT,
        PRAMANYX_MODELS_DIR=str(root / "data/models"),
        PRAMANYX_LLM_CONFIG_PATH=str(root / "data/llm_config.json"),
        MLFLOW_ALLOW_FILE_STORE="true",
        MLFLOW_ENABLE_TELEMETRY="false",
        DO_NOT_TRACK="1",
        PRAMANYX_ML_REGISTRY_DIR=str(root / "registry"),
        PRAMANYX_ML_REVIEWERS=json.dumps({"default": {lab.WS: [REVIEWER]}}),
    )
    if Path("native.json").exists():
        endpoint = json.loads(Path("native.json").read_text())["url"]
        if urlsplit(endpoint).hostname != "127.0.0.1":
            raise RuntimeError("The native trial requires a private runtime")
        os.environ["OLLAMA_BASE_URL"] = endpoint + "/v1"
    return lab


def fixture_runtime(lab, graph):
    import httpx

    from pramanyx.agent import structured_reading
    from pramanyx.llm import provider
    from pramanyx.routers import ontology

    native = httpx.Client.send
    runtime = None if Path("native.json").exists() else lab.Runtime()

    def send(client, request, **kwargs):
        if runtime and request.url.host == "fixture.invalid":
            return runtime.send(request, **kwargs)
        if request.url.host not in ("127.0.0.1", "localhost", "::1"):
            raise RuntimeError("Only local HTTP is permitted in the model pilot")
        result = native(client, request, **kwargs)
        if (
            not runtime
            and request.url.path.endswith("/chat/completions")
            and not result.is_error
        ):
            requested = json.loads(request.content)["model"]
            served = result.json().get("model") if result.is_stream_consumed else None
            with Path("native-calls.jsonl").open("a") as log:
                print(
                    json.dumps(
                        {
                            "requested": requested,
                            "served": served,
                            "status": result.status_code,
                        }
                    ),
                    file=log,
                )
        return result

    httpx.Client.send = send
    if runtime:
        provider._build_ollama_client = runtime.client
    ontology.served_ontology_graph = lambda *a, **kw: graph
    structured_reading.read = lambda *a, **kw: None
    return runtime


def seed(native=None):
    import asyncio

    if native:
        Path("native.json").write_text(json.dumps(native))
    lab = environment()
    # Create only the initial sample data in the isolated seed process.
    os.environ.update(
        PRAMANYX_LOCAL_USER=MAKER,
        PRAMANYX_REQUIRE_IDENTITY="0",
        PRAMANYX_SCIM_REQUIRED="0",
    )
    from pramanyx.agent.bootstrap import register_agent_plugins
    from pramanyx.org.context import set_actor
    from pramanyx.rbac.store import assign_role
    from pramanyx.routers import training
    from pramanyx.workspace.context import set_workspace_id

    register_agent_plugins()
    set_actor(MAKER)
    set_workspace_id(lab.WS)
    graph = lab.setup()
    runtime = fixture_runtime(lab, graph)
    for who in (MAKER, REVIEWER):
        assign_role("default", who, "owner")
    published = {}
    for i, name in enumerate(("initial39", "candidate39"), 1):
        checkpoint = Path(native["root"]) / str(i) if native else None
        number, _ = lab.trained(name, 0.9, checkpoint=checkpoint)
        result = training.post_publish(number)
        published[result["served_as"]] = "sha256:" + result["runtime_digest"]
    base, candidate = published
    os.environ.update(
        PRAMANYX_CODER_MODEL=base,
        PRAMANYX_NARRATOR_MODEL=base,
        PRAMANYX_FAST_NARRATOR_MODEL=candidate,
    )
    initial = asyncio.run(lab.answer(runtime, base))
    print("Seed answer", initial, file=sys.stderr)
    Path("fixture.json").write_text(
        json.dumps([published, graph.model_dump(mode="json")])
    )
    print(lab.CONN)


if __name__ == "fixture_app" and os.environ.get("PRAMANYX_OIDC_ISSUER"):
    fixture = environment()
    assert os.environ["PRAMANYX_REQUIRE_IDENTITY"] == "1"
    tags, shape = json.loads(Path("fixture.json").read_text())
    base, candidate = tags
    os.environ.update(
        PRAMANYX_CODER_MODEL=base,
        PRAMANYX_NARRATOR_MODEL=base,
        PRAMANYX_FAST_NARRATOR_MODEL=candidate,
    )
    from pramanyx.api import app as app
    from pramanyx.ontology.models import OntologyGraph

    simulator = fixture_runtime(fixture, OntologyGraph.model_validate(shape))
    if simulator:
        simulator.tags = tags


def verify(output, native=None):
    import time

    import httpx
    from playwright.sync_api import expect
    from verify_reader_scope import ORIGIN, PORT, verify_signed

    pages = {}
    fixture = {}

    def fixture_control(root, who, uid, credential, key):
        def activate(active):
            response = httpx.patch(
                f"http://127.0.0.1:{PORT}/scim/v2/Users/{uid}",
                trust_env=False,
                headers={"Authorization": "Bearer " + key},
                json={
                    "Operations": [{"op": "replace", "path": "active", "value": active}]
                },
            ).raise_for_status()
            assert response.json()["active"] is active

        fixture.update(root=root, activate=activate, token=lambda: credential(who))

    def confirmed_calls():
        return [
            json.loads(line)
            for line in (fixture["root"] / "native-calls.jsonl")
            .read_text()
            .splitlines()
        ]

    def replay_live(page, version):
        records = confirmed_calls()
        button(page, "Select model-assisted question").click()
        page.get_by_text(
            "I reviewed these questions for sensitive content", exact=False
        ).click()
        run = page.get_by_label("Production run", exact=True)
        previous = run.get_attribute("data-value")
        assert previous
        button(page, "Replay selected").click()
        expect(run).not_to_have_attribute("data-value", previous, timeout=40000)
        expect(run).to_contain_text("1/1 matched · Verified", timeout=20000)
        observed = confirmed_calls()[len(records) :]
        expected = f"pramanyx-own-default:v{version}"
        assert {r["requested"] for r in observed} == {expected}, observed
        assert {r["served"] for r in observed if r["served"]} == {expected}, observed
        # Inspect the registry independently of the web controls and ledger.
        os.environ.update(
            MLFLOW_ALLOW_FILE_STORE="true",
            MLFLOW_ENABLE_TELEMETRY="false",
            MLFLOW_DISABLE_TELEMETRY="true",
            DO_NOT_TRACK="1",
        )
        from mlflow import MlflowClient

        uri = (fixture["root"] / "registry" / "mlruns").as_uri()
        client = MlflowClient(tracking_uri=uri, registry_uri=uri)
        (registered,) = client.search_registered_models()
        live = client.get_model_version_by_alias(registered.name, "live")
        assert str(live.version) == str(version), live.version
        print("Verified live replay", expected, "MLflow live", live.version, flush=True)

    def button(page, name):
        return page.get_by_role("button", name=name, exact=True)

    def open_controls(page, conn):
        page.goto(
            f"{ORIGIN}/?tab=evals&layer=suites&workspace_id=study39&conn={conn}",
            timeout=55000,
        )
        button(page, "Review chat workload").click(timeout=22000)
        expect(
            page.get_by_text("Responder deployment · Study 39", exact=True)
        ).to_be_visible()

    def request(page, action):
        button(page, action).click()
        button(page, "Request ML review").click()
        expect(page.get_by_text("Awaiting ML review", exact=True)).to_be_visible()
        expect(button(page, "Approve promotion")).to_have_count(0)
        expect(button(page, "Approve rollback")).to_have_count(0)

    def check(page, conn, actor, _, out):
        page.set_default_timeout(17000)
        pages[actor] = page
        open_controls(page, conn)
        first = out.name == "initial"
        if actor == "maker39":
            if first:
                button(page, "Select model-assisted question").click()
                page.get_by_text(
                    "I reviewed these questions for sensitive content", exact=False
                ).click()
                button(page, "Replay selected").click()
                page.get_by_text(
                    "Regression controls and schedule", exact=False
                ).first.click(timeout=35000)
                page.get_by_label("Candidate version", exact=True).click()
                page.get_by_role("option", name="Fast slot", exact=False).click()
                page.get_by_text(
                    "I reviewed these questions and approve replay", exact=False
                ).click()
                button(page, "Run candidate evaluation").click()
                expect(button(page, "Promote version")).to_be_visible(timeout=35000)
                request(page, "Promote version")
            else:
                expect(
                    page.get_by_text("Awaiting ML review", exact=True)
                ).to_be_visible()
            return
        expect(
            page.get_by_text("How many orders are there?", exact=False)
        ).to_have_count(0)
        verb = "promotion" if first else "rollback"
        review = page.get_by_role("region", name="ML release review")
        expect(review).to_contain_text("MLflow v1 → v2" if first else "MLflow v2 → v1")
        review.screenshot(path=out / "review.png")
        button(page, "Approve " + verb).click()
        expect(review.get_by_text("Approved", exact=True)).to_be_visible()
        author = pages["maker39"]
        author.get_by_role("button", name="Refresh history", exact=True).first.click()
        expect(author.get_by_text("Approved", exact=True)).to_be_visible()
        button(author, "Promote version" if first else "Roll back").click()
        if first:
            fixture["activate"](False)
            button(author, "Confirm promotion").click()
            expect(
                author.get_by_role("alert").filter(has_text="Reviewer access changed")
            ).to_be_visible()
            fixture["activate"](True)
            button(author, "Refresh history").first.click()
            expect(author.get_by_text("Awaiting ML review", exact=True)).to_be_visible()
            expect(button(author, "Promote version")).to_have_count(0)
            time.sleep(1.1)
            page.context.clear_cookies()
            page.goto(ORIGIN + "/?tab=home")
            button(page, "Sign in").first.click()
            page.get_by_label("ID token").fill(fixture["token"]())
            button(page, "Continue").click()
            expect(page.get_by_title(REVIEWER, exact=True)).to_be_visible()
            open_controls(page, conn)
            button(page, "Approve promotion").click()
            expect(review.get_by_text("Approved", exact=True)).to_be_visible()
            button(author, "Refresh history").first.click()
            expect(author.get_by_text("Approved", exact=True)).to_be_visible()
            button(author, "Promote version").click()
            print(
                "PASS reviewer suspension, reactivation and fresh approval", flush=True
            )
        button(author, "Confirm " + verb).click()
        expect(
            author.get_by_text(
                "Version promoted for new Responder jobs."
                if first
                else "Previous Responder routing restored.",
                exact=True,
            )
        ).to_be_visible()
        expect(author.get_by_role("region", name="ML release review")).to_have_count(0)
        if native:
            replay_live(author, 2 if first else 1)
        if first:
            request(author, "Roll back")
        else:
            open_controls(author, conn)
            expect(button(author, "Roll back")).to_have_count(0)
            expect(
                author.get_by_text("· Rolled back ·", exact=False).first
            ).to_be_visible()
            author.get_by_role("region", name="Continuous evaluation").screenshot(
                path=out / "restored.png"
            )

    verify_signed(
        output,
        "scripts/verify_model_lifecycle.py",
        f"from fixture_app import seed; seed({native!r})",
        {"maker39": 1, "reviewer39": 2},
        check,
        fixture_app=__file__,
        fixture_control=fixture_control,
    )


if __name__ == "__main__":
    verify(Path(sys.argv[1]))
