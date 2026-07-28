# AGENTS.md — 项目协作指引（人类与 AI 代理共用）

> 本文件告诉维护者（包括 AI 编码代理）：这个项目是什么、如何运行、改代码时必须遵守的约束。

## 1. 项目一句话

部署在阿里云 ECS 上的 FastAPI 服务：接收简道云「数据推送」Webhook → 下载发票附件（PDF/图片）→ 提取发票字段（PDF 文本层直取为主，自部署 PaddleOCR 兜底）→ 通过简道云 Open API 回写同一条数据（主表字段 + 明细子表单 + 识别状态）。

需求全貌见 [PRD.md](PRD.md)，部署步骤见 [README.md](README.md)。

## 2. 技术栈

- Python 3.11+，FastAPI + uvicorn（`--factory app.main:create_app` 模式）
- PyMuPDF（PDF 文字坐标提取 + 扫描件渲染）、pydantic v2、httpx（异步 HTTP）、SQLite（标准库 `sqlite3` + 线程锁，不引入 ORM）
- PaddleOCR（独立容器 `ocr/`，HTTP 调用，CPU 推理）
- Docker Compose 三服务：`app` / `ocr` / `caddy`
- 测试：pytest + pytest-asyncio + respx（mock 简道云 API）；ruff 做 lint+format（配置 `ruff.toml`）

## 3. 目录结构（规划）

```
├── PRD.md / AGENTS.md / README.md
├── docker-compose.yml        # app + ocr + caddy
├── Dockerfile                # app 镜像
├── Caddyfile
├── deploy.sh                 # ECS 一键部署
├── ruff.toml
├── pytest.ini
├── .env.example              # 所有配置项模板（.env 不入库）
├── field_map.example.json    # 简道云字段 widget ID 映射模板
├── app/
│   ├── main.py               # FastAPI 工厂 create_app(settings, start_worker)
│   ├── config.py             # pydantic-settings 读取 .env + field_map.json
│   ├── webhook.py            # POST /webhook/jdy/{secret_path}
│   ├── worker.py             # 内存队列 + 异步 Worker + 重试(1s/4s/16s)
│   ├── store.py              # SQLite 任务表（崩溃恢复、幂等）
│   ├── jdy_client.py         # 简道云 OpenAPI 封装 + 回写报文组装
│   ├── extractor.py          # 字段锚点规则 + 坐标切列 + 勾稽校验（引擎无关）
│   ├── models.py             # InvoiceData / InvoiceItem / 状态常量 / 异常
│   └── engines/
│       ├── base.py           # EngineResult(视觉行)/cluster_words/detect_file_type
│       ├── xml_invoice.py    # 数电票 XML（别名容错，合成视觉行）
│       ├── pdf_text.py       # PDF 文本层（主引擎）
│       └── paddle_ocr.py     # 调用 ocr 容器（兜底引擎）
├── ocr/
│   ├── Dockerfile            # paddlepaddle:3.0.0 + paddleocr 3.x
│   └── ocr_server.py         # POST /ocr → [{text,score,box}]，兼容 2.x/3.x 返回结构
├── tests/
│   ├── samples/              # 真实样票（.gitignore 不入库，缺失时回归测试自动跳过）
│   ├── test_extractor.py     # 合成视觉行单测
│   ├── test_samples_regression.py  # 真实样票回归
│   ├── test_jdy_client.py    # 报文结构契约测试（respx mock）
│   ├── test_webhook.py       # 鉴权/防循环/幂等/管理接口
│   └── test_engines.py       # 文件魔数探测 + XML 引擎
└── scripts/
    ├── dump_pdf_text.py      # 打印 PDF 视觉行+提取结果（调规则用）
    └── simulate_push.py      # 模拟简道云数据推送
```

## 4. 常用命令

```bash
# 本地开发（不依赖 Docker，OCR 容器可选）
python3.11 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
uvicorn --factory app.main:create_app --reload --port 8000

# 测试 / 静态检查
pytest -q
ruff check . && ruff format --check .

# 调提取规则（打印视觉行+提取结果）
.venv/bin/python scripts/dump_pdf_text.py tests/samples/某发票.pdf

# 完整环境（含 OCR、Caddy）
docker compose up -d --build
docker compose logs -f app
```

## 5. 必须遵守的核心约束（改了会出生产事故）

1. **Webhook 必须秒回 200**：接收端只做 鉴权 → 幂等检查 → 落库入队，识别一律在异步 Worker。简道云推送失败累积 100 条会自动关闭推送功能。
2. **防循环**：只处理 `op == "data_create"`；且仅当该条数据「识别状态 ∈ {空, 待识别}」才处理。服务自身回写产生的 `data_update` 绝不能再次触发识别。
3. **幂等**：同一 `data_id + 附件标识` 只处理一次；重复推送直接返回成功不再入队。
4. **子表单整体写入**：简道云 v5 接口语义——修改数据时子表单必须整体提交，未带原行 `_id` 的行会被替换。重识别时先读原数据再整体覆盖，禁止增量提交子表单。
5. **字段不写死**：所有简道云字段的 widget ID 只来自 `field_map.json`；新增/调整字段只改映射文件，不改代码。
6. **密钥不出服务端**：`JDY_API_KEY` 仅在 `.env`，禁止写入日志、错误消息、回写内容；日志中发票号码等敏感信息按需脱敏。
7. **引擎可插拔**：新引擎实现 `engines/base.py` 接口并在 `OCR_ENGINE` 注册；字段提取/校验逻辑（`extractor.py`）对引擎输出保持中立，不为某个引擎写特例。

## 6. 简道云 API 速查（已核实，2026-07）

- 鉴权头：`Authorization: Bearer {API_KEY}`；全站 HTTPS + JSON（文件上传除外，form-data）
- 回写：`POST https://api.jiandaoyun.com/api/v5/app/entry/data/update`
  - body：`{"app_id","entry_id","data_id","data": {"_widget_xx": {"value": ...}}}`
  - 日期时间字段 value 为 ISO8601 字符串（如 `2026-07-27T00:00:00.000Z`）；数字为 number；下拉框为选项字符串
- 数据推送载荷：`{"op": "data_create|...", "opTime": <ms>, "data": {...}}`；附件/图片字段为数组，元素含 `url`（**15 天有效**，收到后立即下载）
- 推送的提交/修改时间为 UTC 时间戳字符串，注意时区换算
- 频率：全局 50 rps，单接口 20 rps；遇 `8303/8304/429` 等待 1s 重试
- 常见错误码：8301 签名校验失败 / 17018 Key 无效 / 17052 不在 IP 白名单 / 17053 不在应用授权范围 / 17054 不在接口授权范围
- 官方示例库：github.com/jiandaoyun/api-demo

## 7. 测试策略

- 单元测试：提取规则与勾稽校验用**固定文本 fixture**（从脱敏样票导出的 .txt），不依赖 OCR
- 契约测试：`jdy_client` 用 respx mock 简道云 API，断言请求体结构（尤其子表单整体写入格式）
- 集成测试：`tests/samples/` 真实样票端到端（本地手动跑，CI 跳过——样票不入库）
- 每个 bug 修复必须附带复现用例

## 8. 提交规范

- 分支：`main` 保持稳定，功能分支 `feat/*`、修复 `fix/*`
- Commit：中文简述 + 类型前缀（feat/fix/docs/chore/test），如 `feat: 支持数电票XML解析`
- 合并前：`pytest` 全绿 + `ruff` 无告警 + 涉及回写结构的改动必须人工核对 PRD §6/§8

## 9. 已知坑位清单

| 坑 | 应对 |
|---|---|
| 简道云推送失败 100 条自动关闭推送 | 秒回 200 + 异步处理 + 监控告警 |
| 参数说明页子表单子字段 ID 显示为「父ID.子ID」复合形式，但数据 API 只用子 ID；填错会被**静默丢弃**（主表正常、子表单为空） | field_map.json 子字段只填点号后那段；`FieldMap` 已做自动剥离容错，契约测试覆盖 |
| 附件临时 URL 15 天过期 | 收到推送立即下载，失败即重试，不隔夜 |
| 子表单不传行 ID 会被整体替换 | 见约束 4 |
| **数电票 PDF 文本流「标签/值分离」**（先输出全部标签、后输出值，同行不同块） | 必须按文字 y 坐标聚类成视觉行再锚点匹配，禁止对原始文本流做行内正则 |
| **数电票明细表无内框线**，`find_tables()` 会把整票压成一格 | 用表头碎片 x 坐标做列锚点切列（`_find_header`/`_extract_items`） |
| 表头单元格是单字碎片（「单 位」「税 额」），「税率/征收率」是整体碎片 | 表头组装用「别名前缀累计」算法，别用等宽切分 |
| 竖排「购买方信息」是逐字独立碎片，会粘进同一视觉行 | 购买方/销售方按碎片边界取值（`_extract_parties`），正则只做兜底 |
| 部分 PDF 含 Kangxi 部首字（如「⼦」U+2F50 ≠「子」） | 锚点匹配前一律 NFKC 归一化（`_norm`）；**存库值不做 NFKC**（`_clean`），保留全角括号原貌 |
| 数电票项目名称跨行、含 `*简称*` 前缀、红字负数金额（`-¥100.00`） | 续行并入上一条；金额正则兼容 `-¥`/`¥-`，均有测试覆盖 |
| 扫描 PDF 无文本层 | pdf_text 引擎须返回"无文本层"信号而非空结果，触发 OCR 兜底 |
| PaddleOCR CPU 首次推理慢（模型加载） | ocr 容器启动预热；app 侧 OCR 超时 60s |
| paddleocr 与 paddlex 版本不兼容（`PaddlePredictorOption.__init__() takes 1 positional argument but 2 were given`） | ocr/Dockerfile 已锁 `paddleocr==3.0.0 paddlex==3.0.0` 配套版本；升级时必须两个一起升并验证启动 |
| `.env`、样票、SQLite 数据入库泄漏 | .gitignore 已配置，新增敏感文件先加 ignore |
