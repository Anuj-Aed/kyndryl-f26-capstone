# Brenner-only build: normalize verification metadata in the build layer, not shared source.
FROM node:20-alpine@sha256:fb4cd12c85ee03686f6af5362a0b0d56d50c58a04632e6c0fb8363f609372293 AS verified-source

WORKDIR /source
COPY docker/portauth/source.sha256 docker/portauth/verify-source.sh ./docker/portauth/
COPY vendor/portauth/portauth-issuer/ ./vendor/portauth/portauth-issuer/
COPY vendor/portauth/portauth-engine/ ./vendor/portauth/portauth-engine/
COPY vendor/portauth/portauth-db/migrations/ ./vendor/portauth/portauth-db/migrations/
COPY vendor/portauth/opa/policies/ ./vendor/portauth/opa/policies/
RUN sed -i 's/\r$//' docker/portauth/verify-source.sh docker/portauth/source.sha256 && sh ./docker/portauth/verify-source.sh

COPY docker/portauth/extensions/ /extensions/
RUN node /extensions/apply.mjs /source/vendor/portauth

FROM node:20-alpine@sha256:fb4cd12c85ee03686f6af5362a0b0d56d50c58a04632e6c0fb8363f609372293

ARG PORTAUTH_SOURCE_COMMIT
ENV PORTAUTH_SOURCE_COMMIT=${PORTAUTH_SOURCE_COMMIT}
LABEL org.opencontainers.image.source="https://github.com/kyndryl-open-source/aiagent-portable-authorization" \
      org.opencontainers.image.revision="${PORTAUTH_SOURCE_COMMIT}"

WORKDIR /app
COPY --from=verified-source --chown=node:node /source/vendor/portauth/portauth-engine/package.json /source/vendor/portauth/portauth-engine/package-lock.json ./
RUN npm ci --omit=dev
COPY --from=verified-source --chown=node:node /source/vendor/portauth/portauth-engine/src/ ./src/
COPY --from=verified-source --chown=node:node /source/vendor/portauth/portauth-db/migrations/ /portauth-db/migrations/

EXPOSE 3200
USER node
CMD ["node", "src/index.js"]
