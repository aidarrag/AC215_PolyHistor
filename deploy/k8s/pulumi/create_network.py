import pulumi
import pulumi_gcp as gcp


def create_network(region, app_name):
    """The cluster's own network: a VPC with one subnet, and Cloud NAT so nodes without public addresses can still
    reach the internet (the agents call Claude, and the nodes pull public images)."""
    network = gcp.compute.Network(
        f"{app_name}-vpc",
        name=f"{app_name}-vpc",
        auto_create_subnetworks=False,
        routing_mode="REGIONAL",
        description="VPC for the PolyHistor Kubernetes cluster",
    )

    # Private Google Access: the nodes reach Artifact Registry and Cloud Storage without leaving Google's network
    subnet = gcp.compute.Subnetwork(
        f"{app_name}-subnet",
        name=f"{app_name}-subnet",
        ip_cidr_range="10.0.0.0/19",
        region=region,
        network=network.id,
        private_ip_google_access=True,
        opts=pulumi.ResourceOptions(depends_on=[network]),
    )

    router = gcp.compute.Router(
        f"{app_name}-router",
        name=f"{app_name}-router",
        network=network.id,
        region=region,
        opts=pulumi.ResourceOptions(depends_on=[network, subnet]),
    )

    nat = gcp.compute.RouterNat(
        f"{app_name}-nat",
        name=f"{app_name}-nat",
        router=router.name,
        region=region,
        nat_ip_allocate_option="AUTO_ONLY",
        source_subnetwork_ip_ranges_to_nat="ALL_SUBNETWORKS_ALL_IP_RANGES",
        log_config=gcp.compute.RouterNatLogConfigArgs(enable=True, filter="ERRORS_ONLY"),
        opts=pulumi.ResourceOptions(depends_on=[router]),
    )

    return network, subnet, router, nat
