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
| 补听班次排程 | `POST /api/shifts` 按工时提交班次，`GET /api/shifts`、`GET /api/shifts/{id}` 回读概率增量与工时 |
| 审计 | `GET /api/audit` 读取导入、计算、签发、退回、排程记录 |

## 补听班次排程

同一节目编号可能出现在多张计算单里。编目员对每档待补听节目填报**补听耗时**与**预计补回分钟**，系统用原计算单的校准绝对残差缓冲（90% 经验分位 `margin`）把补回分钟换算为成档概率增量：把残差近似为以 `margin` 为尺度的正态分布，补回 `r` 分钟使保守估计越过成档门槛的概率即 `Φ(r / margin)`。

排程在一次班次的工时（`budget_minutes`）内做两层 0-1 背包，使全班**预期新增成档数**最大：

- 频段内：在「开机时间 + 各档补听耗时」预算内挑选概率增量之和最大的节目组合；
- 频段间：每个用到的频段只扣一次开机时间，每个频段至多进入一次；
- 并列时按占用工时更少、节目编号字典序更小确定唯一结果，保证可复现。

并发与占位规则：

- **同日每档只排一班**：`shift_items` 对 `(shift_date, sample_id)` 建唯一约束，跨计算单的同编号节目也只占一个名额；
- 同日提交经 PostgreSQL 事务级咨询锁串行化，先生效的班次先占位，**后生效的班次按剩余节目重排**，撞档节目进入响应的 `skipped` 清单而非报错；
- 客户端以 `idempotency_key` 重试，同一请求重放返回既有班次、不重复占位；
- 回读接口逐档给出 `probability_gain`、`margin_minutes`，并在 `bands[].work_minutes` 与全班 `work_minutes` 中核对所占工时（各频段开机费 + 补听耗时）。

`POST /api/shifts` 由分析员提交，观察员与复核员可读取；请求体含 `shift_date`、`budget_minutes`、`startup_minutes`（默认 10）、`idempotency_key`、`note` 与每档节目的 `run_id / sample_id / effort_minutes / reclaim_minutes`。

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
| 分析员 `analyst` | 导入 CSV、提交计算、读取结果与导出、提交补听班次排程 |
| 复核员 `reviewer` | 检查业务结果、签发或退回复核、读取补听班次 |
| 观察员 `viewer` | 读取数据、计算、交接、补听班次与审计 |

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
7. 09:30 编目员填报各档补听耗时与预计补回分钟，在班次工时内排出预期新增成档最多的一班。

## 维护

- 在容器内重播 seed，执行 `docker compose exec -T backend python -m scripts.seed_demo`。同内容只登记一次。
- 本地开发可安装 `backend/requirements.txt`，进入 `backend/` 后为 API 与 worker 设置相同的数据库和 Redis 连接，再分别运行 `uvicorn src.main:app` 和 `python -m src.worker`。
- 纯逻辑测试用 `python -m pytest tests/`（无需 Docker，使用临时 SQLite）；`business/scheduling.py` 为无副作用的排程算法，`services/shifts.py` 负责占用、撞档重排与幂等。
- `backend/src/business` 存放数据生成、核心算法和业务交接，`models/routes/services` 管理存储、认证、任务和复核，`scripts/seed_demo.py` 与 `migrations` 负责初始化。
- `BACKEND_PORT`、`DB_PORT` 控制本机端口，`SEED_DEMO` 控制启动演示数据，`DB_PASSWORD` 和 `JWT_SECRET` 配置连接与签名。部署时使用独立签名密钥及数据库密码，并关闭演示数据。
- `Role`、`Stage`、`Decision` 位于 `src/constants/workflow.py`，用于 JWT、运行响应和复核接口。
- 停止本项目用 `docker compose down`，保留数据库与计算产物命名卷。

本项目采用 MIT 许可，详见 LICENSE。
