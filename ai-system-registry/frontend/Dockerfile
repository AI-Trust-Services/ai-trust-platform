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

# EU AI Act questionnaire JSON, imported at build time via the @questionnaire alias
# (../../context/... resolves to /app/context/... under the preserved tree).
COPY context/prompts/ai-questionnaire.json /app/context/prompts/ai-questionnaire.json

# This frontend's source
COPY ai-system-registry/frontend/ ai-system-registry/frontend/

ARG VITE_REGISTRY_API_BASE
ENV VITE_REGISTRY_API_BASE=$VITE_REGISTRY_API_BASE
ARG VITE_USERS_API_BASE
ENV VITE_USERS_API_BASE=$VITE_USERS_API_BASE
ARG VITE_INDEXING_API_BASE
ENV VITE_INDEXING_API_BASE=$VITE_INDEXING_API_BASE
ARG VITE_COMPLIANCE_API_BASE
ENV VITE_COMPLIANCE_API_BASE=$VITE_COMPLIANCE_API_BASE
ARG VITE_AUDIT_API_BASE
ENV VITE_AUDIT_API_BASE=$VITE_AUDIT_API_BASE
RUN npm -w ai-system-registry/frontend run build

FROM nginx:alpine
COPY ai-system-registry/frontend/nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/ai-system-registry/frontend/dist /usr/share/nginx/html
