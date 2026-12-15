# Dedicated 24/7 worker container for ClaimAudit's Fetch.ai uAgent (Agent Chat Protocol / ASI:One).
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    FETCHAI_AGENT_NAME=claimaudit-verifier \
    FETCHAI_AGENT_PORT=8005 \
    FETCHAI_USE_MAILBOX=true

WORKDIR /app

COPY fetchai_agent/requirements.txt ./fetchai_agent/requirements.txt
RUN pip install --upgrade pip && \
    pip install -r ./fetchai_agent/requirements.txt

COPY fetchai_agent/ ./fetchai_agent/

RUN useradd --create-home --shell /bin/bash agentuser && \
    chown -R agentuser:agentuser /app
USER agentuser

EXPOSE 8005

CMD ["python", "-m", "fetchai_agent.agent"]
