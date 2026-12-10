"""The GKE cluster PolyHistor runs on, as code: `pulumi up` creates it, `pulumi destroy` deletes all of it, in the
right order. After the course's cheese-app-v3 (deploy_k8s). Run it through ../scripts/create-cluster-gke.sh, which
logs in and sets the environment below from .env.

Only the cluster is here. What outlives it (the registry, the bucket, the page's address, the nodes' account) is made once
by ../scripts/setup-gke.sh, and the workloads are the YAML in ../base and ../gke."""

import os

import pulumi
from create_cluster import create_cluster
from create_network import create_network

project = os.environ["GCP_PROJECT"]
region = os.environ["GCP_REGION"]
zone = os.environ["GCP_ZONE"]
bucket = os.environ["GCS_BUCKET"]  # the data bucket the API's pods mount read-only
node_sa = os.environ["NODE_SA"]  # the service account the nodes run as
app_name = "polyhistor"

network, subnet, router, nat = create_network(region, f"{app_name}-k8s")
cluster, node_pool = create_cluster(project, zone, network, subnet, app_name, bucket, node_sa)

pulumi.export("cluster_name", cluster.name)
pulumi.export("cluster_location", cluster.location)
pulumi.export("master_version", cluster.master_version)
pulumi.export("node_pool", node_pool.name)
pulumi.export(
    "get_credentials",
    pulumi.Output.concat(
        "gcloud container clusters get-credentials ", cluster.name, f" --zone {zone} --project {project}"
    ),
)
