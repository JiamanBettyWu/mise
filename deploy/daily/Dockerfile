ARG PYTHON_VERSION
FROM ghcr.io/astral-sh/uv:0.11.11 AS uv
FROM python:${PYTHON_VERSION}-slim
WORKDIR /app/backend
COPY backend/pyproject.toml backend/uv.lock backend/.python-version ./
RUN --mount=from=uv,source=/uv,target=/bin/uv uv sync --frozen --no-dev --no-cache --no-python-downloads
COPY backend/ ./
WORKDIR /app
COPY jobs/ jobs/
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
USER 65532:65532
ENTRYPOINT ["/app/backend/.venv/bin/python", "jobs/cloud_daily.py"]
CMD ["check"]
