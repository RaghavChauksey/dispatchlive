terraform {
  required_version = ">= 1.6"
  required_providers {
    aws = { source = "hashicorp/aws", version = "~> 5.60" }
  }
}

provider "aws" {
  region = "ap-south-1"
}

locals { name = "dispatchlive-prod" }

module "vpc" {
  source     = "../../modules/vpc"
  name       = local.name
  single_nat = false
}

module "auth" {
  source = "../../modules/auth"
  name   = local.name
}

module "storage" {
  source = "../../modules/storage"
  name   = local.name
}

module "compute" {
  source          = "../../modules/compute"
  name            = local.name
  vpc_id          = module.vpc.vpc_id
  public_subnets  = module.vpc.public_subnets
  private_subnets = module.vpc.private_subnets
  api_image       = "REPLACE_WITH_ECR_API_IMAGE"
  dispatch_image  = "REPLACE_WITH_ECR_DISPATCH_IMAGE"
}

module "database" {
  source         = "../../modules/database"
  name           = local.name
  vpc_id         = module.vpc.vpc_id
  subnet_ids     = module.vpc.private_subnets
  instance_class = "db.t4g.medium"
  multi_az       = true
  allowed_sg_id  = module.compute.task_sg_id
}

module "cache" {
  source        = "../../modules/cache"
  name          = local.name
  vpc_id        = module.vpc.vpc_id
  subnet_ids    = module.vpc.private_subnets
  node_type     = "cache.t4g.small"
  allowed_sg_id = module.compute.task_sg_id
}

module "edge" {
  source     = "../../modules/edge"
  name       = local.name
  alb_dns    = module.compute.alb_dns
  enable_waf = true
}

module "observability" {
  source       = "../../modules/observability"
  name         = local.name
  cluster_name = module.compute.cluster_name
}
