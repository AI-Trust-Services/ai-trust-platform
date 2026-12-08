# Build context is the repo root. The repo tree is preserved under /app so the
# Vite/TS "@ai-trust/*" aliases (../../libs/*) and hoisted node_modules resolve.
FROM node:24-alpine AS build
WORKDIR /app

COPY package.json package-lock.json ./

# All workspace manifests must be present so `npm ci` can validate the lockfile
# against every workspace before installing (deps are hoisted to /app/node_modules).
COPY libs/react-hooks/package.json libs/react-hooks/
COPY libs/ui/package.json libs/ui/
COPY admin/frontend/package.json admin/frontend/
COPY ai-system-registry/frontend/package.json ai-system-registry/frontend/
COPY ai-test-bed/frontend/package.json ai-test-bed/frontend/
COPY alerts/frontend/package.json alerts/frontend/
COPY audit/frontend/package.json audit/frontend/
COPY compliance/frontend/package.json compliance/frontend/
COPY decision-trace-analyzer/frontend/package.json decision-trace-analyzer/frontend/
COPY monitoring/frontend/package.json monitoring/frontend/
COPY overview/frontend/package.json overview/frontend/
COPY users/frontend/package.json users/frontend/
RUN npm ci

# Shared library sources (resolved via the @ai-trust/* aliases)
COPY libs/react-hooks libs/react-hooks
COPY libs/ui libs/ui

# This frontend's source
COPY decision-trace-analyzer/frontend/ decision-trace-analyzer/frontend/

ARG VITE_DTA_API_BASE
ENV VITE_DTA_API_BASE=$VITE_DTA_API_BASE
RUN npm -w decision-trace-analyzer/frontend run build

FROM nginx:alpine
COPY decision-trace-analyzer/frontend/nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/decision-trace-analyzer/frontend/dist /usr/share/nginx/html
