FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    MALLOC_ARENA_MAX=2

# 安装思源黑体（中日英高质感渲染）与彩色 Emoji 字体（严禁引入任何浏览器）
RUN apt-get update && apt-get install -y --no-install-recommends \
    fonts-noto-cjk \
    fonts-noto-color-emoji \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY bot/ ./bot/
COPY assets/ ./assets/
COPY scripts/ ./scripts/

# 创建非 root 运行用户与数据目录
RUN useradd -m -u 10001 botuser \
    && mkdir -p /app/data/cache/avatars \
    && chown -R botuser:botuser /app

USER botuser

CMD ["python", "-m", "bot.main"]
