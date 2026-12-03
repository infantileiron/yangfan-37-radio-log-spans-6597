"""补听班次的提交、撞档重排与回读。"""
import sqlalchemy
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from src.business.scheduling import plan_shift
from src.config.settings import Session, engine
from src.constants.workflow import Stage
from src.models.run import Run
from src.models.shift import ShiftItem, ShiftPlan
from src.schemas.resources import shift_view
from src.services.audit import record

# 同日所有班次提交共用一把咨询锁：两班并发提交时先拿锁者先占位，
# 后到者只能在剩余节目上重排。键固定为业务编号 3701。
DAY_LOCK_KEY = 3701
MARGIN_LABEL = "校准绝对残差缓冲（分钟）"


def calibration_margin(run):
    """从计算单指标中取出校准绝对残差 90% 分位缓冲。"""
    for metric in run.result.get("metrics", []):
        if metric.get("label") == MARGIN_LABEL:
            return float(metric["value"])
    return None


class AdvisoryLock:
    """事务级咨询锁：PostgreSQL 用 pg_advisory_xact_lock，本地 SQLite 退化为空操作。"""

    def __init__(self, db, key):
        self.db = db
        self.key = key
        self.supported = engine.dialect.name == "postgresql"

    def __enter__(self):
        if self.supported:
            self.db.execute(sqlalchemy.text("SELECT pg_advisory_xact_lock(:key)"), {"key": self.key})
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


def _run_index(db):
    """载入所有成功计算单，按编号索引，供跨单查询同一节目编号。"""
    statement = select(Run).where(Run.status == Stage.SUCCEEDED.value, Run.result.is_not(None))
    return {run.id: run for run in db.scalars(statement)}


def list_shifts(shift_date=None):
    with Session() as db:
        statement = select(ShiftPlan).order_by(
            ShiftPlan.shift_date.desc(), ShiftPlan.created_at.desc(), ShiftPlan.id.desc()
        )
        if shift_date is not None:
            statement = statement.where(ShiftPlan.shift_date == shift_date)
        return [shift_view(shift) for shift in db.scalars(statement)]


def get_shift(shift_id):
    with Session() as db:
        shift = db.get(ShiftPlan, shift_id)
        if shift is None:
            raise HTTPException(404, "补听班次不存在。")
        return shift_view(shift)


def submit_shift(body, planner):
    # 重试先在锁外查幂等键：同一请求体重放直接返回既有班次，不重复占位。
    with Session() as db:
        existing = db.scalar(select(ShiftPlan).where(ShiftPlan.idempotency_key == body.idempotency_key))
        if existing is not None:
            if existing.planner != planner:
                raise HTTPException(409, "幂等键已被其他账号使用，请更换后再提交。")
            return shift_view(existing), False

    with Session.begin() as db:
        with AdvisoryLock(db, DAY_LOCK_KEY):
            replay = db.scalar(select(ShiftPlan).where(ShiftPlan.idempotency_key == body.idempotency_key))
            if replay is not None:
                return shift_view(replay), False

            run_index = _run_index(db)
            missing_run = next(
                (program.run_id for program in body.programs if program.run_id not in run_index), None
            )
            if missing_run is not None:
                raise HTTPException(422, f"计算单 {missing_run} 不存在或尚未实算成功。")

            # 同一请求内同一档节目不允许重复填报（即便来自多张计算单）。
            seen = set()
            duplicates = set()
            for program in body.programs:
                if program.sample_id in seen:
                    duplicates.add(program.sample_id)
                seen.add(program.sample_id)
            if duplicates:
                raise HTTPException(422, f"同一班次内节目编号重复：{', '.join(sorted(duplicates))}。")

            occupied = set(
                db.scalars(select(ShiftItem.sample_id).where(ShiftItem.shift_date == body.shift_date))
            )

            candidates = []
            rejected = []
            excluded = []
            for program in body.programs:
                run = run_index[program.run_id]
                row = next(
                    (item for item in run.result["rows"] if item["sample_id"] == program.sample_id), None
                )
                if row is None:
                    rejected.append((program.sample_id, "节目不属于该计算单。"))
                    continue
                if row["missing"] <= 0:
                    rejected.append((program.sample_id, "该档已可成档，无需补听。"))
                    continue
                margin = calibration_margin(run)
                if margin is None or margin <= 0:
                    rejected.append(
                        (program.sample_id, "原计算单缺少有效的校准残差缓冲，无法估算概率增量。")
                    )
                    continue
                if program.sample_id in occupied:
                    # 撞档不报错：后生效班次按剩余节目重排，撞档节目记入 skipped 供核对。
                    excluded.append({
                        "sample_id": program.sample_id,
                        "band": row["band"],
                        "run_id": program.run_id,
                        "reason": "同日已排入先生效的其他班次，本班按剩余节目重排。",
                    })
                    continue
                candidates.append({
                    "sample_id": program.sample_id,
                    "band": row["band"],
                    "run_id": program.run_id,
                    "effort_minutes": program.effort_minutes,
                    "reclaim_minutes": program.reclaim_minutes,
                    "margin": margin,
                })

            if rejected:
                detail = "；".join(f"{sample_id}：{reason}" for sample_id, reason in rejected)
                raise HTTPException(422, f"补听节目校验未通过：{detail}")
            if not candidates:
                raise HTTPException(422, "所报节目同日均已排入其他班次，没有可重排的剩余节目。")

            plan = plan_shift(candidates, body.budget_minutes, body.startup_minutes)
            plan["skipped"] = excluded + plan["skipped"]
            shift = ShiftPlan(
                shift_date=body.shift_date,
                budget_minutes=body.budget_minutes,
                work_minutes=plan["work_minutes"],
                startup_default_minutes=body.startup_minutes,
                expected_new_archives=plan["expected_new_archives"],
                idempotency_key=body.idempotency_key,
                note=body.note,
                planner=planner,
                plan=plan,
            )
            db.add(shift)
            db.flush()
            for item in plan["items"]:
                db.add(ShiftItem(
                    shift_id=shift.id,
                    shift_date=body.shift_date,
                    run_id=item["run_id"],
                    sample_id=item["sample_id"],
                    band=item["band"],
                    effort_minutes=item["effort_minutes"],
                    reclaim_minutes=item["reclaim_minutes"],
                    margin_minutes=item["margin_minutes"],
                    probability_gain=item["probability_gain"],
                ))
            try:
                db.flush()
            except IntegrityError as exc:
                raise HTTPException(409, "同日每档节目只能排一班，撞档节目请从剩余节目中重排。") from exc
            record(db, planner, "shift_scheduled", shift.id)
            view = shift_view(shift)
    return view, True
