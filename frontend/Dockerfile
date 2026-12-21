# syntax=docker/dockerfile:1
# Build with the repository root as context for both portals.
FROM node:22-bookworm-slim AS build
ARG PORTAL=customer
RUN case "$PORTAL" in customer|admin) ;; *) echo "Expected customer or admin" >&2; exit 1 ;; esac
WORKDIR /build/frontend/${PORTAL}
COPY frontend/${PORTAL}/package.json frontend/${PORTAL}/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/shared/ ../shared/
COPY frontend/${PORTAL}/ ./
RUN VITE_API_URL=/api npm run build && mv dist /build/dist

FROM nginx:stable-alpine
COPY frontend/nginx.conf /etc/nginx/nginx.conf
COPY --from=build /build/dist/ /usr/share/nginx/html/
USER 10001:10001
EXPOSE 8080
HEALTHCHECK --interval=20s --timeout=5s --retries=3 CMD wget -q -T 3 -O /dev/null http://127.0.0.1:8080/healthz || exit 1
# Skip the stock entrypoint's configuration writes on read-only root filesystems.
COPY frontend/nginx-start.sh /usr/local/bin/nginx-start.sh
ENTRYPOINT ["sh", "/usr/local/bin/nginx-start.sh"]
CMD ["-g", "daemon off;"]
