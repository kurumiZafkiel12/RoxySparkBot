<div align="center">
<img src="assets/icon.svg" width="96" alt="RoxySparkBot icon">

# RoxySparkBot

**轻量级 Telegram 群互动与活动工具 Bot**

[![License: GPL-3.0](https://img.shields.io/badge/License-GPL--3.0-blue.svg)](LICENSE) ![Python](https://img.shields.io/badge/Python-3776AB) [![Release](https://img.shields.io/github/v/release/kurumiZafkiel12/RoxySparkBot)](https://github.com/kurumiZafkiel12/RoxySparkBot/releases)
</div>

轻量级 Telegram **群互动与活动工具 Bot**（Python 3.11+ / `aiogram 3.x` / `aiosqlite` WAL / `APScheduler` / 纯 `Pillow` 渲染），面向 **1.9G 小内存 VPS** 设计，常驻内存可控，与安全群管机器人（如 `RezeGuardBot`）职责完全隔离。

## 核心功能

1. **发言统计 & 高频词云**
   - 活跃榜按 Telegram 消息发送时间统计群友的发言，包含短回复、贴纸、文件、音频、圆形视频、投票等；命令、Bot 消息和群服务消息不计入。词云对符合条件的正文和媒体说明分词，过滤纯数字与停用词。**仅持久化发言计数与分词聚合词频，不保存聊天原文**。
   - `/rank`：发言排行榜，支持内联按钮切换「今日 / 本周 / 本月 / 总榜」。
   - `/wc` / `/wordcloud`：生成高清中文词云图 + Top 10 热词文字榜，支持切换「今日 / 本周 / 本月」。
   - `/wc_schedule`：群管理员配置每日/每周定时播报（支持快捷参数如 `/wc_schedule daily 21:30`），重启自动恢复。
   - `/wc_stopword`：群管理员动态管理本群自定义词云停用词（`list` / `add` / `del`）。

2. **群抽奖系统**
   - `/lottery`：群管理员发起抽奖（自动引导至私聊向导，避免群内刷屏），支持配置奖品、中奖人数、定时/满员/手动开奖。
   - `/lottery_roster`：指定 TG 用户 ID 名单定时抽奖（私聊与群内均可用），支持直接粘贴多个 TG 用户 ID（支持换行/空格/逗号分隔或 `ID 备注名`）、设置晚上开奖时刻（如 `22:00`），到点自动公平开奖。
   - **参与门槛联动**：支持无门槛 / 本群成员 / 关注指定频道（`getChatMember`）/ **近 N 天在本群发言 ≥ M 条**（直接查模块 1 统计表）。
   - **防限流与公平性**：按钮人数刷新自带 3.5 秒节流防抖；使用 `secrets.SystemRandom().sample()` 公平抽签；数据库原子状态锁防并发重复开奖；重启后自动恢复未开奖定时任务并对已过期/满员任务补开奖。

3. **`/q` 一键消息贴纸**
   - 回复消息发 `/q` 生成深色 Telegram 气泡贴纸（透明背景、512px 规格 WebP）。
   - 支持 `/q 2` ~ `/q 5` 连续合并多条消息（同人连续发言自动合并气泡，不同人分开显示头像），支持 `/q r` 渲染引用回复预览条，支持嵌入消息附图。
   - 纯 `Pillow` 渲染（无 Chromium / Playwright 依赖），通过 `asyncio.Semaphore(2)` + 独立线程池执行。

---

## 重要前置配置（BotFather）

本 Bot **不需要**群管理员删人/封人权限（普通发言和读消息权限即可），但为了让模块 1 统计全群普通发言，必须在 `@BotFather` 中**关闭 Privacy Mode**：

1. 打开 `@BotFather`，发送 `/mybots` 选择本 Bot；
2. 点击 **Bot Settings -> Group Privacy -> Turn off**；
3. 如果 Bot 已经在群里，重新踢出并拉回群组即可生效。

---

## 快速部署

### 方式一：一键交互式配置与部署（推荐，无需手改 `.env`）

拉取仓库后直接运行交互式向导，按提示填入 `BOT_TOKEN`、时区并选择 **Docker Compose** 或 **systemd 后台服务**即可自动完成配置与启动：

```bash
git clone https://github.com/kurumiZafkiel12/RoxySparkBot.git
cd RoxySparkBot
bash scripts/install.sh
```

> 如果在 Windows / macOS 本地仅需交互式生成 `.env` 文件，也可直接运行：
> ```bash
> python scripts/setup_env.py
> ```

### 方式二：手动 Docker Compose（内置 `mem_limit: 256m` 与中文字体）

```bash
cp .env.example .env
# 编辑 .env 填入 BOT_TOKEN（严禁提交 .env 到 Git 仓库）
docker compose up -d --build
docker compose logs -f
```

### 方式二：Linux VPS + systemd（与其他 Bot 共存安全运维）

```bash
python3.11 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# 编辑 .env 填入 BOT_TOKEN
```

创建 `/etc/systemd/system/roxy-spark-bot.service`：

```ini
[Unit]
Description=RoxySparkBot Telegram Bot
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
WorkingDirectory=/opt/RoxySparkBot
EnvironmentFile=/opt/RoxySparkBot/.env
Environment=MALLOC_ARENA_MAX=2
ExecStart=/opt/RoxySparkBot/.venv/bin/python -m bot.main
Restart=on-failure
RestartSec=5
MemoryMax=256M

[Install]
WantedBy=multi-user.target
```

启停与查看日志（**多服务共存规范：一律使用精准 `systemctl` 命令，禁止泛匹配杀进程**）：

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now roxy-spark-bot
sudo systemctl status roxy-spark-bot
sudo systemctl restart roxy-spark-bot
journalctl -u roxy-spark-bot -f
```

---

## 一键安全升级（推荐）

升级脚本使用 `flock` 防止重复执行，通过容器内的 SQLite 备份接口按 `DB_PATH` 创建包含 WAL 数据的快照，并记录 `.env` 和快照的 SHA256。备份成功后才检出目标版本并重建，随后核对容器运行状态。

```bash
# 一键升级到 GitHub main 最新版本
cd /root/RoxySparkBot
bash scripts/upgrade.sh

# 或精准升级/回滚到指定提交 SHA
bash scripts/upgrade.sh <7~40位提交SHA>
```

---

## 离线测试与视觉自测

无需配置 `BOT_TOKEN`，本地即可直接运行全套单元测试与渲染样张脚本：

```bash
# 运行全部单元测试
pytest -v

# 生成离线视觉样张 sample_wordcloud.png 与 sample_quote.webp
python scripts/render_samples.py

# 离线内存基准压测（实测 jieba + 并发渲染 RSS 占用）
python scripts/bench_memory.py
```

## 许可证

GPL-3.0，见 [LICENSE](LICENSE)。
