FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8000

WORKDIR /srv

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
COPY tests/fixtures ./tests/fixtures
RUN mkdir -p data

EXPOSE 8000

# Exactly ONE worker: all night state lives in this process's memory.
# Keep-alive 300 s: longer than Caddy's upstream idle reuse (2 min), so Caddy never reuses a connection
# that uvicorn is closing (the race shows up as a sporadic 502 under bursty load).
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT} --workers 1 --no-access-log --timeout-keep-alive 300"]
