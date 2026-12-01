# Stage 1: build the static dashboard
FROM node:22-alpine AS build
WORKDIR /app
COPY package.json package-lock.json ./
# Behind a corporate/TLS-inspecting proxy, optionally provide an npm user config and the
# proxy CA as BuildKit secrets (both unused otherwise):
#   docker build --secret id=npmrc,src=$HOME/.npmrc --secret id=ca,src=/path/to/proxy-ca.crt ...
RUN --mount=type=secret,id=npmrc,target=/root/.npmrc \
    --mount=type=secret,id=ca \
    if [ -s /run/secrets/ca ]; then export NODE_EXTRA_CA_CERTS=/run/secrets/ca; fi; \
    npm ci --no-audit --no-fund
COPY . .
RUN npm run build

# Stage 2: serve with nginx (proxies /api and /ws to the API service)
FROM nginx:1.27-alpine
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/dist /usr/share/nginx/html
EXPOSE 80
HEALTHCHECK --interval=10s --timeout=3s CMD wget -qO- http://127.0.0.1/ >/dev/null || exit 1
