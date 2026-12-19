FROM python:3.12-slim

WORKDIR /app

RUN pip install --no-cache-dir uv
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --extra dev

COPY nimbus ./nimbus
COPY conf ./conf
COPY prompts ./prompts
COPY tests ./tests


ENV PYTHONPATH=/app
ENV PATH="/app/.venv/bin:${PATH}"
CMD ["uvicorn", "nimbus.api.agent:app", "--host", "0.0.0.0", "--port", "8000"]
