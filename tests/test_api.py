from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import delete, event, exc, update
from sqlalchemy.orm import Session
from fastapi.testclient import TestClient

from app import db
from app.models import AuditLog, Transaction
from app.main import app


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("LEDGER_DB", str(tmp_path / "t.db"))
    with TestClient(app) as c:
        keys = {n: db.create_key(firm, role) for n, firm, role in
                [("a", "A", "write"), ("a_read", "A", "read"), ("a_sup", "A", "support"), ("b", "B", "write")]}
        yield c, {k: {"X-API-Key": v} for k, v in keys.items()}


def tx(**kw):
    return {"client_ref": "c1", "type": "deposit", "amount": "100.00", "currency": "USD",
            "occurred_at": "2024-01-15T10:00:00Z", **kw}


def post(c, h, rows):
    return c.post("/transactions/bulk", json=rows, headers=h).json()


def bal(c, h, ref="c1", **q):
    return c.get(f"/clients/{ref}/balance", params=q, headers=h).json()["balances"]


def test_bad_rows_rejected_good_rows_kept(env):
    c, h = env
    r = post(c, h["a"], [tx(), tx(amount="-5"), tx(currency="XXX"), tx(occurred_at="2999-01-01T00:00:00Z"),
                         tx(amount="1.005"), {"client_ref": "c1"}, tx(amount=True), tx(type="transfer")])
    assert (r["created"], r["rejected"]) == (1, 7)
    assert bal(c, h["a"]) == {"USD": "100.00"}


def test_resend_is_idempotent_and_conflicting_reuse_rejected(env):
    c, h = env
    rows = [tx(external_id="e1"), tx(external_id="e2", amount="5")]
    assert post(c, h["a"], rows)["created"] == 2
    again = post(c, h["a"], rows)
    assert (again["created"], again["duplicate"]) == (0, 2)
    bad = post(c, h["a"], [tx(external_id="e1", amount="999")])
    assert bad["results"][0]["status"] == "rejected"
    assert bal(c, h["a"]) == {"USD": "105.00"}


def test_duplicate_without_external_id_is_flagged(env):
    c, h = env
    r = post(c, h["a"], [tx(), tx()])
    assert r["results"][1]["flags"] == ["possible_duplicate"]


def test_concurrent_resend_creates_one(env):
    c, h = env
    with ThreadPoolExecutor(8) as ex:
        res = list(ex.map(lambda _: post(c, h["a"], [tx(external_id="race")]), range(8)))
    assert sum(r["created"] for r in res) == 1
    assert bal(c, h["a"]) == {"USD": "100.00"}


def test_tenant_isolation(env):
    c, h = env
    ids = [r["id"] for r in post(c, h["a"], [tx()])["results"]]
    assert bal(c, h["b"]) == {}
    assert c.get("/clients/c1/transactions", headers=h["b"]).json()["items"] == []
    assert c.post(f"/transactions/{ids[0]}/reverse", headers=h["b"]).status_code == 404
    assert c.get("/audit", headers=h["b"]).json()["items"] == []
    # same external_id in another firm is independent
    assert post(c, h["b"], [tx(external_id="x")])["created"] == 1
    assert post(c, h["a"], [tx(external_id="x")])["created"] == 1


def test_roles(env):
    c, h = env
    assert c.post("/transactions/bulk", json=[tx()], headers=h["a_read"]).status_code == 403
    assert c.get("/clients/c1/transactions", headers=h["a_sup"]).status_code == 403
    assert c.get("/clients/c1/balance", headers=h["a_sup"]).status_code == 200
    assert c.get("/clients/c1/balance").status_code == 401
    assert c.get("/clients/c1/balance", headers={"X-API-Key": "nope"}).status_code == 401


def test_reversal_corrects_balance_once_and_history_stays(env):
    c, h = env
    i = post(c, h["a"], [tx()])["results"][0]["id"]
    assert c.post(f"/transactions/{i}/reverse", json={"reason": "typo"}, headers=h["a"]).status_code == 201
    assert c.post(f"/transactions/{i}/reverse", headers=h["a"]).status_code == 409
    assert bal(c, h["a"]) == {"USD": "0.00"}
    items = c.get("/clients/c1/transactions", headers=h["a_read"]).json()["items"]
    assert [t["type"] for t in items] == ["deposit", "reversal"]
    rid = items[1]["id"]
    assert c.post(f"/transactions/{rid}/reverse", headers=h["a"]).status_code == 409


def test_ledger_and_audit_cannot_be_edited(env):
    c, h = env
    post(c, h["a"], [tx()])
    with Session(db.engine()) as s:
        for stmt in (update(Transaction).values(amount=1), delete(Transaction),
                     update(AuditLog).values(actor="x"), delete(AuditLog)):
            with pytest.raises(exc.DatabaseError):
                s.execute(stmt)
            s.rollback()


def test_bulk_ingest_uses_constant_number_of_queries(env):
    c, h = env
    rows = [tx(external_id=f"e{i}", client_ref=f"c{i % 7}", amount=str(i + 1)) for i in range(300)]
    n = []
    event.listen(db.engine(), "before_cursor_execute", lambda *a: n.append(a[2]))
    assert post(c, h["a"], rows)["created"] == 300
    assert post(c, h["a"], rows)["duplicate"] == 300
    assert len(n) < 30, f"{len(n)} statements for 600 rows"  # N+1 would be >1000


def test_audit_records_who_and_what(env):
    c, h = env
    i = post(c, h["a"], [tx()])["results"][0]["id"]
    c.post(f"/transactions/{i}/reverse", json={"reason": "typo"}, headers=h["a"])
    log = c.get("/audit", headers=h["a_read"]).json()["items"]
    assert [e["action"] for e in log] == ["create", "reverse"]
    assert log[0]["actor"] == "write#write" and "typo" in log[1]["detail"]


def test_balance_as_of_and_summary(env):
    c, h = env
    post(c, h["a"], [tx(occurred_at="2024-03-31T23:00:00Z"), tx(amount="30", type="withdrawal", occurred_at="2024-04-01T00:00:00Z"),
                     tx(amount="2.50", type="fee", occurred_at="2024-04-02T00:00:00Z"),
                     tx(amount="50", currency="JPY", occurred_at="2024-04-02T00:00:00Z")])
    assert bal(c, h["a"], as_of="2024-03-31") == {"USD": "100.00"}   # quarter-end
    assert bal(c, h["a"]) == {"USD": "67.50", "JPY": "50"}
    m = c.get("/clients/c1/summary", headers=h["a_read"]).json()["months"]
    assert m[2] == {"month": "2024-04", "currency": "USD", "inflows": "0.00", "outflows": "30.00", "fees": "2.50", "net": "-32.50"}


def test_large_amount_flagged(env):
    c, h = env
    assert post(c, h["a"], [tx(amount="250000")])["results"][0]["flags"] == ["large_amount"]


def test_cli_prints_a_working_key(tmp_path, monkeypatch):
    import subprocess, sys
    monkeypatch.setenv("LEDGER_DB", str(tmp_path / "cli.db"))
    key = subprocess.run([sys.executable, "-m", "app.cli", "F", "write"], capture_output=True, text=True,
                         check=True).stdout.strip().splitlines()[-1]
    with TestClient(app) as c:
        assert c.get("/clients/x/balance", headers={"X-API-Key": key}).status_code == 200


def test_balance_known_at_ignores_later_corrections(env):
    import time
    from datetime import datetime, timezone
    c, h = env
    i = post(c, h["a"], [tx()])["results"][0]["id"]
    time.sleep(1.1)
    before_fix = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    time.sleep(1.1)
    c.post(f"/transactions/{i}/reverse", headers=h["a"])
    assert bal(c, h["a"]) == {"USD": "0.00"}
    assert bal(c, h["a"], known_at=before_fix) == {"USD": "100.00"}  # the ledger as it was known then


def test_ingest_retries_after_a_lost_race_then_gives_up(env, monkeypatch):
    from sqlalchemy.exc import IntegrityError
    from app import ledger
    c, h = env
    real, calls = ledger._ingest, []

    def lose_first_race(*a):
        calls.append(1)
        if len(calls) == 1:
            raise IntegrityError("INSERT", {}, Exception("unique"))
        return real(*a)

    monkeypatch.setattr(ledger, "_ingest", lose_first_race)
    assert post(c, h["a"], [tx(external_id="r")])["created"] == 1 and len(calls) == 2

    calls.clear()
    monkeypatch.setattr(ledger, "_ingest", lambda *a: calls.append(1) or (_ for _ in ()).throw(IntegrityError("x", {}, Exception("u"))))
    with pytest.raises(IntegrityError):
        post(c, h["a"], [tx(external_id="r2")])
    assert len(calls) == 3  # bounded retries
