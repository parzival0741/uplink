FROM nginxinc/nginx-unprivileged:stable-alpine AS web
LABEL org.opencontainers.image.title="Uplink gateway"

FROM python:3.13-slim
WORKDIR /app
RUN pip install --no-cache-dir "psycopg[binary]==3.3.10" "PyJWT[crypto]==2.15.1" && mkdir data && chown 10001 data
COPY uplink.py trust.py signin.html index.html ./
USER 10001:10001
ENV PYTHONUNBUFFERED=1
CMD ["python", "uplink.py"]
