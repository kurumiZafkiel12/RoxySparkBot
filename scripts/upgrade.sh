#!/usr/bin/env bash
# RoxySparkBot 安全一键升级脚本（参考 RezeGuardBot 升级规范）
# 用法：
#   bash scripts/upgrade.sh              # 默认升级到 origin/main 最新提交
#   bash scripts/upgrade.sh <Git SHA>    # 精准升级/回滚到指定 7~40 位提交 SHA
set -euo pipefail
exec </dev/null
umask 077

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
REPO_URL="https://github.com/kurumiZafkiel12/RoxySparkBot.git"
SERVICE_NAME="roxy-spark-bot"

target="${1:-}"
if [[ $# -gt 1 ]] || [[ -n "$target" && ! "$target" =~ ^[0-9a-f]{7,40}$ ]]; then
    echo '用法：bash scripts/upgrade.sh [7~40位 Git 提交 SHA]' >&2
    exit 2
fi

step='检查部署环境'
backup=''
trap 'rc=$?; if ((rc)); then printf "失败步骤：%s（退出码 %s）\n备份目录：%s\n" "$step" "$rc" "${backup:-尚未创建}" >&2; fi' EXIT

mkdir -p /run/lock 2>/dev/null || true
LOCK_FILE="/run/lock/roxysparkbot-upgrade.lock"
if [[ ! -w /run/lock ]]; then
    LOCK_FILE="/tmp/roxysparkbot-upgrade.lock"
fi
exec 9>"$LOCK_FILE"
flock -n 9 || { echo '已有升级任务运行中，请勿重复执行。' >&2; exit 1; }

cd "$REPO_DIR"
if [[ -n "$(git status --porcelain)" ]]; then
    echo '部署仓库存在未提交的本地改动，请先检查 git status --short。' >&2
    exit 1
fi

ENV_FILE="${REPO_DIR}/.env"
if [[ ! -s "$ENV_FILE" ]]; then
    echo "未找到有效的 .env 配置文件：${ENV_FILE}" >&2
    exit 1
fi

step='备份配置与当前版本'
backup=$(mktemp -d "/root/roxysparkbot-backup-$(date +%Y%m%d-%H%M%S)-XXXXXX" 2>/dev/null || mktemp -d "/tmp/roxysparkbot-backup-$(date +%Y%m%d-%H%M%S)-XXXXXX")
printf '备份目录：%s\n' "$backup"
cp -a "$ENV_FILE" "$backup/.env"
chmod 600 "$backup/.env"
git rev-parse HEAD > "$backup/previous-commit.txt"
bot_before=$(docker compose ps --all -q "$SERVICE_NAME" 2>/dev/null || true)
if [[ -n "$bot_before" ]]; then
    docker inspect --format '{{.Image}}' "$bot_before" > "$backup/previous-image.txt" || true
fi
echo '配置与版本信息备份完成'

step='在线热备份 SQLite WAL 数据库'
DB_FILE="${REPO_DIR}/data/roxyspark.db"
if [[ -f "$DB_FILE" ]]; then
    if command -v python3 >/dev/null 2>&1; then
        python3 - "$DB_FILE" "$backup/roxyspark.db" <<'PY'
import sqlite3
import sys

src_path, dst_path = sys.argv[1], sys.argv[2]
src = sqlite3.connect(src_path, timeout=10)
dst = sqlite3.connect(dst_path)
try:
    src.backup(dst)
finally:
    dst.close()
    src.close()
PY
    else
        cp -a "$DB_FILE" "$backup/roxyspark.db"
    fi
    test -s "$backup/roxyspark.db"
    (cd "$backup" && sha256sum roxyspark.db .env > SHA256SUMS)
    echo 'SQLite WAL 一致性备份与 SHA256 校验完成'
else
    (cd "$backup" && sha256sum .env > SHA256SUMS)
    echo '未检测到现有数据库文件（首次运行），已跳过数据库备份'
fi

step='校验 Bot 配置'
if ! grep -Eq '^[[:space:]]*BOT_TOKEN=[0-9]{6,15}:[A-Za-z0-9_-]{20,}[[:space:]]*$' "$backup/.env"; then
    echo '现有 .env 中的 BOT_TOKEN 为空或格式无效，已中止升级。' >&2
    exit 1
fi

step='拉取并检出目标提交'
if [[ -z "$target" ]]; then
    git fetch --no-tags "$REPO_URL" refs/heads/main
    revision=$(git rev-parse 'FETCH_HEAD^{commit}')
    git checkout -B main "$revision"
elif [[ ${#target} -eq 40 ]]; then
    git fetch --no-tags "$REPO_URL" "$target"
    revision=$(git rev-parse 'FETCH_HEAD^{commit}')
    test "$revision" = "$target"
    git switch --detach "$revision"
else
    git fetch --no-tags "$REPO_URL" refs/heads/main
    revision=$(git rev-parse --verify "${target}^{commit}")
    git merge-base --is-ancestor "$revision" FETCH_HEAD
    git switch --detach "$revision"
fi
test "$(git rev-parse HEAD)" = "$revision"
printf '已检出目标提交：%s\n' "$(git rev-parse --short=7 HEAD)"

step='确保数据目录权限并重建容器'
mkdir -p "${REPO_DIR}/data/cache/avatars"
chown -R 10001:10001 "${REPO_DIR}/data" 2>/dev/null || true
docker compose build "$SERVICE_NAME"
docker compose up -d --no-deps --no-build --force-recreate "$SERVICE_NAME"

step='核对容器运行状态'
sleep 8
bot=$(docker compose ps -q "$SERVICE_NAME")
test -n "$bot"
state=$(docker inspect --format '{{.State.Status}} {{.RestartCount}}' "$bot")
if [[ "$state" != "running 0" ]]; then
    echo "容器状态异常（期望 'running 0'，实际 '${state}'），最近日志如下：" >&2
    docker compose logs --tail=30 "$SERVICE_NAME" >&2 || true
    exit 1
fi
docker compose ps
printf '\n✅ 升级成功：%s\n📦 备份目录：%s\n' "$(git rev-parse --short=7 HEAD)" "$backup"
