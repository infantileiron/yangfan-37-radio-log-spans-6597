# 海湾广播·老式短波监听节目充实度估算

分频段输出待补听档、估算可归档的分钟数和签发后的补听计划。

海湾广播档案组 · 9 人每日移交短波录音与纸本日志。旧节目从多盘短波监听录音拼接。编目员查看每段的清晰有效分钟、岔入和重叠量，人工估计最终有用内容是否满足馆藏编排。

- 节目时长和可辨时窗高度相关。
- 扫描日志缺段时仅凭原始时长会高估。
- 补录时间有限，剪藏员需要按频段汇总并标明缺额。

**上游** 每档节目接收可辨时长、一次重复段时长、旁台混入比例、录音盘数与历史验证的可归档分钟。

**下游** 分频段输出待补听档、估算可归档的分钟数和签发后的补听计划。

## 业务接口

| 模块 | 接口 |
|---|---|
| 监听日志样本 | `GET /api/datasets` 查询，`POST /api/datasets` 按内容哈希登记 CSV |
| 可归档分钟拟合 | `POST /api/runs` 提交异步计算，`GET /api/runs/{id}` 读取状态、结果和指标 |
| 节目充实度 | `GET /api/domain/broadcast-recapture/{run_id}` 提供下游结构化数据，`GET /api/runs/{id}/csv` 导出明细 |
| 频段补听单 | `POST /api/runs/{id}/review` 复核签发，`GET /api/runs/{id}/handoff.csv` 导出已签发项目 |
| 审计 | `GET /api/audit` 读取导入、计算、签发、退回记录 |

## 模型与输入

**弹性网回归与留出绝对残差缓冲**

只在训练录音标准化后用折内标准化的网格交叉验证拟合 ElasticNet。校准录音计算绝对残差的 90% 经验分位，独立留出评估 MAE 与预测区间覆盖。将保守可归档量裁到物理上限，低于门槛的缺额按频段汇总。

| CSV 字段 | 含义 | 格式 |
|---|---|---|
| `sample_id` | 记录编号 | text |
| `split` | 用途 | 训练 / 校准 / 留出 / 待处理 |
| `band` | 监听频段 | 31 米 / 41 米 / 49 米 |
| `raw` | 原始播放分钟 | 1–180 |
| `clear` | 可辨分钟 | 0–180 |
| `overlap` | 重复分钟 | 0–180 |
| `spill` | 旁台混入占比 | 0–1 |
| `reels` | 录音盘数 | 1–12 |
| `usable` | 实测归档分钟 | 0–180 · 可空 |

运行参数 `target` 默认 20，范围 5–75。保守分钟达到门槛方可成档，差额进入补听。

数据不足或输入口径不成立时，任务返回 `failed` 及诊断信息。演示使用固定种子；可用数据版本 SHA-256、运行参数与依赖版本复现。

## 启动

```bash
cp .env.example .env
docker compose up -d --build --wait
curl -fsS http://127.0.0.1:19526/healthz
```

API `http://127.0.0.1:19526`，OpenAPI 入口 `/docs`，数据库端口 `18026`（loopback）。
网关、FastAPI、计算 worker、PostgreSQL 16、Redis 均由 Compose 管理。SQLAlchemy 负责持久化，scikit-learn/NumPy 与 SciPy 用于计算。

默认演示账号的邮箱为 `analyst@demo.local`、`reviewer@demo.local` 和 `viewer@demo.local`，统一密码 `Yangfan-demo-2026`。

| 角色 | 权限 |
|---|---|
| 分析员 `analyst` | 导入 CSV、提交计算、读取结果与导出 |
| 复核员 `reviewer` | 检查业务结果、签发或退回复核 |
| 观察员 `viewer` | 读取数据、计算、交接与审计 |

```bash
curl -fsS http://127.0.0.1:19526/api/auth/login \
  -H 'Content-Type: application/json' \
  -d '{"email":"analyst@demo.local","password":"Yangfan-demo-2026"}'
```

携带返回的 `token`，以 `Authorization: Bearer <token>` 访问业务接口。

## 演示班次

种子数据 `海湾广播_broadcast-recapture_2026-11-29.csv` 的文件可从数据版本接口导出。

1. 08:10 录音员归档 海湾广播_broadcast-recapture_2026-11-29.csv。
2. 08:25 核对训练、校准和留出队列。
3. 08:35 设置每档至少 20 分钟。
4. 08:40 对比实际有效分钟和模型区间。
5. 08:48 核对一条达到成档门槛、一条需补听。
6. 09:10 按频段签发补听单给编校。

## 维护

- 在容器内重播 seed，执行 `docker compose exec -T backend python -m scripts.seed_demo`。同内容只登记一次。
- 本地开发可安装 `backend/requirements.txt`，进入 `backend/` 后为 API 与 worker 设置相同的数据库和 Redis 连接，再分别运行 `uvicorn src.main:app` 和 `python -m src.worker`。
- `backend/src/business` 存放数据生成、核心算法和业务交接，`models/routes/services` 管理存储、认证、任务和复核，`scripts/seed_demo.py` 与 `migrations` 负责初始化。
- `BACKEND_PORT`、`DB_PORT` 控制本机端口，`SEED_DEMO` 控制启动演示数据，`DB_PASSWORD` 和 `JWT_SECRET` 配置连接与签名。部署时使用独立签名密钥及数据库密码，并关闭演示数据。
- `Role`、`Stage`、`Decision` 位于 `src/constants/workflow.py`，用于 JWT、运行响应和复核接口。
- 停止本项目用 `docker compose down`，保留数据库与计算产物命名卷。

本项目采用 MIT 许可，详见 LICENSE。
