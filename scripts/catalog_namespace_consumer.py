"""Local #17/18 namespace contract consumer. Invoked via stdin by verify_catalog_namespace.

This process uses only the Python standard library. No registry, application
imports, credentials on the command line, redirects, proxy or filesystem state.
"""
import http.client
import json
import sys
from contextlib import closing
from http.cookies import SimpleCookie
from urllib.parse import quote, urlencode

BASE = "/api/2.1/unity-catalog"


def consume(case):
    port = case["port"]
    assert 1024 < port < 65536 and port not in (3001, 18381)
    workspace = case["workspace"]
    headers = {}

    def request(path, *, login=False, expected=200, scope=workspace, scenario="scoped"):
        outgoing = {"Authorization": "Bearer " + case["token"]} if login else headers.copy()
        if not login and scope is not None:
            outgoing["X-Pramanyx-Workspace"] = scope
        with closing(http.client.HTTPConnection("127.0.0.1", port, timeout=45)) as client:
            client.request("POST" if login else "GET", path, headers=outgoing)
            response = client.getresponse()
            raw = response.read()
            allowed = expected if isinstance(expected, tuple) else (expected,)
            route = path.removeprefix(BASE).split("/")[1].split("?")[0]
            assert response.status in allowed, (scenario, route, response.status, expected)
            if login:
                jar = SimpleCookie(response.getheader("Set-Cookie"))
                cookie, = jar.values()
                assert cookie["httponly"]
                headers["Cookie"] = cookie.OutputString(attrs=[])
            else:
                assert not any(marker in raw for marker in (b"/private/", b".duckdb", b"Bearer ", b"eyJ"))
            if response.status >= 400:
                return raw
            return json.loads(raw)

    session = request("/auth/session", login=True)
    assert session["signed_in"] and session["user_id"] == case["user"] and session["org_id"] == "default"
    rows = request(BASE + "/catalogs")["catalogs"]
    # On first use discover by comment. Thereafter the only lookup key is the
    # original identifier retained by the consumer, even after a label change.
    cid = case.get("catalog")
    if not cid:
        first, = [row for row in rows if row["comment"] == case["label"]]
        cid = first["name"]
    catalog = quote(cid, safe="")
    schema = catalog + ".main"
    table = schema + ".orders"
    paths = ["/catalogs/" + catalog, "/schemas?" + urlencode({"catalog_name": cid}),
             "/schemas/" + schema, "/tables?" + urlencode({"catalog_name": cid, "schema_name": "main"}),
             "/tables/" + table]
    if case["check_scope"]:
        # Keep the signed cookie. Dropping the workspace must not become an
        # anonymous check. Test both orders so neither selector can silently win.
        for path in ["/catalogs", *paths]:
            request(BASE + path, scope=None, expected=403, scenario="omitted")
            request(BASE + path, scope="separate", expected=403, scenario="ungranted")
            for header, query in ((workspace, "separate"), ("separate", workspace)):
                conflict = path + ("&" if "?" in path else "?") + urlencode({"workspace_id": query})
                request(BASE + conflict, scope=header, expected=(400, 403, 422), scenario="conflict")

    if not case["visible"]:
        assert not any(row["name"] == cid or row["comment"] == case["label"] for row in rows)
        for path in paths:
            request(BASE + path, expected=404)
        checked = 0
        if case["check_scope"]:
            rid = case["receipt"]
            assert rid
            missing = ("1" if rid.startswith("0") else "0") + rid[1:]

            def denied(key, suffix):
                return request("/receipt/" + quote(key, safe="") + suffix,
                               expected=404, scenario="detached receipt" + suffix)

            for suffix in ("", "/sources", "/trace"):
                body = denied(rid, suffix)
                assert body == denied(missing, suffix), "Detached receipt distinguishable from missing ID"
                assert not any(value.encode() in body for value in (rid, cid, "orders", "amount", "executed_sql"))
                checked += 1
        return {"visible": False, "reads": 6, "opaque_receipt_reads": checked}
    cat, schemas, sch, tables, obj = [request(BASE + path) for path in paths]
    assert cat in rows and cat["name"] == cat["id"] == cid and cat["comment"] == case["label"]
    assert cat["securable_type"] == "CATALOG"
    assert any(s["full_name"] == sch["full_name"] for s in schemas["schemas"])
    assert sch["catalog_name"] == cid and sch["name"] == "main" and sch["full_name"] == schema
    assert sch["securable_type"] == "SCHEMA"
    assert obj in tables["tables"] and obj["catalog_name"] == cid and obj["schema_name"] == "main"
    assert obj["name"] == "orders" and obj["full_name"] == table and obj["securable_type"] == "TABLE"
    return {"visible": True, "reads": 6, "catalog": cid, "schema": schema, "table": obj}


if __name__ == "__main__":
    if not sys.flags.isolated or not sys.flags.no_site or not __debug__:
        raise SystemExit("Use verify_catalog_namespace.py")
    print(json.dumps(consume(json.load(sys.stdin))))
