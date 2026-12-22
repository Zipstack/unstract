# Use a specific version of Python slim image
FROM python:3.12-slim-trixie AS base

LABEL maintainer="Zipstack Inc." \
    description="Backend Service Container"

# Set environment variables
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/unstract \
    BUILD_CONTEXT_PATH=backend \
    BUILD_PACKAGES_PATH=unstract \
    DJANGO_SETTINGS_MODULE="backend.settings.dev" \
    APP_HOME=/app \
    # OpenTelemetry configuration (disabled by default, enable in docker-compose)
    OTEL_TRACES_EXPORTER=none \
    OTEL_LOGS_EXPORTER=none \
    OTEL_SERVICE_NAME=unstract_backend

# Copy packages into the venv instead of hard-linking them from uv's cache, and
# keep no cache in the image. NLTK's path guard (nltk>=3.10.3) refuses to read a
# file with more than one hard link, so llama-index-core 0.14 fails to load its
# bundled NLTK stopwords from a hard-linked install. The cache would only add the
# size of every installed package again.
ENV UV_LINK_MODE=copy \
    UV_NO_CACHE=1

# Install system dependencies
RUN apt-get update \
    && apt-get --no-install-recommends install -y \
    build-essential \
    freetds-dev \
    git \
    libkrb5-dev \
    libmagic-dev \
    libssl-dev \
    pkg-config \
    && apt-get clean \
    && rm -rf /var/lib/apt/lists/* /var/cache/apt/archives/*
# Install uv package manager
COPY --from=ghcr.io/astral-sh/uv:0.6.14 /uv /uvx /bin/

# Create working directory
WORKDIR ${APP_HOME}

# -----------------------------------------------
# EXTERNAL DEPENDENCIES STAGE - This layer gets cached if external dependencies don't change
# -----------------------------------------------
FROM base AS ext-dependencies

# Copy dependency-related files
COPY ${BUILD_CONTEXT_PATH}/pyproject.toml ${BUILD_CONTEXT_PATH}/uv.lock ${BUILD_CONTEXT_PATH}/README.md ./

# Copy local package dependencies
COPY ${BUILD_PACKAGES_PATH}/ /unstract/

# Increase timeout for large packages (flipt-client is ~45MB)
ENV UV_HTTP_TIMEOUT=120

# Install external dependencies from pyproject.toml
RUN uv sync --group deploy --locked --no-install-project --no-dev

# -----------------------------------------------
# FINAL STAGE - Minimal image for production
# -----------------------------------------------
FROM ext-dependencies AS production

# Set shell options for better error handling
SHELL ["/bin/bash", "-o", "pipefail", "-c"]

# Copy application code (this layer changes most frequently)
COPY ${BUILD_CONTEXT_PATH}/ ./

# Install the application
RUN uv sync --group deploy --locked && \
    uv run opentelemetry-bootstrap -a requirements | uv pip install --requirement - && \
    # Use OpenTelemetry v1 - v2 breaks LiteLLM with instrumentation enabled
    uv pip uninstall opentelemetry-instrumentation-openai-v2 && \
    uv pip install opentelemetry-instrumentation-openai && \
    chmod +x ./entrypoint.sh

# Install additional requirements if present
RUN if [ -f requirements.txt ]; then \
    uv pip install -r requirements.txt; \
    fi

EXPOSE 8000

# Capture build version at the very end so it doesn't affect layer caching
ARG VERSION=dev
ENV UNSTRACT_APPS_VERSION=${VERSION}

ENTRYPOINT [ "./entrypoint.sh" ]
