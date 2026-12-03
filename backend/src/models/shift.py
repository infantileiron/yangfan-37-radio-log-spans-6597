from datetime import date, datetime

from sqlalchemy import JSON, Date, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from src.models.base import Base, new_id, utcnow


class ShiftPlan(Base):
    """一个补听班次：在给定工时内排出的最优成档增量方案。"""

    __tablename__ = "shift_plans"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    shift_date: Mapped[date] = mapped_column(Date, index=True)
    budget_minutes: Mapped[int]
    work_minutes: Mapped[int]
    startup_default_minutes: Mapped[int]
    expected_new_archives: Mapped[float] = mapped_column(Float)
    idempotency_key: Mapped[str] = mapped_column(String(80), unique=True, index=True)
    note: Mapped[str] = mapped_column(Text)
    planner: Mapped[str] = mapped_column(String(160))
    plan: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class ShiftItem(Base):
    """班次中实际排定的单档节目，同日同档只允许出现一次。"""

    __tablename__ = "shift_items"
    __table_args__ = (
        UniqueConstraint("shift_date", "sample_id", name="one_shift_per_sample_per_day"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    shift_id: Mapped[str] = mapped_column(ForeignKey("shift_plans.id"), index=True)
    shift_date: Mapped[date] = mapped_column(Date, index=True)
    run_id: Mapped[str] = mapped_column(String(36), index=True)
    sample_id: Mapped[str] = mapped_column(String(120), index=True)
    band: Mapped[str] = mapped_column(String(40))
    effort_minutes: Mapped[int]
    reclaim_minutes: Mapped[float] = mapped_column(Float)
    margin_minutes: Mapped[float] = mapped_column(Float)
    probability_gain: Mapped[float] = mapped_column(Float)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
