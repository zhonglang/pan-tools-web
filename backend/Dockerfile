FROM ghcr.io/astral-sh/uv:python3.12-trixie-slim

WORKDIR /app

ENV PYTHONUNBUFFERED=1
ENV UV_COMPILE_BYTECODE=1
ENV UV_LINK_MODE=copy
ENV UV_NO_DEV=1
ENV TZ=Asia/Shanghai

# Debian slim omits /usr/share/zoneinfo; ZoneInfo("Asia/Shanghai") requires tzdata.
RUN apt-get update \
    && apt-get install -y --no-install-recommends tzdata \
    && rm -rf /var/lib/apt/lists/*

RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=bind,source=uv.lock,target=uv.lock \
    --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    uv sync --locked --no-install-project

COPY . /app
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked \
    && mkdir -p /app/data/weibo_uploads /app/downloads

ENV PATH="/app/.venv/bin:$PATH"

EXPOSE 8010

# Note: Keep single Uvicorn worker (--workers 1) because QR login sessions and
# background upload/download threads hold in-process state.
CMD ["uvicorn", "app.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8010", "--proxy-headers", "--forwarded-allow-ips", "*"]
