# Build the console, then a single Python image that serves it.
FROM node:22-alpine AS web
WORKDIR /src
COPY web/package.json web/package-lock.json* ./
RUN npm install
COPY web/ ./
RUN npm run build

FROM python:3.12-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    KLAUS_HOST=0.0.0.0 \
    KLAUS_PORT=8000 \
    KLAUS_STATE_DIR=/app/state
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY klaus ./klaus
COPY outlook_worker ./outlook_worker
COPY scripts ./scripts
COPY evals ./evals
COPY README.md pyproject.toml ./
# Installs the `klaus` CLI (run, eval); deps already come from requirements.txt.
RUN pip install --no-cache-dir --no-deps -e .
COPY --from=web /src/dist ./web/dist
RUN mkdir -p /app/state
EXPOSE 8000
CMD ["python", "-m", "klaus.web"]
