FROM python:3.12-slim

WORKDIR /app

COPY pyproject.toml README.md ./
COPY src ./src
COPY configs ./configs

RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir ".[azure,dashboard]"

EXPOSE 8000

CMD ["uvicorn", "physical_ai_ops.dashboard.app:get_default_app", "--factory", "--host", "0.0.0.0", "--port", "8000"]
