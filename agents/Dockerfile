# One image for the agent layer, started three ways (set APP_MODULE):
#   orchestrator.main:app   - Orchestrator (LangGraph, approvals, chains)
#   host.main:app           - the seven agents over A2A (AGENTS_ENABLED=all or one agent per container)
#   mcp_servers.main:app    - MCP servers exposing curated service tools
# Build from the repository root:  docker build -f agents/Dockerfile -t agents .
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1 TZ=Asia/Kolkata \
    APP_MODULE=host.main:app
RUN apt-get update && apt-get install -y --no-install-recommends tzdata && rm -rf /var/lib/apt/lists/* \
    && useradd --uid 10001 --create-home app
WORKDIR /app
COPY common /opt/common
RUN pip install -c /opt/common/constraints.txt /opt/common
COPY agents/requirements.txt /app/requirements.txt
RUN pip install -c /opt/common/constraints.txt -r /app/requirements.txt
COPY agents /app
USER app
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=3s --start-period=20s CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/health', timeout=2)"
CMD ["sh", "-c", "uvicorn $APP_MODULE --host 0.0.0.0 --port 8000 --proxy-headers"]
