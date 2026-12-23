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

# nginx's own image on its stable line, run as an unprivileged user the way nginxinc/nginx-unprivileged does (that
# image stopped getting rebuilds with nginx's security releases). Alpine's security updates since the image was
# built are applied too. Port 8080, the pid file and temp files in /tmp, and the rendered config in conf.d belong
# to user 101, so the container runs with a read-only root filesystem in Kubernetes (/tmp and conf.d are mounted).
FROM nginx:1.30-alpine
RUN apk upgrade --no-cache \
 && rm -f /etc/nginx/conf.d/default.conf \
 && sed -i -e '/^user /d' -e 's,/var/run/nginx.pid,/tmp/nginx.pid,' -e 's,/run/nginx.pid,/tmp/nginx.pid,' /etc/nginx/nginx.conf \
 && sed -i '/^http {/a \    client_body_temp_path /tmp/client_temp;\n    proxy_temp_path /tmp/proxy_temp;\n    fastcgi_temp_path /tmp/fastcgi_temp;\n    uwsgi_temp_path /tmp/uwsgi_temp;\n    scgi_temp_path /tmp/scgi_temp;' /etc/nginx/nginx.conf \
 && chown -R 101:0 /etc/nginx/conf.d /var/cache/nginx \
 && chmod -R g+w /etc/nginx/conf.d /var/cache/nginx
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
