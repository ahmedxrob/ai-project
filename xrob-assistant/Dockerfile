ARG BUILD_FROM=ghcr.io/home-assistant/base-python:3.14-alpine3.24
FROM ${BUILD_FROM}
WORKDIR /app
EXPOSE 8090
HEALTHCHECK --interval=30s --timeout=5s --start-period=90s --retries=3 CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8090/readyz', timeout=4)" || exit 1

# Keep executable Python and browser JavaScript in unambiguous destinations.
COPY rootfs/main.py /app/main.py
COPY rootfs/mikasa_persona.py /app/mikasa_persona.py
COPY rootfs/run.sh /app/run.sh
COPY rootfs/requirements.txt /app/requirements.txt
COPY rootfs/www/ /app/www/
COPY icon.png /app/www/xrob-logo.png

RUN python -c "from pathlib import Path; p=Path('/app/main.py'); s=p.read_text(encoding='utf-8'); assert s.startswith('from __future__ import annotations'), 'Packaging error: rootfs/main.py must contain the XROB Python application, not add-on YAML (config.yaml).'; compile(s, str(p), 'exec')" \
    && python -c "from pathlib import Path; p=Path('/app/mikasa_persona.py'); s=p.read_text(encoding='utf-8'); assert s.startswith('\"\"\"') or s.startswith('from __future__ import annotations'), 'Packaging error: rootfs/mikasa_persona.py is not the expected Python module.'; compile(s, str(p), 'exec')" \
    && apk add --no-cache tzdata \
    && pip install --no-cache-dir -r /app/requirements.txt \
    && python -m py_compile /app/main.py /app/mikasa_persona.py
RUN chmod a+x /app/run.sh
CMD ["/app/run.sh"]
