import os

import pulumi_gcp as gcp
from pulumi import ResourceOptions

# A fixed number of nodes, as in the course's example: pod scaling (kubectl scale, the autoscaler) is fast and
# visible on its own, and the bill is known. GKE_NODES and GKE_MACHINE change them.
node_count = int(os.environ.get("GKE_NODES") or 3)
machine_type = os.environ.get("GKE_MACHINE") or "e2-standard-2"
machine_disk_size = 50  # GB: the API's image alone is 6 GB (the models are inside it)

# The namespace and name of the Kubernetes ServiceAccount the API's pods run as (../gke/api-patch.yaml)
ksa_namespace = "polyhistor"
ksa_name = "api"


def create_cluster(project, zone, network, subnet, app_name, bucket):
    """A zonal GKE cluster (one control plane, covered by GKE's free tier) with private nodes, and three things the
    workloads rely on: Workload Identity (pods reach Google Cloud as themselves, with no key file), the Cloud Storage
    FUSE driver (the bucket as a folder in the API's pods) and the Gateway API (the public load balancer)."""
    cluster = gcp.container.Cluster(
        f"{app_name}-cluster",
        name=f"{app_name}-cluster",
        description="PolyHistor GKE cluster",
        location=zone,
        deletion_protection=False,
        network=network.name,
        subnetwork=subnet.name,
        networking_mode="VPC_NATIVE",
        ip_allocation_policy={},  # let GKE create the pod and service ranges
        remove_default_node_pool=True,  # the node pool below replaces it
        initial_node_count=1,
        release_channel={"channel": "REGULAR"},
        private_cluster_config={
            "enable_private_nodes": True,  # nodes have private addresses only
            "enable_private_endpoint": False,  # the control plane stays reachable from the tools container
            "master_ipv4_cidr_block": "172.16.0.0/28",
        },
        workload_identity_config={"workload_pool": f"{project}.svc.id.goog"},
        addons_config={"gcs_fuse_csi_driver_config": {"enabled": True}},  # ../gke/data-volume.yaml uses it
        gateway_api_config={"channel": "CHANNEL_STANDARD"},  # the GatewayClasses ../gke/gateway.yaml asks for
        resource_labels={"app": app_name},
    )

    # The nodes run as their own account (made by setup-gke.sh): it may pull our images and write logs and metrics,
    # nothing else
    node_pool = gcp.container.NodePool(
        f"{app_name}-pool",
        name=f"{app_name}-pool",
        cluster=cluster.name,
        location=zone,
        node_count=node_count,
        node_config=gcp.container.NodePoolNodeConfigArgs(
            service_account=f"{app_name}-gke-nodes@{project}.iam.gserviceaccount.com",
            machine_type=machine_type,
            image_type="cos_containerd",
            disk_size_gb=machine_disk_size,
            workload_metadata_config={"mode": "GKE_METADATA"},  # Workload Identity on these nodes
            oauth_scopes=["https://www.googleapis.com/auth/cloud-platform"],  # IAM decides, not scopes
            labels={"app": app_name},
        ),
        management=gcp.container.NodePoolManagementArgs(auto_repair=True, auto_upgrade=True),
        opts=ResourceOptions(depends_on=[cluster]),
    )

    # Workload Identity: the API's pods may read the data bucket, as their Kubernetes ServiceAccount. No Google
    # service account in between and no key in the cluster. The same one role the API has on Cloud Run.
    project_number = gcp.organizations.get_project(project_id=project).number
    gcp.storage.BucketIAMMember(
        f"{app_name}-data-reader",
        bucket=bucket,
        role="roles/storage.objectViewer",
        member=(
            f"principal://iam.googleapis.com/projects/{project_number}/locations/global/workloadIdentityPools/"
            f"{project}.svc.id.goog/subject/ns/{ksa_namespace}/sa/{ksa_name}"
        ),
        opts=ResourceOptions(depends_on=[cluster]),  # the identity pool exists once the cluster does
    )

    return cluster, node_pool
