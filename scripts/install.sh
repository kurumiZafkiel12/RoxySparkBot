#!/usr/bin/env bash
set -euo pipefail

# RoxySparkBot 一键交互式配置与部署脚本（面向低内存 Linux VPS）
# 安全红线：严禁使用 pkill -f / killall，所有服务启停一律使用 docker compose 或精准 systemctl。

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ENV_FILE="${REPO_DIR}/.env"
SERVICE_NAME="roxy-spark-bot"

echo "========================================================"
echo "  ✨ RoxySparkBot 一键交互式配置与部署向导"
echo "========================================================"
echo "目录: ${REPO_DIR}"
echo "提示: 请确保已在 @BotFather -> Bot Settings -> Group Privacy 选择 Turn off"
echo ""

# 1. 交互式填写 .env
write_env=true
if [[ -f "${ENV_FILE}" ]]; then
  read -r -p "检测到已有 .env 文件，是否重新填写配置？[y/N]: " ans
  if [[ ! "${ans,,}" =~ ^(y|yes)$ ]]; then
    write_env=false
    echo "保留现有 .env 配置。"
  fi
fi

if [[ "${write_env}" == "true" ]]; then
  while true; do
    read -r -s -p "1) 请输入 Telegram BOT_TOKEN（隐藏输入）: " BOT_TOKEN
    echo ""
    if [[ "${BOT_TOKEN}" =~ ^[0-9]{6,15}:[A-Za-z0-9_-]{20,}$ ]]; then
      break
    fi
    echo "   ⚠️ Token 格式不正确（应形如 123456789:AAH...），请重试。"
  done

  read -r -p "2) 默认群时区 [默认: Asia/Shanghai]: " DEFAULT_TIMEZONE
  DEFAULT_TIMEZONE="${DEFAULT_TIMEZONE:-Asia/Shanghai}"

  read -r -p "3) 词频聚合数据保留天数（不存原文）[默认: 90]: " WORD_RETENTION_DAYS
  WORD_RETENTION_DAYS="${WORD_RETENTION_DAYS:-90}"

  read -r -p "4) 最大并发渲染数（1.9G VPS 建议 2）[默认: 2]: " RENDER_CONCURRENCY
  RENDER_CONCURRENCY="${RENDER_CONCURRENCY:-2}"

  cat > "${ENV_FILE}" <<EOF
# 由 RoxySparkBot 交互式部署脚本生成（严禁提交到仓库）
BOT_TOKEN=${BOT_TOKEN}
DB_PATH=data/roxyspark.db
AVATAR_CACHE_DIR=data/cache/avatars
DEFAULT_TIMEZONE=${DEFAULT_TIMEZONE}
RENDER_CONCURRENCY=${RENDER_CONCURRENCY}
WORD_RETENTION_DAYS=${WORD_RETENTION_DAYS}
FONT_PATH=
BOLD_FONT_PATH=
EMOJI_FONT_PATH=
CUSTOM_STOPWORDS_PATH=
LOG_LEVEL=INFO
EOF
  chmod 600 "${ENV_FILE}"
  echo "✅ 已写入 ${ENV_FILE}（权限 600）"
fi

echo ""
echo "请选择部署方式:"
echo "  1) Docker Compose 部署（推荐，自动限制 256MB 内存与内置中文字体）"
echo "  2) 本机 Python venv + systemd 后台服务（适合无 Docker 的小内存 VPS）"
echo "  3) 仅保存 .env 配置，暂不启动"
read -r -p "请输入选项 [1/2/3，默认 1]: " MODE
MODE="${MODE:-1}"

case "${MODE}" in
  1)
    if ! command -v docker >/dev/null 2>&1; then
      echo "❌ 未检测到 docker，请先安装 Docker 或改选选项 2（systemd）。"
      exit 1
    fi
    cd "${REPO_DIR}"
    mkdir -p "${REPO_DIR}/data/cache/avatars"
    chown -R 10001:10001 "${REPO_DIR}/data" 2>/dev/null || true
    echo "🚀 正在构建并启动 Docker 容器..."
    docker compose up -d --build
    echo ""
    echo "✅ 部署完成！常用运维命令："
    echo "  查看日志: docker compose logs -f"
    echo "  重启服务: docker compose restart"
    echo "  停止服务: docker compose down"
    ;;
  2)
    PYTHON_BIN="$(command -v python3.11 || command -v python3 || true)"
    if [[ -z "${PYTHON_BIN}" ]]; then
      echo "❌ 未检测到 python3（需要 Python 3.11+）。"
      exit 1
    fi
    cd "${REPO_DIR}"
    if [[ ! -d ".venv" ]]; then
      echo "📦 正在创建虚拟环境 .venv..."
      "${PYTHON_BIN}" -m venv .venv
    fi
    echo "📦 正在安装 Python 依赖..."
    .venv/bin/pip install --upgrade pip >/dev/null
    .venv/bin/pip install -r requirements.txt

    RUN_USER="${SUDO_USER:-$(whoami)}"
    UNIT_PATH="/etc/systemd/system/${SERVICE_NAME}.service"
    UNIT_CONTENT="[Unit]
Description=RoxySparkBot Telegram Bot
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=${RUN_USER}
WorkingDirectory=${REPO_DIR}
EnvironmentFile=${ENV_FILE}
Environment=MALLOC_ARENA_MAX=2
ExecStart=${REPO_DIR}/.venv/bin/python -m bot.main
Restart=on-failure
RestartSec=5
MemoryMax=256M

[Install]
WantedBy=multi-user.target
"
    echo "⚙️ 正在写入 systemd 服务单元: ${UNIT_PATH}"
    if [[ "$(id -u)" -eq 0 ]]; then
      printf "%s" "${UNIT_CONTENT}" > "${UNIT_PATH}"
      systemctl daemon-reload
      systemctl enable --now "${SERVICE_NAME}"
      systemctl restart "${SERVICE_NAME}"
      systemctl --no-pager status "${SERVICE_NAME}" || true
    else
      printf "%s" "${UNIT_CONTENT}" | sudo tee "${UNIT_PATH}" >/dev/null
      sudo systemctl daemon-reload
      sudo systemctl enable --now "${SERVICE_NAME}"
      sudo systemctl restart "${SERVICE_NAME}"
      sudo systemctl --no-pager status "${SERVICE_NAME}" || true
    fi
    echo ""
    echo "✅ systemd 服务已启动！常用运维命令（精准控制，不影响同机其他 Bot）："
    echo "  查看状态: sudo systemctl status ${SERVICE_NAME}"
    echo "  重启服务: sudo systemctl restart ${SERVICE_NAME}"
    echo "  停止服务: sudo systemctl stop ${SERVICE_NAME}"
    echo "  实时日志: journalctl -u ${SERVICE_NAME} -f"
    ;;
  3)
    echo "✅ 已仅保存配置，未启动服务。"
    ;;
  *)
    echo "❌ 无效选项: ${MODE}"
    exit 1
    ;;
esac
