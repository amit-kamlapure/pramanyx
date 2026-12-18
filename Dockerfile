# syntax=docker/dockerfile:1.7
ARG NODE_IMAGE=node:22-bookworm-slim
ARG PYTHON_IMAGE=python:3.12-slim-bookworm
ARG UV_IMAGE=ghcr.io/astral-sh/uv:0.9.30
ARG GATEWAY_IMAGE=nginx:1.28-alpine
FROM ${UV_IMAGE} AS uv
FROM ${NODE_IMAGE} AS node
FROM node AS build-web
WORKDIR /web
COPY web/package*.json web/.npmrc ./
RUN npm ci
COPY web/ ./
ARG PUBLIC_HOST
ENV NEXT_TELEMETRY_DISABLED=1 NEXT_PUBLIC_PRAMANYX_HOSTED=1 NEXT_PUBLIC_API_URL=https://${PUBLIC_HOST}/backend
RUN test -n "$PUBLIC_HOST" && npm run build && npm prune --omit=dev

FROM node AS web
WORKDIR /web
ARG PUBLIC_HOST
ENV NODE_ENV=production NEXT_TELEMETRY_DISABLED=1 NEXT_PUBLIC_PRAMANYX_HOSTED=1 \
    NEXT_PUBLIC_API_URL=https://${PUBLIC_HOST}/backend PRAMANYX_CHAT_ORIGIN=https://${PUBLIC_HOST} \
    PRAMANYX_API_BASE=http://127.0.0.1:8000
COPY --from=build-web /web/package*.json ./
COPY --from=build-web /web/node_modules ./node_modules
COPY --from=build-web /web/.next ./.next
COPY --from=build-web /web/public ./public
USER node
CMD ["node","node_modules/next/dist/bin/next","start","--hostname","127.0.0.1","--port","3000"]

FROM ${PYTHON_IMAGE} AS api
WORKDIR /app
COPY --from=uv /uv /usr/local/bin/uv
COPY --from=node /usr/local/bin/node /usr/local/bin/node
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 UV_PYTHON_DOWNLOADS=never \
    PRAMANYX_HOSTED=1 PRAMANYX_REQUIRE_IDENTITY=1 PRAMANYX_IDENTITY_FROM_PROXY=0 \
    PRAMANYX_HOME=/srv/pramanyx PRAMANYX_STATE_DIR=/srv/pramanyx/state \
    HOME=/tmp PLAYWRIGHT_BROWSERS_PATH=/opt/browsers PATH="/app/.venv/bin:${PATH}"
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates libstdc++6 \
    && useradd --uid 10001 --no-create-home app
COPY pyproject.toml uv.lock README.md LICENSE NOTICE ./
# Use the same locked dependency graph for archive storage, OIDC and database access.
RUN uv sync --frozen --no-dev --no-install-project --extra cloud --extra shared-state --extra semantic \
      --extra warehouse --extra export --extra docs --extra crm \
    && playwright install --with-deps chromium && chmod -R a+rX /opt/browsers \
    && rm -rf /var/lib/apt/lists/* /tmp/.cache /root/.cache
ARG RDS_CA_SHA256
RUN --mount=type=secret,id=rds_ca,required=true \
    echo "$RDS_CA_SHA256  /run/secrets/rds_ca" | sha256sum -c - \
    && install -m 0444 /run/secrets/rds_ca /etc/rds-ca.pem
COPY pramanyx/ ./pramanyx/
COPY packs/ ./packs/
COPY data/global_rules.md data/glossary.yaml data/events.yaml ./data/
COPY data/shipped/ ./data/shipped/
# An empty generated directory lets the real migration initialize a pristine home.
RUN mkdir data/uploads
COPY deploy/api_entry.py ./
USER 10001:10001
CMD ["python","api_entry.py"]

FROM ${GATEWAY_IMAGE} AS gateway
ARG PUBLIC_HOST
LABEL org.pramanyx.public-host=${PUBLIC_HOST}
COPY deploy/nginx.conf /etc/nginx/nginx.conf
RUN echo "$PUBLIC_HOST" | grep -Eq '^[a-z0-9.-]+$' && sed -i "s/@HOST@/$PUBLIC_HOST/g" /etc/nginx/nginx.conf \
    && nginx -t
USER nginx
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=10s --start-period=180s --retries=4 \
    CMD wget -qO /dev/null http://127.0.0.1:8080/_ready || exit 1
ENTRYPOINT ["nginx","-g","daemon off;"]
