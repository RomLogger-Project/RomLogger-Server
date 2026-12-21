# RomLogger Web Console — one container: FastAPI API + built Vue SPA (read-only data access,
# own login: users/sessions in the auth store under /data).
# Build:  docker build -t romlogger-web:local .
# Behind a TLS-intercepting proxy, an extra CA can be passed for the build only:
#   docker build --secret id=extra_ca,src=/path/ca.crt ...   (not copied into the image)
FROM node:22-alpine AS ui
WORKDIR /ui
COPY frontend/package.json frontend/package-lock.json ./
RUN --mount=type=secret,id=extra_ca,required=false \
    if [ -f /run/secrets/extra_ca ]; then export NODE_EXTRA_CA_CERTS=/run/secrets/extra_ca; fi; \
    npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

FROM python:3.13-slim AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 \
    WEB_STATIC_DIR=/app/static
WORKDIR /app
COPY backend/requirements.txt ./requirements.txt
RUN --mount=type=secret,id=extra_ca,required=false \
    if [ -f /run/secrets/extra_ca ]; then export PIP_CERT=/run/secrets/extra_ca; fi; \
    pip install -r requirements.txt && useradd --system --uid 10001 --home /nonexistent web \
    && mkdir -p /data && chown 10001:10001 /data && chmod 700 /data
COPY backend/romlogger_web ./romlogger_web
# Lab-only helpers (refuse any DB name not starting with rlweb_); not used at runtime.
COPY tools ./tools
COPY contract ./contract
COPY --from=ui /ui/dist ./static
# Web auth store (users, sessions, SSO links). Mount a named volume here; it is created
# on first start and never re-initialised (docs/ops/operations.md, auth store).
VOLUME ["/data"]
USER 10001
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --retries=3 \
  CMD python -c "import socket; socket.create_connection(('127.0.0.1', 8080), 3).close()"
# No access log: query strings can contain dates/run ids; errors are still logged.
CMD ["uvicorn", "--factory", "romlogger_web.app:create_app", "--host", "0.0.0.0", "--port", "8080", "--no-access-log", "--no-server-header"]
