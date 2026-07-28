#!/usr/bin/env bash
# 发票识别 API 一键部署脚本（阿里云 ECS：Alibaba Cloud Linux 3 / Ubuntu 20.04+）
# 用法：git clone 后进入目录执行 ./deploy.sh，按提示补齐 .env / field_map.json 后重跑
set -euo pipefail
cd "$(dirname "$0")"

info() { echo -e "\033[32m[INFO]\033[0m $*"; }
err()  { echo -e "\033[31m[ERROR]\033[0m $*" >&2; }

SUDO=""
[ "$(id -u)" -ne 0 ] && SUDO="sudo"

# ---------- 1. 安装 Docker ----------
install_docker() {
  . /etc/os-release
  case "$ID" in
    alinux|alibaba*)
      # Alibaba Cloud Linux：get.docker.com 脚本不支持，走 dnf + 阿里云 docker-ce 源
      local centos_ver=8
      case "${VERSION_ID:-}" in
        2*) centos_ver=7 ;;
        3*) centos_ver=8 ;;
      esac
      info "检测到 Alibaba Cloud Linux ${VERSION_ID:-?}，使用阿里云 docker-ce 源（CentOS ${centos_ver} 兼容）..."
      $SUDO dnf -y install dnf-plugins-core || $SUDO yum -y install yum-utils
      $SUDO dnf config-manager --add-repo https://mirrors.aliyun.com/docker-ce/linux/centos/docker-ce.repo ||
        $SUDO yum-config-manager --add-repo https://mirrors.aliyun.com/docker-ce/linux/centos/docker-ce.repo
      $SUDO sed -i "s|\$releasever|${centos_ver}|g" /etc/yum.repos.d/docker-ce.repo
      $SUDO dnf -y install --exclude docker-ce-rootless-extras docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin ||
        $SUDO yum -y install --exclude docker-ce-rootless-extras docker-ce docker-ce-cli containerd.io docker-compose-plugin
      ;;
    centos|rhel|rocky|almalinux)
      info "检测到 ${ID}，使用阿里云 docker-ce 源..."
      $SUDO dnf -y install dnf-plugins-core || $SUDO yum -y install yum-utils
      $SUDO dnf config-manager --add-repo https://mirrors.aliyun.com/docker-ce/linux/centos/docker-ce.repo ||
        $SUDO yum-config-manager --add-repo https://mirrors.aliyun.com/docker-ce/linux/centos/docker-ce.repo
      $SUDO dnf -y install --exclude docker-ce-rootless-extras docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin ||
        $SUDO yum -y install --exclude docker-ce-rootless-extras docker-ce docker-ce-cli containerd.io docker-compose-plugin
      ;;
    *)
      info "使用官方一键脚本安装 Docker（阿里云镜像源）..."
      curl -fsSL https://get.docker.com | $SUDO bash -s docker --mirror Aliyun
      ;;
  esac
  $SUDO systemctl enable --now docker
}

if ! command -v docker >/dev/null 2>&1; then
  install_docker
fi
if ! docker compose version >/dev/null 2>&1; then
  err "未检测到 docker compose 插件，请升级 Docker 后重试（https://docs.docker.com/compose/install/）"
  exit 1
fi

# ---------- 2. 配置文件 ----------
if [ ! -f .env ]; then
  cp .env.example .env
  err "已生成 .env 模板。请编辑填写以下必填项后重新运行本脚本：
  JDY_API_KEY / JDY_APP_ID / JDY_ENTRY_ID  （开放平台 >> 密钥管理 / 参数说明）
  DOMAIN                                   （指向本 ECS 公网 IP 的域名）
  WEBHOOK_SECRET_PATH                      （随机长字符串，可用 openssl rand -hex 16 生成）
  ADMIN_TOKEN                              （管理接口令牌）"
  exit 1
fi
if [ ! -f field_map.json ]; then
  cp field_map.example.json field_map.json
  err "已生成 field_map.json 模板。请按表单实际字段 widget ID 修改后重新运行本脚本
  （widget ID 查询：开放平台 >> 开发文档 >> 参数说明，选择应用和表单）"
  exit 1
fi

# ---------- 3. 必填校验 ----------
set -a; . ./.env; set +a
: "${JDY_API_KEY:?请在 .env 中配置 JDY_API_KEY}"
: "${JDY_APP_ID:?请在 .env 中配置 JDY_APP_ID}"
: "${JDY_ENTRY_ID:?请在 .env 中配置 JDY_ENTRY_ID}"
: "${DOMAIN:?请在 .env 中配置 DOMAIN}"
: "${WEBHOOK_SECRET_PATH:?请在 .env 中配置 WEBHOOK_SECRET_PATH}"

# ---------- 3.1 Docker 镜像加速（国内 ECS 拉 Docker Hub 默认不通） ----------
if [ -n "${DOCKER_REGISTRY_MIRROR:-}" ]; then
  info "配置 Docker 镜像加速器: ${DOCKER_REGISTRY_MIRROR}"
  $SUDO mkdir -p /etc/docker
  printf '{\n  "registry-mirrors": ["%s"]\n}\n' "$DOCKER_REGISTRY_MIRROR" | $SUDO tee /etc/docker/daemon.json >/dev/null
  $SUDO systemctl restart docker
elif [ ! -f /etc/docker/daemon.json ]; then
  info "配置默认国内镜像加速节点（如失效请更换或在 .env 配置 DOCKER_REGISTRY_MIRROR）"
  $SUDO mkdir -p /etc/docker
  cat <<'EOF' | $SUDO tee /etc/docker/daemon.json >/dev/null
{
  "registry-mirrors": [
    "https://docker.m.daocloud.io",
    "https://docker.1panel.live",
    "https://hub.rat.dev"
  ]
}
EOF
  $SUDO systemctl restart docker
fi

# ---------- 4. 启动 ----------
PROXY_MODE="${PROXY_MODE:-caddy}"
info "构建镜像并启动服务（首次构建 OCR 镜像约需 10~20 分钟）..."
if [ "$PROXY_MODE" = "external" ]; then
  info "PROXY_MODE=external：只启动 app/ocr，HTTPS 入口由宿主机 Apache/Nginx 反代"
  $SUDO docker compose rm -sf caddy >/dev/null 2>&1 || true
  $SUDO docker compose up -d --build app ocr
else
  $SUDO docker compose up -d --build
fi
$SUDO docker compose ps

info "部署完成 ✅"
echo ""
if [ "$PROXY_MODE" = "external" ]; then
  echo "还需一步：在宿主机 Apache/Nginx 中把 https://${DOMAIN} 反代到 http://127.0.0.1:8000"
  echo "  宝塔: 网站 >> 添加站点(${DOMAIN}) >> 申请SSL >> 反向代理 >> 目标 http://127.0.0.1:8000"
  echo "  Apache: /etc/httpd/conf.d/invoice-api.conf 配置 ProxyPass（见 README「方案B」）"
  echo "验证: curl https://${DOMAIN}/healthz"
fi
echo ""
echo "下一步（简道云侧配置）："
echo "  1. 打开表单 >> 扩展功能 >> 数据推送 >> 新建数据推送（自定义服务器）"
echo "  2. 服务器地址填写: https://${DOMAIN}/webhook/jdy/${WEBHOOK_SECRET_PATH}"
echo "  3. 推送事件只勾选「有新数据提交时」，点「服务器连接测试」通过后保存"
echo "  4. 提交一张发票测试：识别状态应从「待识别」变为「识别成功」"
echo ""
echo "健康检查: curl https://${DOMAIN}/healthz"
echo "日志查看: docker compose logs -f app"
