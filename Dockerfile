# One reusable image definition for every Python service: docker build --build-arg SERVICE=order -t agentmesh/order .
# The same image runs locally (Docker Compose) and in Azure Container Apps; all configuration comes from environment variables.
FROM python:3.12-slim AS base
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1
WORKDIR /app
COPY libs/agentmesh_common /app/libs/agentmesh_common
RUN pip install /app/libs/agentmesh_common
ARG SERVICE
COPY services/${SERVICE} /app/service
WORKDIR /app/service
RUN useradd --system --uid 10001 agentmesh && chown -R agentmesh /app
USER agentmesh
ENV PORT=8080
EXPOSE 8080
HEALTHCHECK --interval=15s --timeout=3s --start-period=20s --retries=5 \
  CMD python -c "import os,urllib.request;urllib.request.urlopen('http://127.0.0.1:%s/health/live' % os.environ.get('PORT','8080'),timeout=2)"
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT} --no-access-log"]
