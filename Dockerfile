FROM nginxinc/nginx-unprivileged:stable-alpine AS web
LABEL org.opencontainers.image.title="Uplink gateway"

FROM python:3.13-slim
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends createrepo-c rpm postgresql-client gpg gpg-agent && rm -rf /var/lib/apt/lists/*
COPY backend/requirements.txt backend/
RUN pip install --no-cache-dir -r backend/requirements.txt && mkdir data && chown 10001 data
COPY backend/src/ backend/src/
COPY frontend/ frontend/
USER 10001:10001
ENV PYTHONUNBUFFERED=1 PYTHONPATH=/app/backend/src
CMD ["python", "-m", "uplink"]
