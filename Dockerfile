# Sim Hours sandbox image (linux/amd64). Serves the front door on $PORT.
FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates && rm -rf /var/lib/apt/lists/*
WORKDIR /harness
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY run.py README.md ./
COPY src ./src
COPY tests ./tests
ENV PORT=8080 PYTHONUNBUFFERED=1
# Working files (product repos, checks, ledger) go to SIMHOURS_WORKDIR when Sim Hours sets it.
CMD ["sh", "-c", "cd ${SIMHOURS_WORKDIR:-/harness} && python /harness/run.py"]
