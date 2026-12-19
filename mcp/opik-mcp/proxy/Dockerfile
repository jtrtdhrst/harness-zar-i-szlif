# Private Opik MCP origin proxy (Nginx).
#
# The reviewed production configuration is proxy/mcp-proxy.conf. This image
# packages the isolated candidate copy, proxy/mcp-proxy.candidate.conf, whose
# only difference is the two in-stack upstream names - never the Access/JWT
# boundary, the allow/deny restrictions or the header scrubbing.
FROM nginx:alpine
COPY mcp-proxy.candidate.conf /etc/nginx/conf.d/default.conf
EXPOSE 8080
