# Pinned Hermes candidate image; source drift fails the build.
FROM --platform=linux/amd64 nousresearch/hermes-agent@sha256:e9dd9c02a6545a48f0f3d2c8540dfd5f84d1b2666bb14072adafacbaeaf4149d

USER root
RUN apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends wget \
    && rm -rf /var/lib/apt/lists/*

COPY run_mcp.py /opt/hermes/gateway/run_mcp.py
COPY plugin-compat/ /opt/hermes/gateway/plugin-compat/
COPY startup.py /opt/hermes/gateway/startup.py
COPY --chmod=0755 startup-cont-init.sh /etc/cont-init.d/00-zari-skills-hub-permissions
COPY install_run_mcp.py /tmp/install_run_mcp.py
RUN python3 /tmp/install_run_mcp.py \
    && python3 -m py_compile \
        /opt/hermes/gateway/run_mcp.py \
        /opt/hermes/gateway/platforms/api_server_runs.py \
        /opt/hermes/gateway/plugin-compat/prepare_home.py \
        /opt/hermes/gateway/startup.py \
    && rm -f /tmp/install_run_mcp.py

CMD ["/opt/hermes/.venv/bin/python", "-B", "/opt/hermes/gateway/startup.py", "prepare", "--", "gateway", "run"]
