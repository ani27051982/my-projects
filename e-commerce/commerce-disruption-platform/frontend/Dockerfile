# Author: Animesh Kumar Dubey
FROM node:22-alpine AS build
WORKDIR /app
COPY package*.json ./
RUN npm ci --no-audit --no-fund
COPY . .
ARG VITE_API_URL=http://localhost:8080
ARG VITE_OIDC_URL=http://localhost:8081
ARG VITE_OIDC_REALM=commerce
ARG VITE_OIDC_CLIENT_ID=commerce-console
ENV VITE_API_URL=$VITE_API_URL VITE_OIDC_URL=$VITE_OIDC_URL VITE_OIDC_REALM=$VITE_OIDC_REALM VITE_OIDC_CLIENT_ID=$VITE_OIDC_CLIENT_ID
RUN npm run build

FROM nginx:1.27-alpine
COPY --from=build /app/dist /usr/share/nginx/html
EXPOSE 80
