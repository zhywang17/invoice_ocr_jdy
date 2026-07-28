# 简道云发票识别 API

部署在阿里云 ECS 上的发票识别服务：用户在简道云表单上传发票（PDF/图片）提交后，本服务自动识别发票关键字段（发票类别、发票号码、开票日期、购买方/销售方、金额、税率、税额、价税合计、项目明细等），并把结果**写回同一条简道云数据**（明细逐行写入子表单）。

- 需求与方案：[PRD.md](PRD.md)
- 开发/维护指引：[AGENTS.md](AGENTS.md)

## 工作原理

```
简道云表单提交(含发票附件)
  → 数据推送 Webhook(data_create, 附件带15天有效临时URL)
  → 本服务秒回200, 异步识别:
      PDF文本层直取(免费,主路径) / XML解析 / PaddleOCR自部署(图片兜底)
  → 字段提取(坐标版式重建) + 勾稽校验(金额+税额≈价税合计)
  → 简道云 OpenAPI 回写主表字段+明细子表单+识别状态
```

三容器 Docker Compose 部署：`app`（FastAPI+Worker）+ `ocr`（PaddleOCR，CPU）+ `caddy`（自动 HTTPS）。

识别引擎说明：数电票/电子发票 PDF 带文本层，直接按文字坐标重建版式提取，**零成本、准确率≈100%**；图片和扫描件走自部署 PaddleOCR，也是零按次成本。

---

## 部署前准备（约 15 分钟）

### 1. 简道云侧

**a. 确认版本为标准版及以上**（免费版没有 API Key 和数据推送功能，方案不成立）。

**b. 在目标表单中创建以下字段**（字段名可自定义，控件类型必须一致）：

| 字段 | 控件类型 | 备注 |
|---|---|---|
| 发票文件 | 附件 | 用户上传入口 |
| 识别状态 | 下拉框 | 选项：待识别/识别中/识别成功/识别异常/识别失败/不支持的格式；**默认值：待识别** |
| 识别备注 | 多行文本 | |
| 发票类别 | 单行文本 | |
| 发票号码 | 单行文本 | |
| 发票代码 | 单行文本 | 数电票无代码，老发票用 |
| 开票日期 | 日期时间 | |
| 购买方名称 | 单行文本 | |
| 销售方名称 | 单行文本 | |
| 金额合计 | 数字 | 2 位小数 |
| 税率 | 单行文本 | 多税率时留空、备注提示线下报销 |
| 税额合计 | 数字 | 2 位小数 |
| 价税合计 | 数字 | 2 位小数 |
| 价税合计(大写) | 单行文本 | 可选 |
| 项目明细 | 子表单 | 子字段见下 |

子表单「项目明细」内字段：项目名称(单行文本)、规格型号(单行文本)、单位(单行文本)、数量(数字)、单价(数字)、金额(数字)、税率(单行文本)、税额(数字)。

**c. 创建 API Key**：开放平台 >> 密钥管理 >> 创建 API Key >> 进入详情页：

- 应用授权范围：选「部分应用」>> 添加目标应用
- 接口授权范围：至少勾选**数据接口**、**文件接口**
- IP 白名单：填 ECS 弹性公网 IP（强烈建议；注意设置白名单后插件不可调用此 Key）

**d. 查询 widget ID**：开放平台 >> 开发者后台 >> 开发文档 >> 参数说明，选择应用和表单，逐个字段复制 `字段 ID`（形如 `_widget_1615777739654`），同时记下 `应用 ID`（app_id）和`表单 ID`（entry_id）。

### 2. ECS 侧

- 规格建议 2C4G 起（OCR 容器需要约 2GB 内存；纯 PDF 场景 1C2G 也能跑）
- 安全组放行 **80 / 443**（22 按需）
- 域名 DNS A 记录指向 ECS 弹性公网 IP（Caddy 自动签 HTTPS 证书需要）

---

## 一键部署

```bash
# 1. 上传代码到 ECS（git clone 或 scp），进入目录
cd 发票识别api

# 2. 首次运行：自动装 Docker，生成 .env / field_map.json 模板后退出
./deploy.sh

# 3. 编辑 .env（必填项见下方配置表）
vi .env
# 生成随机串: openssl rand -hex 16

# 4. 编辑 field_map.json，把占位 widget ID 换成 1.d 查到的真实 ID
vi field_map.json

# 5. 再次运行，构建并启动（首次构建 OCR 镜像约 10~20 分钟）
./deploy.sh
```

## 方案 B：宿主机反代（80/443 已被 Apache/Nginx 占用时）

1. `.env` 中设置 `PROXY_MODE=external`，然后正常跑 `./deploy.sh`（只启动 app/ocr）
2. 在现有 Web 服务中反代发票域名到 app 容器（app 已映射到 127.0.0.1:8000）：

**宝塔面板**：网站 >> 添加站点（填发票域名，纯静态）>> 站点设置 >> SSL 申请 Let's Encrypt >> 反向代理 >> 目标 URL `http://127.0.0.1:8000` >> 保存。

**手写 Apache**（`/etc/httpd/conf.d/invoice-api.conf`）：

```apache
<VirtualHost *:443>
    ServerName 你的域名
    SSLEngine on
    SSLCertificateFile /etc/letsencrypt/live/你的域名/fullchain.pem
    SSLCertificateKeyFile /etc/letsencrypt/live/你的域名/privkey.pem
    ProxyPreserveHost On
    ProxyPass / http://127.0.0.1:8000/
    ProxyPassReverse / http://127.0.0.1:8000/
</VirtualHost>
```

没有证书先申请：`dnf install -y certbot python3-certbot-apache && certbot --apache -d 你的域名`。
改完 `apachectl configtest && systemctl reload httpd`。

3. 验证 `curl https://你的域名/healthz` 返回 `{"status":"ok",...}` 后，按正常流程配简道云数据推送。

## 简道云数据推送配置（部署完成后）

1. 表单设置 >> 扩展功能 >> 数据推送 >> 新建数据推送，服务器类型选「自定义服务器」
2. 服务器地址：`https://<DOMAIN>/webhook/jdy/<WEBHOOK_SECRET_PATH>`
3. 推送事件：**只勾选「有新数据提交时」**（勾修改会浪费请求，服务侧也有防循环）
4. 点「服务器连接测试」，成功后保存

## 验证

1. 在表单提交一张数电票 PDF
2. 识别状态：待识别 → 识别中 → **识别成功**（通常 2~5 秒）
3. 检查主表字段和子表明细是否填好
4. 异常排查：`docker compose logs -f app`，或在 ECS 上执行
   `curl -H "X-Admin-Token: <ADMIN_TOKEN>" https://<DOMAIN>/tasks`

---

## 配置项（.env）

| 变量 | 必填 | 说明 |
|---|---|---|
| `JDY_API_KEY` | ✅ | 简道云 API Key |
| `JDY_APP_ID` / `JDY_ENTRY_ID` | ✅ | 应用 ID / 表单 ID（参数说明页可查） |
| `WEBHOOK_SECRET_PATH` | ✅ | Webhook 路径随机串，`openssl rand -hex 16` 生成 |
| `DOMAIN` | ✅ | 部署域名（Caddy 自动签证书） |
| `ADMIN_TOKEN` | ✅ | 管理接口令牌（/tasks 查询、手动重推） |
| `OCR_ENGINE` | | `auto`(默认) PDF文本层优先,OCR兜底 / `pdf_text` 仅文本层 / `paddle` 强制OCR |
| `PADDLE_OCR_URL` | | compose 内固定 `http://ocr:8080` |
| `KEEP_FILES` | | `true` 保留已处理发票文件（调试用），默认 `false` 处理完即删 |
| `LOG_LEVEL` | | 默认 `INFO` |
| `WORKER_CONCURRENCY` | | 并发识别任务数，默认 `2` |
| `DOWNLOAD_TIMEOUT` / `OCR_TIMEOUT` / `JDY_TIMEOUT` | | 各类超时（秒），默认 30/60/10 |

字段映射（`field_map.json`）：语义名 → widget ID，见 [field_map.example.json](field_map.example.json) 中的注释。改字段只动这个文件，无需改代码。

## 排障手册

| 现象 | 排查 |
|---|---|
| 数据推送「服务器连接测试」失败 | ① ECS 安全组是否放行 443；② 域名 DNS 是否生效（`curl -v https://域名/healthz`）；③ 路径串是否与 .env 的 `WEBHOOK_SECRET_PATH` 一致（不一致返回 404） |
| 构建时拉镜像超时 `registry-1.docker.io ... Timeout` | 国内 ECS 访问 Docker Hub 受限。deploy.sh 已自动配置国内加速节点（`/etc/docker/daemon.json`）；仍失败则换节点或配置 ACR 个人加速器后重跑。OCR 基础镜像默认走百度仓库不受影响 |
| caddy 起不来、`ss -tlnp` 显示 80/443 被 httpd/nginx 占用 | 服务器已有 Web 服务。若旧服务不用：`systemctl stop httpd && systemctl disable httpd` 后重启 compose；若要用：走「宿主机反代」方案（app 已映射 127.0.0.1:8000，Apache/Nginx 反代到它，不启 caddy，见 README 部署问答或问我） |
| 识别状态一直是「待识别」 | ① `docker compose logs app` 看是否收到推送；② 检查简道云「数据推送」里是否有失败记录（可点重推） |
| 状态「识别失败」，备注含"简道云API错误 code=17018" | API Key 错误或未启用，检查 .env 的 `JDY_API_KEY` |
| code=17052 | API Key 的 IP 白名单不含 ECS 弹性公网 IP（注意是公网出口 IP） |
| code=17053 / 17054 | API Key 授权范围未包含该应用 / 未勾选数据接口 |
| 状态「识别异常」 | 字段已回写但勾稽校验有差异（备注里有明细），人工核对即可，通常是票面本身特殊 |
| 状态「不支持的格式」 | 上传的是 OFD 或其他格式，转 PDF 后重新提交 |
| 图片识别超时/失败 | `docker compose logs ocr` 看模型是否加载完；ECS 内存 < 2G 时 OCR 容器可能 OOM，建议升级或 `OCR_ENGINE=pdf_text`（放弃图片识别） |
| 证书签发失败 | 80/443 必须放行且域名已指向本机；`docker compose logs caddy` 查看 ACME 错误 |
| 某条数据需要重新识别 | `curl -X POST -H "X-Admin-Token: <ADMIN_TOKEN>" https://<DOMAIN>/tasks/<data_id>/retry`（附件 URL 超过 15 天会过期，需让用户重新提交） |

## 运维命令

```bash
docker compose ps                 # 容器状态
docker compose logs -f app        # 识别日志（含 data_id 追踪）
docker compose logs -f ocr        # OCR 服务日志
docker compose restart app        # 重启（未完成任务自动恢复）
docker compose up -d --build app  # 改代码后重建
curl https://<域名>/healthz       # 健康检查
```

## 本地开发

```bash
python3.11 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env && cp field_map.example.json field_map.json   # 填测试配置
uvicorn --factory app.main:create_app --reload --port 8000
pytest -q                    # 运行测试（含真实样票回归，样票在 tests/samples/）
ruff check . && ruff format  # lint + 格式化
```

模拟推送调试：`python scripts/simulate_push.py http://127.0.0.1:8000 <secret> <文件URL> 发票.pdf`

## 隐私与安全

- 发票文件下载后仅在临时目录处理，处理完默认删除（`KEEP_FILES=false`）
- API Key 仅存于 ECS 的 `.env`，建议配置 IP 白名单；日志不打印票面敏感信息
- 对外仅暴露 443（Caddy）；OCR 容器无公网端口；Webhook 使用随机路径 + 结构校验
