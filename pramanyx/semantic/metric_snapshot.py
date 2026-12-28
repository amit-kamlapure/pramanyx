"""Supply grouped capture and replay policy to the platform snapshot store."""
from pramanyx.db import metric_snapshot as store


def _capture_grouped(conn, plan, sink):
    from pramanyx.ontology.release import ReleaseRefused
    from pramanyx.semantic.grouped_assurance import capture

    try:
        return capture(conn, plan, sink)
    except ReleaseRefused as exc:
        sink["reason"] = str(exc)
        return None


def pin(plan):
    return store.pin(plan, capture_grouped=_capture_grouped)


def _authorize_grouped(source):
    from pramanyx.semantic.grouped_assurance import authorized

    return authorized(source)


def load(owner, version):
    return store.load(owner, version, authorize_grouped=_authorize_grouped)
