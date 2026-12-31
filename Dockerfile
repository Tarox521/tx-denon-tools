FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    LISTEN_HOST=0.0.0.0 \
    LISTEN_PORT=8080 \
    DENON_PORT=10443 \
    PRESET_PATH=/var/lib/tx-denon-tools/presets.json \
    SETTINGS_PATH=/var/lib/tx-denon-tools/settings.json

WORKDIR /opt/tx-denon-tools

COPY requirements.txt .
RUN pip install --no-cache-dir --disable-pip-version-check -r requirements.txt \
    && useradd --system --home-dir /opt/tx-denon-tools --shell /usr/sbin/nologin denon \
    && mkdir -p /var/lib/tx-denon-tools \
    && chown denon:denon /var/lib/tx-denon-tools

COPY denon_eq.py .
COPY web ./web
RUN chown -R denon:denon /opt/tx-denon-tools

USER denon

EXPOSE 8080
VOLUME ["/var/lib/tx-denon-tools"]

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:%s/health' % os.environ.get('LISTEN_PORT', '8080'), timeout=3)"

CMD ["python", "denon_eq.py"]
