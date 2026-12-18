"""Standalone metric consumer. No API, network listener or other scheduler."""
import argparse
import logging
import os
import signal
import threading


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.parse_args()
    os.environ["PRAMANYX_DISABLE_SCHEDULERS"] = "1"

    from pramanyx.cloud.boundary import bind
    from pramanyx.db.backend import is_postgres
    from pramanyx.db.migrate import ensure_moved
    from pramanyx.security.authz import check_deployment_org, identity_unverifiable, require_identity_enabled

    if not is_postgres() or not require_identity_enabled():
        raise SystemExit("Standalone workers require shared PostgreSQL state and enforced sign-in.")
    if identity_unverifiable():
        raise SystemExit("The configured sign-in provider cannot verify identities.")
    logging.basicConfig(level=logging.INFO)
    check_deployment_org()
    bind()
    ensure_moved()

    from pramanyx.agent.bootstrap import register_agent_plugins
    from pramanyx.cloud_workers.runner import serve

    register_agent_plugins()
    stop = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.set())
    serve(stop)


if __name__ == "__main__":
    main()
