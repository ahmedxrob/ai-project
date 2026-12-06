ARG BUILD_FROM=ghcr.io/home-assistant/base-python:3.14-alpine3.24
FROM ${BUILD_FROM}
ARG BUILD_VERSION
ARG BUILD_ARCH
ENV APP_VERSION="${BUILD_VERSION}"
LABEL io.hass.version="${BUILD_VERSION}" \
      io.hass.type="app" \
      io.hass.arch="${BUILD_ARCH}"
WORKDIR /app

COPY rootfs/main.py /app/main.py
COPY rootfs/agent_update_manager.py /app/agent_update_manager.py
COPY rootfs/agents/ /app/agents/
COPY rootfs/www/ /app/www/
COPY rootfs/requirements.txt /app/requirements.txt
COPY rootfs/run.sh /app/run.sh

RUN apk add --no-cache tzdata \
    && pip install --no-cache-dir -r /app/requirements.txt \
    && python -m py_compile /app/main.py /app/agent_update_manager.py /app/agents/weatherpro.py /app/agents/footballpro.py /app/agents/community.py /app/agents/solarbot.py \
    && chmod a+x /app/run.sh

CMD ["/app/run.sh"]
