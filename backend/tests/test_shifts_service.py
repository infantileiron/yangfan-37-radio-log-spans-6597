"""补听班次服务集成测试：跨单同节目、同日撞档重排、幂等重试与回读。"""
from datetime import date
from threading import Barrier, Thread

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

import src.config.settings as settings
from migrations.bootstrap import migrate
from src.business.scheduling import probability_gain
from src.constants.workflow import Stage
from src.models.run import Run
from src.models.shift import ShiftItem, ShiftPlan
from src.schemas.requests import ShiftProgram, ShiftRequest
from src.services import shifts

MARGIN = 4.0
RUN_A = "r" + "1" * 35
RUN_B = "r" + "2" * 35


def _result(rows, margin=MARGIN):
    return {
        "rows": rows,
        "summary": "测试计算单",
        "metrics": [
            {"label": "留出 MAE（分钟）", "value": 3.1},
            {"label": "校准绝对残差缓冲（分钟）", "value": margin},
        ],
        "notes": [],
    }


def _row(sample_id, band, missing, estimated=12.0):
    return {
        "sample_id": sample_id, "band": band, "estimated": estimated,
        "floor": max(0.0, 20.0 - missing), "missing": missing,
        "decision": "补听" if missing else "可成档",
    }


@pytest.fixture()
def db_session(monkeypatch, tmp_path):
    from sqlalchemy import event, pool
    engine = create_engine(
        f"sqlite:///{tmp_path / 'shifts-test.db'}",
        connect_args={"check_same_thread": False, "timeout": 30},
        poolclass=pool.NullPool,
    )

    @event.listens_for(engine, "connect")
    def _set_sqlite_pragmas(dbapi_connection, _record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA busy_timeout=30000")
        cursor.close()

    migrate(engine)
    TestingSession = sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(settings, "engine", engine)
    monkeypatch.setattr(settings, "Session", TestingSession)
    monkeypatch.setattr(shifts, "engine", engine)
    monkeypatch.setattr(shifts, "Session", TestingSession)
    return TestingSession


def _make_run(session, run_id, rows):
    run = Run(
        id=run_id, dataset_id="dataset-" + run_id, label=f"计算单 {run_id}",
        parameter=20.0, actor="analyst@demo.local", status=Stage.SUCCEEDED.value,
        result=_result(rows), artifact=None, error=None, lease=None, attempts=1,
    )
    session.add(run)


def _shift_request(day, key, programs, budget=120, startup=10):
    return ShiftRequest(
        shift_date=day, budget_minutes=budget, startup_minutes=startup,
        idempotency_key=key, note="测试班次排程",
        programs=[ShiftProgram(**program) for program in programs],
    )


def test_submit_plans_shift_and_persists_items(db_session):
    with db_session.begin() as session:
        _make_run(session, RUN_A, [_row("HB-P01", "31 米", 8), _row("HB-P02", "41 米", 5)])
    run_id = RUN_A
    body = _shift_request(
        date(2026, 12, 3), "key-0001",
        [
            {"run_id": run_id, "sample_id": "HB-P01", "effort_minutes": 30, "reclaim_minutes": 8.0},
            {"run_id": run_id, "sample_id": "HB-P02", "effort_minutes": 25, "reclaim_minutes": 4.0},
        ],
    )
    view, created = shifts.submit_shift(body, "analyst@demo.local")
    assert created is True
    assert len(view["items"]) == 2
    # 两个频段各扣一次开机：10 + 30 + 10 + 25
    assert view["work_minutes"] == 75
    assert {band["band"] for band in view["bands"]} == {"31 米", "41 米"}
    assert view["expected_new_archives"] == pytest.approx(
        probability_gain(8, MARGIN) + probability_gain(4, MARGIN), abs=1e-5
    )
    with db_session() as session:
        assert session.scalar(select(__import__("sqlalchemy").func.count()).select_from(ShiftItem)) == 2


def test_same_program_id_spans_multiple_runs_but_occupies_once(db_session):
    with db_session.begin() as session:
        _make_run(session, RUN_A, [_row("HB-P01", "31 米", 8)])
        _make_run(session, RUN_B, [_row("HB-P01", "31 米", 6), _row("HB-P09", "49 米", 9)])
    body = _shift_request(
        date(2026, 12, 3), "key-0002",
        [{"run_id": RUN_A, "sample_id": "HB-P01", "effort_minutes": 30, "reclaim_minutes": 8.0}],
    )
    shifts.submit_shift(body, "analyst@demo.local")

    # 第二班再次提交同一节目编号（来自另一张计算单）：撞档 → 按剩余节目重排
    body2 = _shift_request(
        date(2026, 12, 3), "key-0003",
        [
            {"run_id": RUN_B, "sample_id": "HB-P01", "effort_minutes": 30, "reclaim_minutes": 6.0},
            {"run_id": RUN_B, "sample_id": "HB-P09", "effort_minutes": 20, "reclaim_minutes": 7.0},
        ],
    )
    view2, created2 = shifts.submit_shift(body2, "analyst@demo.local")
    assert created2 is True
    assert [item["sample_id"] for item in view2["items"]] == ["HB-P09"]
    assert any(item["sample_id"] == "HB-P01" and "先生效" in item["reason"] for item in view2["skipped"])
    with db_session() as session:
        rows = session.scalars(select(ShiftItem).where(ShiftItem.sample_id == "HB-P01")).all()
        assert len(rows) == 1  # 同日每档只排一班


def test_idempotent_retry_does_not_double_occupy(db_session):
    with db_session.begin() as session:
        _make_run(session, RUN_A, [_row("HB-P01", "31 米", 8)])
    run_id = RUN_A
    body = _shift_request(
        date(2026, 12, 3), "key-retry-0001",
        [{"run_id": run_id, "sample_id": "HB-P01", "effort_minutes": 30, "reclaim_minutes": 8.0}],
    )
    first, created_first = shifts.submit_shift(body, "analyst@demo.local")
    second, created_second = shifts.submit_shift(body.model_copy(deep=True), "analyst@demo.local")
    assert created_first is True and created_second is False
    assert first["id"] == second["id"]
    with db_session() as session:
        assert session.scalar(select(__import__("sqlalchemy").func.count()).select_from(ShiftPlan)) == 1
        assert session.scalar(select(__import__("sqlalchemy").func.count()).select_from(ShiftItem)) == 1


def test_concurrent_submissions_serialize_and_replan(db_session):
    with db_session.begin() as session:
        _make_run(session, RUN_A, [_row("HB-P01", "31 米", 8), _row("HB-P02", "31 米", 7)])
    run_id = RUN_A
    barrier = Barrier(2)
    results = []

    def worker(key, sample):
        barrier.wait()
        body = _shift_request(
            date(2026, 12, 4), key,
            [{"run_id": run_id, "sample_id": sample, "effort_minutes": 30, "reclaim_minutes": 8.0}],
        )
        results.append(shifts.submit_shift(body, "analyst@demo.local"))

    threads = [
        Thread(target=worker, args=("key-conc-0001", "HB-P01")),
        Thread(target=worker, args=("key-conc-0002", "HB-P02")),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert all(created for _, created in results)
    with db_session() as session:
        occupied = set(session.scalars(select(ShiftItem.sample_id)))
    assert occupied == {"HB-P01", "HB-P02"}
    assert len({view["id"] for view, _ in results}) == 2


def test_read_back_includes_probability_gain_and_work_minutes(db_session):
    with db_session.begin() as session:
        _make_run(session, RUN_A, [_row("HB-P01", "31 米", 8)])
    run_id = RUN_A
    body = _shift_request(
        date(2026, 12, 3), "key-read-0001",
        [{"run_id": run_id, "sample_id": "HB-P01", "effort_minutes": 30, "reclaim_minutes": 8.0}],
    )
    created_view, _ = shifts.submit_shift(body, "analyst@demo.local")
    listed = shifts.list_shifts(date(2026, 12, 3))
    assert len(listed) == 1
    detail = shifts.get_shift(created_view["id"])
    item = detail["items"][0]
    assert item["probability_gain"] == pytest.approx(probability_gain(8, MARGIN), abs=1e-5)
    assert item["margin_minutes"] == MARGIN
    assert detail["work_minutes"] == 40  # 开机 10 + 补听 30
    assert shifts.list_shifts(date(2026, 12, 5)) == []


def test_validation_errors(db_session):
    from fastapi import HTTPException

    with db_session.begin() as session:
        _make_run(session, RUN_A, [_row("HB-P01", "31 米", 8), _row("HB-OK", "41 米", 0)])
    run_id = RUN_A

    # 节目不存在于该计算单
    with pytest.raises(HTTPException) as exc:
        shifts.submit_shift(
            _shift_request(
                date(2026, 12, 3), "key-val-0001",
                [{"run_id": run_id, "sample_id": "NOPE", "effort_minutes": 10, "reclaim_minutes": 5.0}],
            ),
            "analyst@demo.local",
        )
    assert exc.value.status_code == 422

    # 已可成档的节目不接受补听
    with pytest.raises(HTTPException) as exc:
        shifts.submit_shift(
            _shift_request(
                date(2026, 12, 3), "key-val-0002",
                [{"run_id": run_id, "sample_id": "HB-OK", "effort_minutes": 10, "reclaim_minutes": 5.0}],
            ),
            "analyst@demo.local",
        )
    assert exc.value.status_code == 422

    # 同班次内重复填报
    with pytest.raises(HTTPException) as exc:
        shifts.submit_shift(
            _shift_request(
                date(2026, 12, 3), "key-val-0003",
                [
                    {"run_id": run_id, "sample_id": "HB-P01", "effort_minutes": 10, "reclaim_minutes": 5.0},
                    {"run_id": run_id, "sample_id": "HB-P01", "effort_minutes": 12, "reclaim_minutes": 6.0},
                ],
            ),
            "analyst@demo.local",
        )
    assert exc.value.status_code == 422
