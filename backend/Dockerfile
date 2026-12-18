FROM python:3.12-slim

ARG UV_VERSION

ENV PYTHONUNBUFFERED=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never

WORKDIR /app

RUN pip install --no-cache-dir "uv==${UV_VERSION}"

COPY pyproject.toml uv.lock ./

RUN uv sync --locked --no-dev --no-install-project

COPY README.md ./
COPY src/ ./src/

RUN uv sync --locked --no-dev --no-editable

RUN groupadd --system appgroup \
    && useradd --system --gid appgroup appuser

USER appuser

EXPOSE 8000

CMD ["/app/.venv/bin/python", "-m", "uvicorn", "researchlens_backend.main:app", "--host", "0.0.0.0", "--port", "8000"]