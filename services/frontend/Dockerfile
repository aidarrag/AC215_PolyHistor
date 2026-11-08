# Build from the repo root:  docker compose build frontend
# A static page served by nginx, which also forwards /api/* to the API container (same origin: no CORS, and the
# page needs no API address, so it works unchanged on a laptop and on the VM).
FROM nginx:1.27-alpine

COPY services/frontend/nginx.conf /etc/nginx/conf.d/default.conf
COPY services/frontend/public /usr/share/nginx/html
# nginx's worker runs as the nginx user: make the page readable whatever permissions the files had on the host
RUN chmod -R a+rX /usr/share/nginx/html
