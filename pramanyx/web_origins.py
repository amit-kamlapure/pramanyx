"""Loopback defaults shared by the API and the local launcher."""

DEFAULT_WEB_ORIGINS = ",".join(
    f"http://{host}:{port}"
    for host in ("localhost", "127.0.0.1")
    for port in (3000, 3001, 3210)
)
