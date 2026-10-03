FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    AADHYA_DATA_DIR=/data

WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY alembic.ini ./
COPY migrations ./migrations
COPY app ./app
COPY web ./web

# Run as a normal user. The data is in PostgreSQL (docker-compose.yml); /data only holds backup files
RUN useradd --uid 1000 --create-home aadhya && mkdir -p /data && chown aadhya:aadhya /data
USER aadhya
VOLUME ["/data"]

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=4)"
# Online, a proxy (HTTPS) sits in front. --proxy-headers takes the person's real address from it, but only from the
# addresses in FORWARDED_ALLOW_IPS (set it to the proxy's address). Without it every login seems to come from the proxy,
# and the wrong-password limit per address would hit everyone at once.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers"]
