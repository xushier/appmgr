# syntax=docker/dockerfile:1

# =========================================================================
#  1) 前端构建：Node 构建 React 产物到 /src/app/static（vite outDir=../app/static）
#     amd64 与 arm64 都在各自的原生 runner 上构建，不需要 QEMU 模拟。
# =========================================================================
FROM node:22-slim AS frontend

WORKDIR /src/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

# =========================================================================
#  2) 运行镜像
# =========================================================================
FROM python:3.12-slim AS runtime

ARG APP_VERSION=dev
LABEL org.opencontainers.image.title="app-manager" \
      org.opencontainers.image.description="Self-hosted NAS software library manager" \
      org.opencontainers.image.version="${APP_VERSION}" \
      org.opencontainers.image.source="https://github.com/xushier/appmgr" \
      org.opencontainers.image.revision="${APP_VERSION}"

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    TZ=Asia/Shanghai

RUN apt-get update && apt-get install -y --no-install-recommends \
        p7zip-full msitools gosu tzdata ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --system --uid 1000 --create-home --shell /usr/sbin/nologin appuser

WORKDIR /app

# 先装依赖（利用层缓存），再拷代码
COPY requirements-base.txt requirements-parse.txt ./
RUN pip install --no-cache-dir -r requirements-base.txt -r requirements-parse.txt

COPY alembic.ini ./
COPY app ./app
# 前端产物来自上面 node 构建阶段（本地 app/static 不进镜像，见 .dockerignore）
COPY --from=frontend /src/app/static ./app/static
COPY docker/entrypoint.sh /usr/local/bin/entrypoint.sh
RUN chmod +x /usr/local/bin/entrypoint.sh && mkdir -p /data /mount && chown -R appuser:appuser /app /data /mount

ENV APP_DATA_DIR=/data \
    APP_MOUNT_ROOT=/mount \
    APP_AUTO_MIGRATE=true \
    PUID=1000 \
    PGID=1000

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=40s --retries=3 \
    CMD python -c "import sys,urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/api/system/health', timeout=4).status == 200 else 1)"

ENTRYPOINT ["/usr/local/bin/entrypoint.sh"]
CMD ["uvicorn", "app.asgi:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers"]
