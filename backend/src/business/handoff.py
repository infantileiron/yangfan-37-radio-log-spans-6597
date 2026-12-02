from collections import defaultdict
from math import ceil, floor


def compile_rows(rows, predictions, margin, target):
    output = []
    for row, value in zip(rows, predictions):
        conservative = floor(max(0.0, float(value)-margin)*10)/10
        missing = ceil(max(0, target-conservative)*10)/10
        output.append(dict(sample_id=row["sample_id"],band=row["band"],estimated=round(float(value),2),
                           floor=conservative,missing=missing,decision="补听" if missing else "可成档"))
    return sorted(output,key=lambda row:(-row["missing"],row["sample_id"]))


def project_handoff(result, approved):
    groups = defaultdict(lambda: dict(missing_minutes=0,estimated_minutes=0,replay=[],approved_replay=[]))
    for row in result["rows"]:
        group = groups[row["band"]]
        group["estimated_minutes"] = round(group["estimated_minutes"] + row["estimated"],2)
        group["missing_minutes"] = round(group["missing_minutes"] + row["missing"],1)
        if row["missing"]:
            group["replay"].append(row["sample_id"])
            if row["sample_id"] in approved:
                group["approved_replay"].append(row["sample_id"])
    return {"rows":result["rows"], "frequency_bands":dict(groups)}
