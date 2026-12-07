FROM python:3.12-slim

WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY faba_mcp_pkg ./faba_mcp_pkg

RUN pip install --no-cache-dir .

ENV PYTHONUNBUFFERED=1
ENV FABA_BASE_URL=https://fabair-agents.com

ENTRYPOINT ["faba-mcp"]
