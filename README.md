# 天象厅边缘亮度标定

营盘科学馆天象厅光学组的纯后端工作流。换投影灯后沿穹顶偏角逐点测亮度，拼缝附近曲率变化较大。全局多项式会牵动其他角度，边缘外推不稳定，暗区与读数误差也容易混淆。向拼缝调参程序交付可复用样条系数、测点误差以及边缘复测位置。

## 本机启动

```bash
cp .env.example .env
docker compose up -d --build --wait
curl --fail http://127.0.0.1:18253/healthz
curl --fail http://127.0.0.1:18253/api/workflow
```

直接访问 API 使用端口 19253，通过网关使用 18253，PostgreSQL 映射至 17753。所有对外端口绑定到回环地址。`/openapi.json` 提供请求与响应结构。Redis、PostgreSQL、API、后台作业和 Nginx 网关各自带健康检查。

首次启动会按 `SEED_DEMO=true` 准备 `dome-ring-b-cal-08.csv` 的合成观测及三种角色。可在容器里执行 `docker compose exec -T backend python -m scripts.seed_demo` 重跑装载。密码 `Local-dome-2026!` 仅供本地演示。非演示部署应设置独立的 `JWT_SECRET` 和 `POSTGRES_PASSWORD`，禁用 `SEED_DEMO`，并按部署环境配置 TLS。手工清理使用 `docker compose down`。只有明确要清除本地数据时才加 `-v`。

| 用户 | 角色权限 |
|---|---|
| analyst | 导入观测、提交计算、浏览并下载已发布产物 |
| reviewer | 审核门槛、记录最终结论、读取审计、下载已发布产物 |
| reader | 查看观测、运行摘要和已发布产物 |

## 按班次交接

1. 分析员在 08:30 从 `POST /api/auth/login` 获得令牌。
2. 值班员通过 `GET /api/dome-luminance-reads` 定位 `dome-ring-b-cal-08.csv`。自有批次通过 `POST /api/dome-luminance-reads` 以名称和 JSON 行导入。CSV 文件通过 `POST /api/dome-luminance-reads/csv?name=<文件名>` 上传，请求类型为 `text/csv`。
3. 通过 `POST /api/runs` 提交 `dataset_id` 及可选 `parameters`。重复请求复用 `Idempotency-Key`。
4. 运行从 `queued` 进入 `running`，最终保存 `succeeded` 或 `failed`。使用 `GET /api/runs/{id}` 获取结果。通过 `GET /api/runs/{id}/triage` 分页取得待复核项。
5. 审核员检查 三次 B 样条基展开 指标 `holdout_mae_cd_m2`。门槛为 ≤ 4.5，低质量输出只能拒绝。
6. 审核员向 `PUT /api/runs/{id}/review` 写入 `approve` 或 `reject` 及说明。
7. 下游从 `GET /api/runs/{id}/release` 取带输入 SHA-256 的发布清单，并从同前缀的 `release.csv` 获取观测级或特征级交付。

登录请求样例

```bash
curl --fail http://127.0.0.1:18253/api/auth/login \
  -H 'Content-Type: application/json' \
  -d '{"username":"analyst","password":"Local-dome-2026!"}'
```

后续请求需提供 `Authorization: Bearer <access_token>`。读接口使用 `limit`、`offset` 分页。数据名称在同一工程内唯一，重复上传相同内容返回同一批次 ID。

## 下游接口

批准后可从 `GET /api/runs/{id}/release/feature-vector` 获取可选列特征投影。下游可按 `mode=all|routine|review` 筛选，并以 `limit` 和 `offset` 分页。每次分页都返回发布批次 SHA-256。

## 整场曝光预算

按角段给整场演出设曝光上限。片段匀速扫完自己的角度范围，其曝光（`cd*s/m^2`）为区间内样条均值乘以播放时长，即 `(1/(b-a))·∫L(θ)dθ · T`。

- 审核员用 `POST /api/exposure/curves` 把已批准作业的样条固化为一个曲线版本；同一作业重复提交返回同一版本，最新版本即"当前曲线"。
- 用 `PUT /api/exposure/segments/{id}` 定义角段（`start_deg`、`end_deg`、`cap_exposure_cd_s_m2`），用 `POST /api/exposure/clips` 录入片段（所属角段、角度范围、`original_duration_s`、`floor_duration_s`），片段范围必须落在角段内。
- 分析员用 `POST /api/exposure/claims` 领用片段（`count` 与可选 `segment_id`，须带 `Idempotency-Key`）。领取时冻结当前曲线与核发时长，按"原曲线 × 核发时长"占额；实播不得超过核发时长。
- 播放后用 `POST /api/exposure/receipts` 按 `clip_no` 回执 `actual_duration_s`，按实播时长结算；乱序回执照收，同一片段重复回执不重复占额。
- 换版或结算后，待领片段以**当前曲线**按各角段统一比例缩短 `original_duration_s`，在满足上限的前提下尽量少缩；任一片段缩到低于 `floor_duration_s` 即停止领取（`GET /api/exposure/budget` 返回 `halted` 与原因）。
- `GET /api/exposure/clips/{clip_no}` 按片段号回读核发曲线与时长；`GET /api/exposure/budget` 返回各角段余额、比例和待领片段计划。
- 领用写操作在事务内共用同一把咨询锁，并发领取共享余额；重复 `Idempotency-Key` 不重复占额。

## 观测与算法

每行均需提供批次内唯一的 `id`。范围、参数默认值和错误由 `/api/workflow` 与 API 共同约束。

| 字段 | 输入范围 |
|---|---|
| `angle_deg` | 0–88 |
| `luminance_cd_m2` | 0–120 |
| `sector` | 0–3 |

调优字段为 `knots`。可查阅 `backend/src/domain/algorithm.py` 中的拟合、指标和导出字段。`fixture.py` 固定模拟数据随机种子，作业保存输入哈希及算法参数。演示数据用于验证代码和交接流程，门槛为该模拟团队的验收设置。

## 源码

- `backend/src/domain/` 定义观测、算法、复核门槛和样本。
- `backend/src/routes/`、`schemas/`、`services/`、`models/` 分别处理 HTTP、数据结构、业务和查询。
- `backend/src/worker.py` 执行后台任务。PostgreSQL 保存队列和领取租约，Redis 加速唤醒并执行请求配额。
- `backend/migrations/` 保存数据库约束。角色、作业状态及审核枚举同时见 `backend/src/enums.py`。

本地开发可在宿主机运行 Python 3.11。安装 `backend/requirements.txt` 并设置 `DATABASE_URL`、`REDIS_URL`、`JWT_SECRET` 后，在 `backend/` 执行 `uvicorn src.app:app` 及 `python -m src.worker`。也可以直接通过 Compose 验证完整工作流。

License: MIT
