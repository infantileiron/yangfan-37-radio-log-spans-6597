"""补听班次排程核心算法。

编目员提交每档节目的补听耗时与预计补回分钟，系统借助原计算单的校准残差
缓冲（margin）把补回分钟换算为成档概率增量，再在班次工时内求解：

* 每个频段只扣一次开机时间；
* 同日每档节目只允许排进一个班次（占用信息在服务层剔除）；
* 目标是使全班预期新增成档数最大，并在并列时给出确定性结果。

本模块只做无副作用的纯计算，便于单测与复现。
"""
from math import erf, sqrt

_SQRT2 = sqrt(2.0)


def probability_gain(reclaim_minutes, margin):
    """预计补回分钟折算的成档概率增量。

    校准残差近似服从以 margin（绝对残差 90% 分位）为尺度的正态分布，
    补回 ``r`` 分钟把保守估计推过成档门槛的概率即 P(X <= r)。
    """
    if margin <= 0:
        raise ValueError("校准残差缓冲必须为正数，才能估算成档概率增量。")
    if reclaim_minutes <= 0:
        return 0.0
    return 0.5 * (1.0 + erf(reclaim_minutes / (margin * _SQRT2)))


def _band_plan(band, items, startup, budget):
    """单个频段内的 0-1 背包：预算为整数分钟，价值为概率增量。

    items 已按 sample_id 排序，状态保留字典序最小的选择，保证并列可复现。
    返回 (占用分钟, 概率增量和, 选中编号列表)；开机费在进入频段时计入。
    """
    capacity = budget - startup
    # state[分钟] = (概率增量, 选中编号列表)
    state = {0: (0.0, [])}
    for item in items:
        weight = item["effort_minutes"]
        if weight <= 0 or weight > capacity:
            continue
        snapshot = list(state.items())
        for used, (gain, chosen) in snapshot:
            target = used + weight
            if target > capacity:
                continue
            candidate_gain = gain + item["gain"]
            current = state.get(target)
            candidate_chosen = chosen + [item["sample_id"]]
            if current is None or candidate_gain > current[0] + 1e-12 or (
                abs(candidate_gain - current[0]) <= 1e-12 and candidate_chosen < current[1]
            ):
                state[target] = (candidate_gain, candidate_chosen)
    # 并列规则：概率增量最大 → 占用分钟更少 → 选中编号字典序更小
    best_used, (best_gain, best_chosen) = min(
        state.items(), key=lambda entry: (-entry[1][0], entry[0], entry[1][1])
    )
    if not best_chosen:
        return None
    return {
        "band": band,
        "startup_minutes": startup,
        "work_minutes": startup + best_used,
        "expected_gain": round(best_gain, 6),
        "sample_ids": best_chosen,
    }


def plan_shift(candidates, budget_minutes, default_startup_minutes):
    """在一次班次的工时内排出预期新增成档数最多的方案。

    candidates: 每档节目的候选项，字段包含
        sample_id / band / run_id / effort_minutes / reclaim_minutes /
        margin（来源计算单的校准残差缓冲）/ effort / startup_minutes（可覆盖默认开机时间）。
    返回带每个频段明细与全班汇总的字典；入参不会被修改。
    """
    if budget_minutes <= 0:
        raise ValueError("班次工时必须为正数。")
    if default_startup_minutes < 0:
        raise ValueError("开机时间不能为负数。")

    grouped: dict[str, list[dict]] = {}
    for raw in candidates:
        item = dict(raw)
        effort = int(item["effort_minutes"])
        if effort <= 0:
            raise ValueError(f"节目 {item['sample_id']} 的补听耗时必须为正数。")
        if effort != float(item["effort_minutes"]):
            raise ValueError(f"节目 {item['sample_id']} 的补听耗时需为整数分钟。")
        if item["reclaim_minutes"] <= 0:
            raise ValueError(f"节目 {item['sample_id']} 的预计补回分钟必须为正数。")
        item["effort_minutes"] = effort
        item["gain"] = probability_gain(item["reclaim_minutes"], item["margin"])
        grouped.setdefault(item["band"], []).append(item)

    feasible_bands = []
    infeasible = []
    for band, items in grouped.items():
        items.sort(key=lambda entry: entry["sample_id"])
        startup = int(items[0].get("startup_minutes", default_startup_minutes))
        if startup < 0:
            raise ValueError(f"频段 {band} 的开机时间不能为负数。")
        plan = _band_plan(band, items, startup, budget_minutes)
        if plan is None:
            reason = (
                "频段开机时间已达到班次工时。"
                if startup >= budget_minutes
                else "工时或开机时间不足，整档无法排入本班。"
            )
            infeasible.append((band, items, reason))
        else:
            feasible_bands.append((band, items, startup, plan))

    # 频段间背包：每个频段至多进入一次，进入即扣一次开机时间。
    # dp[分钟] = (预期增量, [频段名])；空组合始终保留。
    dp = {0: (0.0, [])}
    for band, items, startup, plan in feasible_bands:
        snapshot = list(dp.items())
        weight = plan["work_minutes"]
        for used, (gain, picked) in snapshot:
            target = used + weight
            if target > budget_minutes:
                continue
            candidate_gain = gain + plan["expected_gain"]
            candidate_picked = picked + [band]
            current = dp.get(target)
            if current is None or candidate_gain > current[0] + 1e-12 or (
                abs(candidate_gain - current[0]) <= 1e-12 and candidate_picked < current[1]
            ):
                dp[target] = (candidate_gain, candidate_picked)

    best_used, (best_gain, best_bands) = min(
        dp.items(), key=lambda entry: (-entry[1][0], entry[0], entry[1][1])
    )

    chosen_by_band = {band: plan for band, items, startup, plan in feasible_bands if band in best_bands}
    bands_view = []
    items_view = []
    skipped = [
        {"sample_id": item["sample_id"], "band": band, "run_id": item["run_id"], "reason": reason}
        for band, items, reason in infeasible
        for item in items
    ]
    for band, items, startup, plan in sorted(feasible_bands, key=lambda entry: entry[0]):
        if band not in chosen_by_band:
            for item in items:
                skipped.append({
                    "sample_id": item["sample_id"], "band": band, "run_id": item["run_id"],
                    "reason": "该频段整体未进入最优班次组合。",
                })
            continue
        detail = chosen_by_band[band]
        bands_view.append({
            "band": band,
            "startup_minutes": detail["startup_minutes"],
            "work_minutes": detail["work_minutes"],
            "expected_gain": detail["expected_gain"],
            "sample_ids": detail["sample_ids"],
        })
        chosen = set(detail["sample_ids"])
        for item in items:
            if item["sample_id"] in chosen:
                items_view.append({
                    "sample_id": item["sample_id"],
                    "band": band,
                    "run_id": item["run_id"],
                    "effort_minutes": item["effort_minutes"],
                    "reclaim_minutes": item["reclaim_minutes"],
                    "margin_minutes": item["margin"],
                    "probability_gain": round(item["gain"], 6),
                })
            else:
                skipped.append({
                    "sample_id": item["sample_id"], "band": band, "run_id": item["run_id"],
                    "reason": "频段内背包优化未选中（工时让位给预期增量更高的节目）。",
                })

    return {
        "budget_minutes": budget_minutes,
        "work_minutes": best_used,
        "expected_new_archives": round(best_gain, 6),
        "bands": bands_view,
        "items": items_view,
        "skipped": skipped,
    }
