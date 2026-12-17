# Calculation sandbox for the AI Business Analyst: pandas only, no database driver, no network tools.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /sandbox

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    && useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin sandbox

COPY server.py runner.py ./

# Runs as a plain user. Docker Compose adds the rest of the locks (read-only filesystem, no
# capabilities, no-new-privileges, CPU/memory/process limits and an internal-only network).
USER 10001
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=3s --retries=3 \
  CMD ["python", "-c", "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=2).status == 200 else 1)"]
CMD ["python", "-I", "-B", "server.py"]
