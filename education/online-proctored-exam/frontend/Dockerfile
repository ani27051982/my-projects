# Author: Animesh Kumar Dubey
FROM node:22-alpine AS build
WORKDIR /web
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
# Also copies the MediaPipe runtime and downloads the face model, checked against a pinned SHA-256.
RUN npm run build

# The slim image has nginx and little else, so there is less in it that can have a weakness.
FROM nginxinc/nginx-unprivileged:1.31-alpine-slim
USER root
RUN apk upgrade --no-cache
USER 101
ENV AUTH_MODE=local \
    OIDC_AUTHORITY= \
    OIDC_CLIENT_ID=
COPY nginx.conf.template /etc/nginx/templates/default.conf.template
COPY --from=build /web/dist /usr/share/nginx/html
EXPOSE 8080
HEALTHCHECK --interval=15s --timeout=3s --start-period=5s CMD wget -q --spider http://127.0.0.1:8080/config.json || exit 1
