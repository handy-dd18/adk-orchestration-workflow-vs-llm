FROM python:3.13-slim
WORKDIR /app
RUN pip install --no-cache-dir uv
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev
COPY app ./app
USER 1000
# SERVICE picks steps or coordinator, so both run from one image.
CMD ["sh", "-c", "exec /app/.venv/bin/uvicorn app.$SERVICE:app --host 0.0.0.0 --port ${PORT:-8080}"]
