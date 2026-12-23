# The team's infrastructure in Google Cloud: a Windows machine for testing the
# app over remote desktop (windows_vm.tf), and the public bucket that CI
# publishes each build to (builds.tf). README.md says how to use both.

terraform {
  required_version = ">= 1.5"
  # The state is kept in a bucket of the project. `make tf-init` names it.
  backend "gcs" {
    prefix = "alumenans"
  }
  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "~> 8.1"
    }
  }
}

provider "google" {
  project = var.project_id
  region  = var.region
  # API requests are charged to this project's quota. Without these two lines
  # they are charged to the quota project of whoever runs Terraform, where the
  # APIs may be disabled.
  user_project_override = true
  billing_project       = var.project_id
}

data "google_project" "this" {}
