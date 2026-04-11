# ──────────────────────────────────────────────
# Stage 1: builder — install all dependencies
# ──────────────────────────────────────────────
FROM python:3.11-slim AS builder

WORKDIR /build

# Install build tools for packages that need compilation
RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc \
    libffi-dev \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --upgrade pip \
    && pip install --prefix=/install --no-cache-dir -r requirements.txt


# ──────────────────────────────────────────────
# Stage 2: final — slim runtime image
# ──────────────────────────────────────────────
FROM python:3.11-slim AS final

LABEL maintainer="data-engineering@company.com"
LABEL description="Snowflake API Ingester — REST → Snowflake pipeline runner"

# Security: run as non-root
RUN groupadd --gid 1000 ingester \
    && useradd --uid 1000 --gid ingester --shell /bin/bash --create-home ingester

WORKDIR /app

# Copy installed packages from builder
COPY --from=builder /install /usr/local

# Copy only the packages and assets needed at runtime
COPY ingestion/ ./ingestion/
COPY orchestration/ ./orchestration/
COPY transforms/ ./transforms/
COPY docs/contracts/ ./docs/contracts/
COPY setup.py .

ENV PYTHONPATH=/app
ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1

# Install the project package in editable-like mode
RUN pip install --no-deps -e .

USER ingester

CMD ["python", "-c", "\
import textwrap;\
print(textwrap.dedent('''\n\
    Snowflake API Ingester\n\
    ─────────────────────\n\
    Usage:\n\
      Run a pipeline:\n\
        python -m ingestion.pipeline.pipeline --config docs/contracts/<name>.yaml\n\
\n\
      Available contracts:\n\
        $(ls docs/contracts/*.yaml)\n\
\n\
    Environment variables required:\n\
      SNOWFLAKE_ACCOUNT, SNOWFLAKE_USER, SNOWFLAKE_PASSWORD (or SNOWFLAKE_PRIVATE_KEY_PATH),\n\
      SNOWFLAKE_WAREHOUSE, SNOWFLAKE_DATABASE, SNOWFLAKE_SCHEMA\n\
'''))"]
