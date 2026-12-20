# Build gate: the exact source used by the runtime must pass the broker
# regression suite (peer separation, read-only allowlists, malformed input).
FROM node:24-alpine AS verify
WORKDIR /app
COPY package.json config.mjs broker.mjs Dockerfile ./
COPY tests ./tests
RUN node --check config.mjs \
    && node --check broker.mjs \
    && node --test tests/*.test.mjs

# Runtime image contains only the tested broker. No token, peer address,
# mount path or upstream URL is baked into the image; all of them are
# deployment inputs.
#
# The runtime identity is intentionally unchanged from the existing service:
# the token-file mounts and their ownership stay owned by the deployment.
FROM node:24-alpine
ENV NODE_ENV=production PORT=8080
WORKDIR /app
COPY --from=verify /app/config.mjs ./config.mjs
COPY --from=verify /app/broker.mjs ./broker.mjs
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=4s --start-period=10s CMD node -e "fetch('http://127.0.0.1:8080/health').then(r=>process.exit(r.ok?0:1)).catch(()=>process.exit(1))"
CMD ["node", "broker.mjs"]
