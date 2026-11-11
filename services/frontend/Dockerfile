# Build from the repo root:  docker compose build frontend
# A static page served by nginx, which also forwards /api/* to the API and /agent/* to the agents (same origin: no
# CORS, and the page needs no addresses). Where those two go is set at container start from the environment
# (nginx.conf.template): the compose containers by default, or a deployed API (API_UPSTREAM=https://...run.app).
FROM nginx:1.27-alpine

# The image's entrypoint renders /etc/nginx/templates/*.template into /etc/nginx/conf.d/ with envsubst; the filter
# limits substitution to our two names so nginx's own $variables survive.
ENV API_UPSTREAM=http://api:8000 AGENT_UPSTREAM=http://agent:8000 \
    NGINX_ENVSUBST_FILTER='^(API_UPSTREAM|AGENT_UPSTREAM)$'
COPY services/frontend/nginx.conf.template /etc/nginx/templates/default.conf.template
COPY services/frontend/public /usr/share/nginx/html
# nginx's worker runs as the nginx user: make the page readable whatever permissions the files had on the host
RUN chmod -R a+rX /usr/share/nginx/html
