"""A filtered read of the Record reads as far back as it must (2026-12-01: theLook's approved "Repeat buyer"
Definition fell out of every definitions reader — the Definition page, the answers that lean on definitions, the
context evals — once one day of chats and eval runs booked 2,000 newer observations and findings: the claims of every
kind shared one newest-first window and the kind was filtered after it).
"""
from __future__ import annotations

import uuid

from pramanyx.record import claims as C
from pramanyx.record import writers as W


def test_a_rare_kind_is_read_past_any_number_of_newer_claims_of_other_kinds():
    conn = "cw" + uuid.uuid4().hex[:8]
    W.write_definition(connection_id=conn, term="Repeat buyer", text="Two or more orders.", by="user:ana")
    for i in range(250):            # more than the first window of a limit-5 read (200 rows)
        C.book(C.Claim(kind="observation", statement=C.Statement(text=f"seen {i}"), tier="said",
                       warrants=[C.said_warrant("conversation", f"turn-{i}", f"seen {i}")]),
               key=C.claim_key("observation", conn, str(i)), conn_id=conn)
    got = C.list_claims(kind="definition", conn_id=conn, limit=5)
    assert [c.extra.get("term") for c in got] == ["Repeat buyer"]
    assert [c.extra.get("term") for c in W.definitions(conn)] == ["Repeat buyer"]
    assert len(C.list_claims(conn_id=conn, limit=5)) == 5, "an unfiltered read is the newest, as before"
