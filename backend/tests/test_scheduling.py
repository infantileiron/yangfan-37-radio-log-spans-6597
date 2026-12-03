"""补听排程纯算法测试：概率增量、频段开机费、背包最优与确定性。"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.business.scheduling import plan_shift, probability_gain  # noqa: E402


def test_probability_gain_is_normal_cdf_and_monotone():
    assert probability_gain(0.0, 4.0) == 0.0
    first = probability_gain(2.0, 4.0)
    second = probability_gain(6.0, 4.0)
    assert 0.0 < first < second < 1.0
    # 补回分钟等于缓冲（约一个残差尺度）时概率应在 0.5~0.9 之间
    assert 0.5 < probability_gain(4.0, 4.0) < 0.9


def test_probability_gain_requires_positive_margin():
    with pytest.raises(ValueError):
        probability_gain(5.0, 0.0)


def _candidate(sample_id, band, effort, reclaim, margin=4.0, run_id="run-1"):
    return {
        "sample_id": sample_id, "band": band, "run_id": run_id,
        "effort_minutes": effort, "reclaim_minutes": reclaim, "margin": margin,
    }


def test_startup_charged_once_per_band():
    # 单频段两台节目：开机 10 + 30 + 30 = 70 分钟
    candidates = [
        _candidate("A", "31 米", 30, 8.0),
        _candidate("B", "31 米", 30, 2.0),
    ]
    plan = plan_shift(candidates, budget_minutes=100, default_startup_minutes=10)
    assert plan["work_minutes"] == 70
    band = plan["bands"][0]
    assert band["startup_minutes"] == 10
    assert band["work_minutes"] == 70
    assert band["sample_ids"] == ["A", "B"]
    assert plan["expected_new_archives"] == pytest.approx(
        probability_gain(8, 4) + probability_gain(2, 4)
    )


def test_band_dropped_when_startup_plus_cheapest_item_over_budget():
    candidates = [_candidate("A", "31 米", 50, 8.0)]
    plan = plan_shift(candidates, budget_minutes=55, default_startup_minutes=10)
    assert plan["items"] == []
    assert plan["work_minutes"] == 0
    assert plan["skipped"] and "开机" in plan["skipped"][0]["reason"]


def test_knapsack_prefers_higher_expected_gain_within_budget():
    # 预算 50（含开机 10）：只能在耗时 35 的高增量 A 与耗时 20+15 的 B/C 之间取舍
    candidates = [
        _candidate("A", "31 米", 35, 20.0),  # 概率接近 1
        _candidate("B", "31 米", 20, 6.0),
        _candidate("C", "31 米", 15, 6.0),
    ]
    plan = plan_shift(candidates, budget_minutes=50, default_startup_minutes=10)
    selected = {item["sample_id"] for item in plan["items"]}
    assert selected == {"B", "C"}
    assert plan["work_minutes"] == 45


def test_each_band_pays_startup_only_once_but_separately():
    candidates = [
        _candidate("A", "31 米", 20, 6.0),
        _candidate("B", "41 米", 20, 6.0),
    ]
    plan = plan_shift(candidates, budget_minutes=100, default_startup_minutes=10)
    assert plan["work_minutes"] == 60  # 两个频段各扣一次开机
    assert {band["band"] for band in plan["bands"]} == {"31 米", "41 米"}


def test_cross_band_combination_respects_budget():
    candidates = [
        _candidate("A", "31 米", 40, 20.0),
        _candidate("B", "41 米", 40, 20.0),
    ]
    # 单班总工时 60，开机各 10：两个频段共需 100，只能进一个
    plan = plan_shift(candidates, budget_minutes=60, default_startup_minutes=10)
    assert len(plan["bands"]) == 1
    assert plan["work_minutes"] == 50
    assert plan["skipped"][0]["reason"].startswith("该频段整体未进入")


def test_deterministic_tie_break_lexicographic():
    # 两台节目耗时与概率增量完全一致，预算只够一台
    candidates = [
        _candidate("Z", "31 米", 30, 6.0),
        _candidate("A", "31 米", 30, 6.0),
    ]
    first = plan_shift(candidates, budget_minutes=45, default_startup_minutes=10)
    second = plan_shift(list(reversed(candidates)), budget_minutes=45, default_startup_minutes=10)
    assert first["items"][0]["sample_id"] == "A"
    assert first == second


def test_same_program_id_from_multiple_runs_treated_as_one_catalog_entry():
    candidates = [
        _candidate("HB-P01", "31 米", 20, 6.0, run_id="run-a"),
        _candidate("HB-P01", "31 米", 20, 6.0, run_id="run-b"),
    ]
    plan = plan_shift(candidates, budget_minutes=60, default_startup_minutes=10)
    # 纯算法不负责去重（服务层拦截），但两条都应可独立参与且结果确定
    assert len(plan["items"]) == 2


def test_rejects_non_positive_effort():
    with pytest.raises(ValueError):
        plan_shift([_candidate("A", "31 米", 0, 6.0)], 60, 10)


def test_reclaims_round_trip_probability_in_item_view():
    candidates = [_candidate("A", "31 米", 20, 6.0, margin=4.0)]
    plan = plan_shift(candidates, budget_minutes=60, default_startup_minutes=10)
    item = plan["items"][0]
    assert item["probability_gain"] == pytest.approx(round(probability_gain(6, 4), 6))
    assert item["margin_minutes"] == 4.0
    assert item["reclaim_minutes"] == 6.0
