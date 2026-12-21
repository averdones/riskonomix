# syntax=docker/dockerfile:1
FROM node:24.21.0-bookworm-slim AS frontend
WORKDIR /build/web
COPY web/package.json web/package-lock.json ./
RUN --mount=type=cache,target=/root/.npm npm ci --ignore-scripts
COPY web/ ./
# The build renders docs/methods.md as the app's offline methods page.
COPY docs/ /build/docs/
RUN npm run build

FROM python:3.15.2-slim AS engine
# uv is a build tool only; the runtime uses the installed package.
COPY --from=ghcr.io/astral-sh/uv:0.12.3 /uv /usr/local/bin/uv
ENV UV_PYTHON_DOWNLOADS=never UV_LINK_MODE=copy
WORKDIR /build
COPY pyproject.toml uv.lock README.md LICENSE NOTICE ./
COPY src/ src/
COPY config/ config/
COPY --from=frontend /build/src/riskonomix/web/static/ src/riskonomix/web/static/
RUN --mount=type=cache,target=/root/.cache/uv uv sync --locked --no-dev --extra web --no-editable

FROM python:3.15.2-slim AS runtime
ENV PATH=/opt/riskonomix/bin:$PATH PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 MPLCONFIGDIR=/tmp/matplotlib \
    RISKONOMIX_DATA_DIR=/data
COPY --from=engine /build/.venv /opt/riskonomix
COPY --chmod=755 docker-entrypoint.sh /usr/local/bin/riskonomix-entrypoint
WORKDIR /data
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=3s --start-period=20s \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=2)"]
# python -m avoids relocation of the build virtualenv's console-script shebang.
ENTRYPOINT ["riskonomix-entrypoint"]
CMD ["serve", "--host", "0.0.0.0", "--port", "8000"]
