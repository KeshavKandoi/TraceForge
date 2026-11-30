FROM node:22-bookworm-slim

WORKDIR /opt/traceforge
COPY package.json package-lock.json ./
RUN npm ci --omit=dev --ignore-scripts && npm cache clean --force
COPY preload.cjs ./

ENV NODE_OPTIONS="--require=/opt/traceforge/preload.cjs"
RUN mkdir -p /app && chown node:node /app
WORKDIR /app
USER node
