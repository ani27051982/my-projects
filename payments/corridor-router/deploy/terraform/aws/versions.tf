# Author: Animesh Kumar Dubey
terraform {
  required_version = ">= 1.6"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.80"
    }

    random = {
      source  = "hashicorp/random"
      version = "~> 3.6"
    }
  }

  # Keep state in S3 with locking. Fill in and uncomment before the first apply.
  # backend "s3" {
  #   bucket       = "<state-bucket>"
  #   key          = "corridor-router/terraform.tfstate"
  #   region       = "ap-south-1"
  #   use_lockfile = true
  # }
}

provider "aws" {
  region = var.region

  default_tags {
    tags = local.tags
  }
}
