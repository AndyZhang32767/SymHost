FROM node:22-bookworm-slim
ARG HOST_UID=1000
ARG HOST_GID=1000
RUN apt-get update && apt-get install -y --no-install-recommends python3 openssh-client ca-certificates procps iproute2 git \
    && rm -rf /var/lib/apt/lists/* \
    && if [ "$HOST_GID" != "1000" ]; then \
         if ! getent group "$HOST_GID" >/dev/null; then groupmod -g "$HOST_GID" node; fi; \
       fi \
    && usermod -u "$HOST_UID" -g "$HOST_GID" node
WORKDIR /app
COPY ai-town/ /app/ai-town/
COPY deploy/central/supervise.py deploy/central/healthcheck.py /app/deploy/central/
USER node
ENV HOME=/home/node
ENTRYPOINT ["python3", "/app/deploy/central/supervise.py"]
