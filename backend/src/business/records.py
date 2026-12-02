FEATURES = ("raw", "clear", "overlap", "spill", "reels")


def prepare(rows):
    grouped = [[row for row in rows if row["split"] == group] for group in ("训练","校准","留出","待处理")]
    if min(len(group) for group in grouped[:3]) < 15 or not grouped[3]:
        raise ValueError("需要各至少 15 个训练、校准和留出节目，以及待处理节目。")
    for row in rows:
        if not 0 <= row["overlap"] <= row["clear"] <= row["raw"] or not float(row["reels"]).is_integer():
            raise ValueError("须满足重复分钟 ≤ 可辨分钟 ≤ 原始分钟，录音盘数为整数。")
        known = row["split"] != "待处理"
        if known and (row["usable"] is None or row["usable"] > row["clear"]):
            raise ValueError("历史可归档分钟必填且不可超过可辨分钟。")
        if not known and row["usable"] is not None:
            raise ValueError("待处理节目应留空实测归档分钟。")
    return grouped


def matrix(rows):
    return [[row[key] for key in FEATURES] for row in rows]
