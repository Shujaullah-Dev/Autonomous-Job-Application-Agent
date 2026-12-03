# Builds the React SPA and serves it with nginx, which also proxies the API.
# One origin for the browser means no CORS and no third-party token target.
FROM node:24-alpine AS build

WORKDIR /app

# Install exactly the locked dependencies before copying the sources so the
# dependency layer stays cached.
COPY package.json package-lock.json ./
RUN npm ci

COPY . .

# "/" means same-origin: the browser calls /api/... and nginx forwards it.
ARG VITE_API_BASE_URL=/
ARG VITE_SUPABASE_URL=
ARG VITE_SUPABASE_PUBLISHABLE_KEY=

ENV VITE_API_BASE_URL=$VITE_API_BASE_URL \
    VITE_SUPABASE_URL=$VITE_SUPABASE_URL \
    VITE_SUPABASE_PUBLISHABLE_KEY=$VITE_SUPABASE_PUBLISHABLE_KEY

RUN npm run build


FROM nginxinc/nginx-unprivileged:1.29-alpine AS runtime

# Unprivileged nginx listens on 8080 as uid 101 and needs no Linux capability.
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/dist /usr/share/nginx/html

EXPOSE 8080

HEALTHCHECK --interval=30s \
    --timeout=3s \
    --start-period=10s \
    --retries=3 \
    CMD wget -q -O /dev/null http://127.0.0.1:8080/healthz || exit 1
