# Private Opik MCP origin proxy (Nginx).
#
# The reviewed production configuration is proxy/mcp-proxy.conf. This image
# packages the isolated candidate copy, proxy/mcp-proxy.candidate.conf, whose
# only difference is the two in-stack upstream names - never the Access/JWT
# boundary, the allow/deny restrictions or the header scrubbing.
# Digest-pinned: a mutable base tag makes a Git rebuild a different artifact.
FROM nginx:alpine@sha256:25a0ee122bb000ec1286aa01f6dd34c8e01fb1a2c730e723398c513093cdc2c8
COPY mcp-proxy.candidate.conf /etc/nginx/conf.d/default.conf
EXPOSE 8080
