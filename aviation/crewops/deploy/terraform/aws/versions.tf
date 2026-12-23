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

  # Keep state in S3 with native locking. Fill in and uncomment before the first apply.
  # backend "s3" {
  #   bucket       = "<state-bucket>"
  #   key          = "crewops/terraform.tfstate"
  #   region       = "us-east-1"
  #   use_lockfile = true
  # }
}

provider "aws" {
  region = var.region

  default_tags {
    tags = local.tags
  }
}
