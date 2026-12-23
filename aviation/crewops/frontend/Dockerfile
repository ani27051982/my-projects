# Author: Animesh Kumar Dubey
# The CrewOps console: a static React build served by unprivileged nginx. API calls go to the
# api-gateway (through the Ingress in Kubernetes, through this nginx in Docker Compose).
#   docker build -t crewops/ops-console .
FROM node:22-alpine AS build
WORKDIR /web
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY . .
RUN npm run build

# nginx 1.30 is the stable line (1.29 no longer gets rebuilt); Alpine's security updates since the image was built
# are applied as root, then the image goes back to its unprivileged nginx user (101).
FROM nginxinc/nginx-unprivileged:1.30-alpine
USER root
RUN apk upgrade --no-cache
USER 101
ENV AUTH_MODE=oidc \
    OIDC_AUTHORITY=http://localhost:8180/realms/crewops \
    OIDC_CLIENT_ID=crewops-console \
    LIVE_URL=/ws/notifications \
    GATEWAY_UPSTREAM=http://api-gateway:8080
COPY nginx.conf.template /etc/nginx/templates/default.conf.template
COPY --from=build /web/dist /usr/share/nginx/html
EXPOSE 8080
HEALTHCHECK --interval=15s --timeout=3s --start-period=5s CMD wget -q --spider http://127.0.0.1:8080/config.json || exit 1
