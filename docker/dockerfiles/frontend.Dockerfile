# Multi-stage build for both development and production

# Global ARG available to all stages
ARG BUILD_CONTEXT_PATH=frontend

# Base stage with common setup
FROM oven/bun:1-alpine AS base
ENV BUILD_CONTEXT_PATH=frontend
WORKDIR /app

### FOR DEVELOPMENT ###
# Development stage for hot-reloading
FROM base AS development
ARG BUILD_CONTEXT_PATH

# Copy only package files for dependency caching
COPY ${BUILD_CONTEXT_PATH}/package.json ${BUILD_CONTEXT_PATH}/bun.lock ./
RUN bun install --frozen-lockfile --ignore-scripts

# Copy the rest of the application files
COPY ${BUILD_CONTEXT_PATH}/ /app/

# Copy the environment script
COPY ${BUILD_CONTEXT_PATH}/generate-runtime-config.sh /app/generate-runtime-config.sh
RUN chmod +x /app/generate-runtime-config.sh

# VITE_DISTRIBUTION: as in the builder stage below. The dev server reads it
# from the environment when it starts, so the dev-live image of a cloud or
# on-prem overlay needs it here too.
ARG VITE_DISTRIBUTION=""
ENV VITE_DISTRIBUTION=${VITE_DISTRIBUTION}

# Set dev server to run on port 80 to match production nginx
ENV PORT=80
EXPOSE 80

# Run the dev server as the base image's unprivileged `bun` user (uid/gid
# 1000), not root. A dev server that can be reached can be made to run code,
# and as root that code could rewrite anything in the image. /app stays owned
# by root and read-only to `bun`, except:
#   - src/: the cloud DevSpace live-update loop syncs source into it as `bun`.
#   - node_modules/.vite: Vite's dependency cache.
# The user is numeric so that a pod with runAsNonRoot can verify it; the
# kubelet refuses to start a container whose image user is a name.
# Port 80 as non-root needs net.ipv4.ip_unprivileged_port_start=0. Docker sets
# it in containers that have their own network namespace (not --network host).
# On Kubernetes the pod must set it; the unstract-cloud chart does for its
# dev-server pod.
# Local `docker compose watch` (sample.compose.override.yaml) syncs all of
# frontend/ and chowns what it copies to `bun`, but deletes as `bun`, so
# deleting a file outside src/ does not reach the container. Rebuild for that.
RUN chown -R 1000:1000 /app/src \
    && mkdir -p /app/node_modules/.vite \
    && chown 1000:1000 /app/node_modules/.vite
USER 1000:1000

# Run the environment config script before starting the
# dev server, as the node alpine base image does not
# auto-run /docker-entrypoint.d/*.
CMD ["/bin/sh", "-c", "/app/generate-runtime-config.sh && bun run start"]

### FOR PRODUCTION ###
# Builder stage for production build
FROM base AS builder
ARG BUILD_CONTEXT_PATH
ENV VITE_BACKEND_URL=""

# Copy package files and install dependencies
COPY ${BUILD_CONTEXT_PATH}/package.json ${BUILD_CONTEXT_PATH}/bun.lock ./
RUN bun install --frozen-lockfile --ignore-scripts

# Copy the rest of the application files
COPY ${BUILD_CONTEXT_PATH}/ .

# Declared after the install layer so a different value (the E2E image sets
# VITE_V1_DEV_ROUTES) does not invalidate the cached install it shares with
# release builds.
# VITE_V1_DEV_ROUTES: "true" only for the E2E image (ci-test.yaml); registers
# the v1 demo pages that prove the version switch and honours the v1 preview
# override. Release builds leave it empty.
# VITE_DISTRIBUTION: oss (default when empty), cloud or onprem. It picks the
# v1 plugins the build offers (P0-T07) and the pages the v1 route registry
# keeps; the cloud workflows set it. See frontend/src/v1/README.md.
ARG VITE_V1_DEV_ROUTES=""
ARG VITE_DISTRIBUTION=""

# Build with Vite
RUN VITE_V1_DEV_ROUTES="${VITE_V1_DEV_ROUTES}" \
    VITE_DISTRIBUTION="${VITE_DISTRIBUTION}" \
    bun run build

# Production stage
FROM nginx:1.30.7-alpine AS production
ARG BUILD_CONTEXT_PATH
LABEL maintainer="Zipstack Inc."

# Copy built assets from the builder stage
COPY --from=builder /app/build /usr/share/nginx/html

# Copy custom NGINX configuration
COPY --from=builder /app/nginx.conf /etc/nginx/nginx.conf

# Create config directory and set permissions
RUN mkdir -p /usr/share/nginx/html/config && \
    chown nginx:nginx /usr/share/nginx/html/config && \
    chmod 755 /usr/share/nginx/html/config

# Inject runtime config script into index.html
RUN sed -i 's|</head>|    <script src="/config/runtime-config.js"></script>\n  </head>|' /usr/share/nginx/html/index.html

# Copy the environment script
COPY frontend/generate-runtime-config.sh /docker-entrypoint.d/40-env.sh
RUN chmod +x /docker-entrypoint.d/40-env.sh

EXPOSE 80

USER nginx

# Start NGINX
CMD ["nginx", "-g", "daemon off;"]
