"""补听班次 HTTP 接口测试：认证、权限、提交、撞档重排、幂等与回读。"""
from datetime import date

from fastapi.testclient import TestClient
from sqlalchemy import select

from migrations.bootstrap import migrate
from src.config.settings import Session, engine
from src.constants.workflow import Role, Stage
from src.main import app
from src.models.account import Account
from src.models.run import Run
from src.models.shift import ShiftItem, ShiftPlan
from src.utils.passwords import hash_password

MARGIN = 4.0
RUN_A = "a" * 36
RUN_B = "b" * 36
PASSWORD = "test-password-2026"


def _result(rows):
    return {
        "rows": rows,
        "summary": "接口测试计算单",
        "metrics": [
            {"label": "留出 MAE（分钟）", "value": 3.1},
            {"label": "校准绝对残差缓冲（分钟）", "value": MARGIN},
        ],
        "notes": [],
    }


def _row(sample_id, band, missing):
    return {
        "sample_id": sample_id, "band": band, "estimated": 12.0,
        "floor": max(0.0, 20.0 - missing), "missing": missing,
        "decision": "补听" if missing else "可成档",
    }


def _seed():
    migrate(engine)
    with Session.begin() as db:
        for role in Role:
            if db.get(Account, f"{role.value}@test.local") is None:
                db.add(Account(
                    email=f"{role.value}@test.local", role=role.value,
                    password_hash=hash_password(PASSWORD),
                ))
        if db.get(Run, RUN_A) is None:
            db.add(Run(
                id=RUN_A, dataset_id="dataset-a", label="接口计算单 A", parameter=20.0,
                actor="analyst@test.local", status=Stage.SUCCEEDED.value,
                result=_result([_row("HB-P01", "31 米", 8), _row("HB-P02", "41 米", 5)]),
            ))
        if db.get(Run, RUN_B) is None:
            db.add(Run(
                id=RUN_B, dataset_id="dataset-b", label="接口计算单 B", parameter=20.0,
                actor="analyst@test.local", status=Stage.SUCCEEDED.value,
                result=_result([_row("HB-P01", "31 米", 6), _row("HB-P09", "49 米", 9)]),
            ))


_seed()
client = TestClient(app)


def _token(role):
    response = client.post(
        "/api/auth/login",
        json={"email": f"{role}@test.local", "password": PASSWORD},
    )
    assert response.status_code == 200, response.text
    return response.json()["token"]


def _auth(role):
    return {"Authorization": f"Bearer {_token(role)}"}


def _payload(key, programs, day="2026-12-03", budget=120):
    return {
        "shift_date": day,
        "budget_minutes": budget,
        "startup_minutes": 10,
        "idempotency_key": key,
        "note": "接口测试班次",
        "programs": programs,
    }


def test_shifts_require_authentication():
    response = client.get("/api/shifts")
    assert response.status_code == 401
    response = client.post("/api/shifts", json=_payload("key-auth-001", []))
    assert response.status_code == 401


def test_viewer_cannot_submit_but_can_read():
    response = client.post(
        "/api/shifts",
        headers=_auth(Role.VIEWER.value),
        json=_payload("key-perm-001", [
            {"run_id": RUN_A, "sample_id": "HB-P01", "effort_minutes": 30, "reclaim_minutes": 8.0},
        ]),
    )
    assert response.status_code == 403
    assert client.get("/api/shifts", headers=_auth(Role.VIEWER.value)).status_code == 200


def test_create_shift_and_read_back_full_contract():
    response = client.post(
        "/api/shifts",
        headers=_auth(Role.ANALYST.value),
        json=_payload("key-api-0001", [
            {"run_id": RUN_A, "sample_id": "HB-P01", "effort_minutes": 30, "reclaim_minutes": 8.0},
            {"run_id": RUN_A, "sample_id": "HB-P02", "effort_minutes": 25, "reclaim_minutes": 4.0},
        ]),
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["created"] is True
    shift = body["shift"]
    assert shift["shift_date"] == "2026-12-03"
    assert shift["work_minutes"] == 75
    assert shift["budget_minutes"] == 120
    assert len(shift["items"]) == 2
    item = next(item for item in shift["items"] if item["sample_id"] == "HB-P01")
    assert 0.0 < item["probability_gain"] <= 1.0
    assert item["margin_minutes"] == MARGIN
    assert {band["band"] for band in shift["bands"]} == {"31 米", "41 米"}

    shift_id = shift["id"]
    detail = client.get(f"/api/shifts/{shift_id}", headers=_auth(Role.REVIEWER.value))
    assert detail.status_code == 200
    assert detail.json()["id"] == shift_id
    assert detail.json()["work_minutes"] == 75

    listed = client.get("/api/shifts?shift_date=2026-12-03", headers=_auth(Role.ANALYST.value))
    assert listed.status_code == 200
    assert any(entry["id"] == shift_id for entry in listed.json())
    empty = client.get("/api/shifts?shift_date=2026-12-05", headers=_auth(Role.ANALYST.value))
    assert empty.json() == []


def test_cross_run_same_program_collision_replans():
    # 先用计算单 B 的 HB-P01 在另一日期占位
    first = client.post(
        "/api/shifts",
        headers=_auth(Role.ANALYST.value),
        json=_payload("key-api-0002", [
            {"run_id": RUN_B, "sample_id": "HB-P01", "effort_minutes": 30, "reclaim_minutes": 6.0},
        ], day="2026-12-04"),
    )
    assert first.status_code == 201

    # 同日第二班再报 HB-P01（来自计算单 A）+ HB-P09：撞档节目进入 skipped，其余正常排
    second = client.post(
        "/api/shifts",
        headers=_auth(Role.ANALYST.value),
        json=_payload("key-api-0003", [
            {"run_id": RUN_A, "sample_id": "HB-P01", "effort_minutes": 30, "reclaim_minutes": 8.0},
            {"run_id": RUN_B, "sample_id": "HB-P09", "effort_minutes": 20, "reclaim_minutes": 7.0},
        ], day="2026-12-04"),
    )
    assert second.status_code == 201, second.text
    shift = second.json()["shift"]
    assert [item["sample_id"] for item in shift["items"]] == ["HB-P09"]
    assert any(
        skipped["sample_id"] == "HB-P01" and "先生效" in skipped["reason"]
        for skipped in shift["skipped"]
    )
    with Session() as db:
        assert len(db.scalars(select(ShiftItem).where(
            ShiftItem.shift_date == date(2026, 12, 4), ShiftItem.sample_id == "HB-P01"
        )).all()) == 1


def test_idempotent_retry_returns_same_shift():
    payload = _payload("key-api-0004", [
        {"run_id": RUN_A, "sample_id": "HB-P01", "effort_minutes": 30, "reclaim_minutes": 8.0},
    ], day="2026-12-06")
    first = client.post("/api/shifts", headers=_auth(Role.ANALYST.value), json=payload)
    retry = client.post("/api/shifts", headers=_auth(Role.ANALYST.value), json=payload)
    assert first.status_code == retry.status_code == 201
    assert first.json()["shift"]["id"] == retry.json()["shift"]["id"]
    assert retry.json()["created"] is False
    with Session() as db:
        assert db.scalar(select(ShiftPlan).where(
            ShiftPlan.idempotency_key == "key-api-0004"
        )).id == first.json()["shift"]["id"]


def test_invalid_payloads_are_rejected():
    headers = _auth(Role.ANALYST.value)
    # 未知计算单
    response = client.post("/api/shifts", headers=headers, json=_payload("key-api-0005", [
        {"run_id": "x" * 36, "sample_id": "HB-P01", "effort_minutes": 30, "reclaim_minutes": 8.0},
    ]))
    assert response.status_code == 422

    # Pydantic 层：耗时为负、幂等键过短
    response = client.post("/api/shifts", headers=headers, json=_payload("short", [
        {"run_id": RUN_A, "sample_id": "HB-P01", "effort_minutes": -1, "reclaim_minutes": 8.0},
    ]))
    assert response.status_code == 422

    # 不存在的班次回读 404
    assert client.get(f"/api/shifts/{'z' * 36}", headers=headers).status_code == 404
