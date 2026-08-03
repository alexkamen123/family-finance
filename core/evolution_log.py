"""自进化指标留痕：每轮自动化流程结尾 append 一行指标到 CSV（长表）。

表头固定 7 列：ts,project,run_id,metric_name,metric_value,param_version,note
- ts            ISO8601 UTC 秒级时间戳（带 Z）
- project       项目名（本 repo 恒为 family-finance），跨 repo 区分
- run_id        单轮任务标识；留空自动用 ts 填充（同轮多指标传同一 run_id 归组）
- metric_name   指标名（如 recon_gap / net_worth / cls_hit_rate）
- metric_value  指标值（数值或字符串原样写入，逗号/引号/换行自动 CSV 转义）
- param_version 参数/口径版本，把指标归因到某次配置
- note          自由备注

幂等表头、追加安全、自动建父目录。与 core/evolution_log.js 同签名同序列化。
"""
import csv, os, io
from datetime import datetime, timezone

HEADER = ["ts", "project", "run_id", "metric_name",
          "metric_value", "param_version", "note"]


def log_evolution(csv_path, project, metric_name, metric_value,
                  param_version="", run_id="", note=""):
    """Append one metric row to the evolution CSV. Idempotent header, append-safe."""
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    run_id = run_id or ts
    new = not os.path.exists(csv_path) or os.path.getsize(csv_path) == 0
    d = os.path.dirname(csv_path)
    if d:
        os.makedirs(d, exist_ok=True)
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    if new:
        w.writerow(HEADER)
    w.writerow([ts, project, run_id, metric_name,
                metric_value, param_version, note])
    with open(csv_path, "a", encoding="utf-8", newline="") as f:
        f.write(buf.getvalue())
        f.flush()
    return run_id


# 本 repo 约定的 CSV 落点（data/ 已 gitignore，指标日志随业务镜像不入版控）
def default_log_path():
    from pathlib import Path
    return str(Path(__file__).parent.parent / "data" / "evolution_log.csv")


PROJECT = "family-finance"
