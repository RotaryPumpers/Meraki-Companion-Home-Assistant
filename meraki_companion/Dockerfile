ARG BUILD_FROM=ghcr.io/home-assistant/aarch64-base-python:3.13-alpine3.22
FROM ${BUILD_FROM}
WORKDIR /app
RUN pip3 install --no-cache-dir Pillow==12.0.0 cryptography==50.0.1
COPY rootfs/app /app
ENV PYTHONUNBUFFERED=1
ENTRYPOINT []
CMD ["python3", "-m", "meraki_bridge", "--options", "/data/options.json"]
