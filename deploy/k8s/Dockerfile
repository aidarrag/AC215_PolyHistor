# The deployment tools at pinned versions (kind, kubectl, the Docker CLI), so Docker is the only thing a laptop needs.
# The versions are the ones the course's cheese-app-v3 tutorial uses. Built for the machine it runs on, like kind's
# nodes. Open it with deploy/k8s/shell.sh.
FROM debian:trixie-slim

ARG TARGETARCH
ARG KIND_VERSION=v0.33.0
ARG KUBECTL_VERSION=v1.37.1

ENV DEBIAN_FRONTEND=noninteractive
SHELL ["/bin/bash", "-o", "pipefail", "-c"]

# The Docker CLI and buildx: kind's nodes and the image builds run on the laptop's Docker, through its socket
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates curl jq \
    && install -m 0755 -d /etc/apt/keyrings \
    && curl -fsSL https://download.docker.com/linux/debian/gpg -o /etc/apt/keyrings/docker.asc \
    && chmod a+r /etc/apt/keyrings/docker.asc \
    && echo "deb [arch=${TARGETARCH} signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/debian trixie stable" \
       > /etc/apt/sources.list.d/docker.list \
    && apt-get update \
    && apt-get install -y --no-install-recommends docker-ce-cli docker-buildx-plugin \
    && rm -rf /var/lib/apt/lists/*

# kubectl and kind, each checked against its published checksum
RUN curl -fsSLo /tmp/kubectl "https://dl.k8s.io/release/${KUBECTL_VERSION}/bin/linux/${TARGETARCH}/kubectl" \
    && curl -fsSLo /tmp/kubectl.sha256 "https://dl.k8s.io/release/${KUBECTL_VERSION}/bin/linux/${TARGETARCH}/kubectl.sha256" \
    && echo "$(cat /tmp/kubectl.sha256)  /tmp/kubectl" | sha256sum --check \
    && install -m 0755 /tmp/kubectl /usr/local/bin/kubectl \
    && rm /tmp/kubectl /tmp/kubectl.sha256
WORKDIR /tmp
RUN curl -fsSLO "https://github.com/kubernetes-sigs/kind/releases/download/${KIND_VERSION}/kind-linux-${TARGETARCH}" \
    && curl -fsSLO "https://github.com/kubernetes-sigs/kind/releases/download/${KIND_VERSION}/kind-linux-${TARGETARCH}.sha256sum" \
    && sha256sum --check "kind-linux-${TARGETARCH}.sha256sum" \
    && install -m 0755 "kind-linux-${TARGETARCH}" /usr/local/bin/kind \
    && rm kind-linux-*

WORKDIR /repo/deploy/k8s
CMD ["/bin/bash"]
