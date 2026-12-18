FROM nginxinc/nginx-unprivileged:stable-alpine AS web
LABEL org.opencontainers.image.title="Uplink gateway"

FROM python:3.13-slim
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends createrepo-c rpm && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir ldap3==2.9.1 packaging==25.0 zstandard==0.25.0 defusedxml==0.7.1 "psycopg[binary]==3.3.10" "PyJWT[crypto]==2.15.1" && mkdir data && chown 10001 data
COPY registry.py providers.py admin.js upstream.py sources.py indexes.py sessions.py policies.py transfers.py packages.py replicate.py uplink.py trust.py index.js index.css signin.js signin.css signin.html index.html ./
USER 10001:10001
ENV PYTHONUNBUFFERED=1
CMD ["python", "uplink.py"]
