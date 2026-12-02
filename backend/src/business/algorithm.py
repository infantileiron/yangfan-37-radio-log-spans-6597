from .forecast import fit
from .handoff import compile_rows


def analyze(rows, parameter):
    pending, predictions, margin, scores = fit(rows)
    output = compile_rows(pending,predictions,margin,parameter)
    return {"rows":output,"summary":f"已生成 {len(output)} 档广播剪藏判断。",
            "metrics":[dict(label=k,value=round(v,5)) for k,v in scores.items()],
            "notes":["缓冲在独立校准记录上计算。","缺额用于分配重听和剪校时间。"]}
