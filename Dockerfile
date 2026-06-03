# ── Builder stage ─────────────────────────────────────────────────────────────
FROM python:3.11-slim AS builder

WORKDIR /build
COPY requirements.txt .
RUN pip install --user --no-cache-dir -r requirements.txt

# ── Runtime stage ─────────────────────────────────────────────────────────────
FROM python:3.11-slim

WORKDIR /app

# System deps: libgomp1 required by scikit-learn/joblib for ML model
RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 && rm -rf /var/lib/apt/lists/*

# Non-root user
RUN useradd -m -u 1000 botuser

# Copy installed packages from builder
COPY --from=builder /root/.local /home/botuser/.local

# Copy application code
COPY --chown=botuser:botuser . .

# Create required directories
RUN mkdir -p logs storage && chown -R botuser:botuser logs storage

USER botuser

ENV PYTHONPATH=/app
ENV PATH=/home/botuser/.local/bin:$PATH

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
  CMD curl -f http://localhost:${DASHBOARD_PORT:-8084}/api/pnl || exit 1

EXPOSE 8084

CMD ["python", "-m", "bot.engine"]
