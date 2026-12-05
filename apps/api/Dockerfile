FROM python:3.14.6-alpine@sha256:26730869004e2b9c4b9ad09cab8625e81d256d1ce97e72df5520e806b1709f92

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PYTHONPATH=/app/apps/api:/app/apps/worker

WORKDIR /app

# Generate and normalize persisted AI Academy covers without external media services.
RUN apk add --no-cache ffmpeg=8.1.4-r0

COPY requirements.lock requirements-build.lock ./
RUN python -m pip install --require-hashes -r requirements-build.lock \
    && python -m pip install --require-hashes --no-build-isolation -r requirements.lock \
    && python -m pip check \
    && python -m pip uninstall -y setuptools wheel

ARG TARGETARCH
RUN set -eu; \
    case "${TARGETARCH}" in \
        amd64) alpine_arch=x86_64; libcrypto_sha=4d83ddbbfb98473a7a203abcef0388a1ded210d9e08d9605cc3efb1f5904c817; libssl_sha=f854b75592662f5cf4057386deda2af70b88cf24c688ab516c45bb08039534a4; openssl_sha=c6e17c4f37efd8d7393ee1b674a05dc529acedc1c10c20e3ee81eff682d491a6 ;; \
        arm64) alpine_arch=aarch64; libcrypto_sha=98038bb712e8e3e9c89e892760c509c4ae2f48a8052d5a5d10973b69c0379ee2; libssl_sha=48f49e5943321632c10d331fe6b27e4e5340df1573f5ee3a42fbe37b63311dc4; openssl_sha=dc49880d64a0871bee7ec78e316796a714d43b581e34c84d25bce06c086d1c3d ;; \
        *) echo "Unsupported TARGETARCH: ${TARGETARCH}" >&2; exit 64 ;; \
    esac; \
    base_url="https://dl-cdn.alpinelinux.org/alpine/v3.24/main/${alpine_arch}"; \
    wget -q -O /tmp/libcrypto3.apk "${base_url}/libcrypto3-3.5.10-r0.apk"; \
    wget -q -O /tmp/libssl3.apk "${base_url}/libssl3-3.5.10-r0.apk"; \
    wget -q -O /tmp/openssl.apk "${base_url}/openssl-3.5.10-r0.apk"; \
    printf '%s  %s\n' \
        "${libcrypto_sha}" /tmp/libcrypto3.apk \
        "${libssl_sha}" /tmp/libssl3.apk \
        "${openssl_sha}" /tmp/openssl.apk \
        | sha256sum -c -; \
    apk add --no-network /tmp/libcrypto3.apk /tmp/libssl3.apk /tmp/openssl.apk; \
    rm /tmp/libcrypto3.apk /tmp/libssl3.apk /tmp/openssl.apk

ARG VCS_REF=local
LABEL org.opencontainers.image.source="https://github.com/muchenai2024-creator/muchen-journey-vnext" \
      org.opencontainers.image.title="Muchen Journey vNext API" \
      org.opencontainers.image.revision="${VCS_REF}"

COPY pyproject.toml ./
COPY apps/api ./apps/api
COPY apps/worker ./apps/worker
COPY migrations ./migrations
COPY alembic.ini ./
COPY contracts ./contracts
COPY config ./config
COPY deploy/staging/deploy.sh ./deploy/staging/deploy.sh
RUN chmod 0555 contracts && chmod 0444 contracts/openapi.json deploy/staging/deploy.sh
COPY tests ./tests
COPY scripts ./scripts

RUN addgroup -S -g 10001 journey \
    && adduser -S -D -H -u 10001 -G journey journey
USER journey

CMD ["uvicorn", "journey_api.main:app", "--host", "0.0.0.0", "--port", "8000"]
