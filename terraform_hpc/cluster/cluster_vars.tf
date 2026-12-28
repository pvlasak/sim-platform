locals {
  config_vars = {
    head_subnet    = module.hpc-vpc.public_subnets[0] # eu-central-1a
    compute_subnet = module.hpc-vpc.private_subnets[0]
    region         = var.cluster_region
    my-ip-address = var.my_ip_address
    scripts_s3_uri = "s3://${var.s3_bucket_name}/cluster-scripts/"
    platform_api_url = var.platform_api_url
    token_parameter = "/simflow/service-token"
  }
}