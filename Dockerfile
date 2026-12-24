FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:0.14 /uv /bin/uv
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy PATH="/app/.venv/bin:$PATH" \
    TENK_DATA=/data FASTEMBED_CACHE_PATH=/data/models HF_HOME=/data/huggingface
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project
COPY src src
COPY companies.yaml ./
RUN uv sync --frozen --no-dev && useradd --uid 1000 tenk && mkdir /data && chown tenk /data
USER tenk
EXPOSE 8090
CMD ["tenk", "serve", "--host", "0.0.0.0"]
