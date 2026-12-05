FROM node:24.16.0-alpine@sha256:21f403ab171f2dc89bad4dd69d7721bfd15f084ccb46cdd225f31f2bc59b5c9a AS dependencies
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci

FROM node:24.16.0-alpine@sha256:21f403ab171f2dc89bad4dd69d7721bfd15f084ccb46cdd225f31f2bc59b5c9a AS build
WORKDIR /app
ENV NEXT_TELEMETRY_DISABLED=1
COPY --from=dependencies /app/node_modules ./node_modules
COPY . .
RUN npm run build

FROM node:24.16.0-alpine@sha256:21f403ab171f2dc89bad4dd69d7721bfd15f084ccb46cdd225f31f2bc59b5c9a AS runtime
ARG TARGETARCH
ARG VCS_REF=local
LABEL org.opencontainers.image.source="https://github.com/muchenai2024-creator/muchen-journey-vnext" \
      org.opencontainers.image.title="Muchen Journey vNext Web" \
      org.opencontainers.image.revision="${VCS_REF}"
WORKDIR /app
ENV NODE_ENV=production \
    NEXT_TELEMETRY_DISABLED=1 \
    PORT=3000 \
    HOSTNAME=0.0.0.0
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
RUN rm -rf /usr/local/lib/node_modules/npm \
    /usr/local/bin/npm \
    /usr/local/bin/npx
RUN addgroup --system --gid 1001 nodejs && adduser --system --uid 1001 nextjs
COPY --from=build --chown=nextjs:nodejs /app/.next/standalone ./
COPY --from=build --chown=nextjs:nodejs /app/.next/static ./.next/static
COPY --from=build --chown=nextjs:nodejs /app/public ./public
USER nextjs
EXPOSE 3000
CMD ["node", "server.js"]
