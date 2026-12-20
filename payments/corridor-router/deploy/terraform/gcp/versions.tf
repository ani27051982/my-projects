# Author: Animesh Kumar Dubey
terraform {
  required_version = ">= 1.6"

  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "~> 6.20"
    }

    google-beta = {
      source  = "hashicorp/google-beta"
      version = "~> 6.20"
    }

    random = {
      source  = "hashicorp/random"
      version = "~> 3.6"
    }
  }

  # Keep state in a GCS bucket. Fill in and uncomment before the first apply.
  # backend "gcs" {
  #   bucket = "<state-bucket>"
  #   prefix = "corridor-router"
  # }
}

provider "google" {
  project = var.project_id
  region  = var.region
}

provider "google-beta" {
  project = var.project_id
  region  = var.region
}
