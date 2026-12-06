FROM python:3.12-slim

LABEL org.opencontainers.image.title="Tagwerk Server" \
      org.opencontainers.image.description="Kalender, Aufgaben und Kontakte für die Tagwerk-App selbst hosten" \
      org.opencontainers.image.source="https://github.com/plange-dev/tagwerk-server" \
      org.opencontainers.image.licenses="MIT"

RUN apt-get update \
 && apt-get install -y --no-install-recommends openssl \
 && rm -rf /var/lib/apt/lists/* \
 && useradd --system --uid 1000 --home /data tagwerk

WORKDIR /app
COPY pyproject.toml README.md ./
COPY tagwerk_server ./tagwerk_server
RUN pip install --no-cache-dir . && rm -rf /root/.cache

ENV TAGWERK_DATA=/data TAGWERK_PORT=5232 PYTHONUNBUFFERED=1
VOLUME /data
EXPOSE 5232
RUN mkdir -p /data && chown tagwerk /data
USER tagwerk
HEALTHCHECK --interval=60s --timeout=5s CMD python -c "import socket;socket.create_connection(('127.0.0.1',5232),3)" || exit 1
CMD ["tagwerk-server"]
