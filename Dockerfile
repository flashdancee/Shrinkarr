FROM debian:trixie-slim AS runtime
RUN sed -i 's/^Components: main$/Components: main contrib non-free non-free-firmware/' /etc/apt/sources.list.d/debian.sources \
 && apt-get update && apt-get install -y --no-install-recommends \
    python3 ffmpeg gawk util-linux ca-certificates \
    mesa-va-drivers intel-media-va-driver-non-free libmfx-gen1.2 \
 && rm -rf /var/lib/apt/lists/*
WORKDIR /app
RUN mkdir /app/data && chown 1000:1000 /app/data
ENV JT_CONTAINER=1 JT_MEDIA_ROOT=/media PYTHONDONTWRITEBYTECODE=1
EXPOSE 8765
FROM runtime AS app
COPY LICENSE dashboard_auth.py replacements.py playback.py tuning.py scratch.py agent.py pool.py resources.py app_events.py delivery.py worker.py server.py artwork.py encoders.py engine.sh run.sh ./
COPY live/ live/
COPY web/assets/ web/assets/
ARG JT_REVISION=""
ENV JT_REVISION=${JT_REVISION}
LABEL org.opencontainers.image.licenses="GPL-3.0-only"
USER 1000:1000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s CMD python3 -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8765/',timeout=3)"
ENTRYPOINT ["./run.sh"]
