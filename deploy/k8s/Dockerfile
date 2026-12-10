# The deployment tools at pinned versions, so Docker is the only thing a laptop (or a CI runner) needs:
#   for the laptop cluster   kind, kubectl, the Docker CLI
#   for Google Cloud         gcloud (with the GKE login plugin for kubectl) and Pulumi with its Google provider
# The base image and the versions are the ones the course's cheese-app-v3 tutorial uses. Built for the machine it
# runs on, like kind's nodes; the images for GKE are built for linux/amd64 by scripts/deploy-gke.sh.
# Open it with deploy/k8s/shell.sh.
FROM python:3.14-slim-trixie@sha256:fa99b65193ea9dbde3fc2367f43d3a2907571ce2a15213a86f0053e1d49d8456

ARG TARGETARCH
ARG KIND_VERSION=v0.33.0
ARG KUBECTL_VERSION=v1.37.1
ARG PULUMI_VERSION=3.272.0
# Keep equal to pulumi-gcp in pulumi/requirements.txt: this is the provider's binary, that is its Python package
ARG PULUMI_GCP_VERSION=10.2.0

# Pulumi asks for a passphrase to encrypt a stack's secrets. Ours has none (nothing secret goes into a stack), so
# the empty passphrase only stops the question.
ENV DEBIAN_FRONTEND=noninteractive \
    PATH=/opt/venv/bin:/usr/local/lib/pulumi:${PATH} \
    PULUMI_CONFIG_PASSPHRASE="" \
    PULUMI_SKIP_UPDATE_CHECK=1
SHELL ["/bin/bash", "-o", "pipefail", "-c"]

# The Docker CLI and buildx (kind's nodes and the image builds run on the laptop's Docker, through its socket), and
# gcloud with the plugin kubectl uses to log in to GKE
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates curl gnupg jq \
    && install -m 0755 -d /etc/apt/keyrings \
    && curl -fsSL https://download.docker.com/linux/debian/gpg -o /etc/apt/keyrings/docker.asc \
    && chmod a+r /etc/apt/keyrings/docker.asc \
    && echo "deb [arch=${TARGETARCH} signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/debian trixie stable" \
       > /etc/apt/sources.list.d/docker.list \
    && curl -fsSL https://packages.cloud.google.com/apt/doc/apt-key.gpg | gpg --dearmor -o /etc/apt/keyrings/cloud.google.gpg \
    && echo "deb [signed-by=/etc/apt/keyrings/cloud.google.gpg] https://packages.cloud.google.com/apt cloud-sdk main" \
       > /etc/apt/sources.list.d/google-cloud-sdk.list \
    && apt-get update \
    && apt-get install -y --no-install-recommends docker-ce-cli docker-buildx-plugin \
       google-cloud-cli google-cloud-cli-gke-gcloud-auth-plugin \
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

# Pulumi (it names amd64 "x64"), checked against its checksum, and the Google provider's binary, so the first
# `pulumi up` downloads nothing
RUN arch="$([ "${TARGETARCH}" = amd64 ] && echo x64 || echo "${TARGETARCH}")" \
    && tarball="pulumi-v${PULUMI_VERSION}-linux-${arch}.tar.gz" \
    && base="https://github.com/pulumi/pulumi/releases/download/v${PULUMI_VERSION}" \
    && curl -fsSLO "${base}/${tarball}" \
    && curl -fsSLO "${base}/pulumi-${PULUMI_VERSION}-checksums.txt" \
    && grep " ${tarball}\$" "pulumi-${PULUMI_VERSION}-checksums.txt" | sha256sum --check \
    && tar -xzf "${tarball}" \
    && mv pulumi /usr/local/lib/pulumi \
    && rm "${tarball}" "pulumi-${PULUMI_VERSION}-checksums.txt" \
    && pulumi plugin install resource gcp "${PULUMI_GCP_VERSION}"

# The Python packages the Pulumi program imports (pulumi/__main__.py), in the virtualenv pulumi/Pulumi.yaml names
COPY pulumi/requirements.txt /tmp/requirements.txt
RUN python -m venv /opt/venv \
    && /opt/venv/bin/pip install --no-cache-dir -r /tmp/requirements.txt \
    && rm /tmp/requirements.txt

WORKDIR /repo/deploy/k8s
CMD ["/bin/bash"]
