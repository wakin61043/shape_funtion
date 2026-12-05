# 網頁版（手機看盤）：雲端主機用的映像檔。富果金鑰與登入密碼由主機的環境變數提供，不放進映像檔。
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    TXCHART_HOME=/data \
    TZ=Asia/Taipei

WORKDIR /app
COPY pyproject.toml README.md ./
COPY txchart ./txchart
RUN pip install . tzdata && useradd --create-home app && mkdir -p /data && chown app /data
USER app

EXPOSE 8765
# PORT 由雲端主機指定（Render 會自動設定），本機測試預設 8765
CMD ["sh", "-c", "python -m txchart serve --host 0.0.0.0 --port ${PORT:-8765}"]
