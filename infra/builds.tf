# The builds that CI publishes: the Windows installer and the macOS app of
# every commit that passed CI. Anyone can download them by address, as anyone
# can build them from the public repository.

locals {
  builds_url = "https://storage.googleapis.com/${google_storage_bucket.builds.name}"
}

resource "google_storage_bucket" "builds" {
  name                        = "${var.project_id}-builds"
  location                    = var.region
  uniform_bucket_level_access = true
  # Every object in the bucket can be built again.
  force_destroy = true

  lifecycle_rule {
    condition {
      age = var.builds_kept_days
    }
    action {
      type = "Delete"
    }
  }
}

resource "google_storage_bucket_iam_member" "builds_public" {
  bucket = google_storage_bucket.builds.name
  role   = "roles/storage.objectViewer"
  member = "allUsers"
}

# Workload identity federation lets a workflow of the repository act in Google
# Cloud with the token that GitHub issues to it, so no key is stored in GitHub.
resource "google_iam_workload_identity_pool" "github" {
  workload_identity_pool_id = "github"
  display_name              = "GitHub Actions"
}

resource "google_iam_workload_identity_pool_provider" "github" {
  workload_identity_pool_id          = google_iam_workload_identity_pool.github.workload_identity_pool_id
  workload_identity_pool_provider_id = "github-actions"

  attribute_mapping = {
    "google.subject"       = "assertion.sub"
    "attribute.repository" = "assertion.repository"
  }
  attribute_condition = "assertion.repository == \"${var.github_repository}\""

  oidc {
    issuer_uri = "https://token.actions.githubusercontent.com"
  }
}

# The workflows of the repository may write objects to the builds bucket and
# overwrite them. They may do nothing else in the project.
resource "google_storage_bucket_iam_member" "builds_publisher" {
  bucket = google_storage_bucket.builds.name
  role   = "roles/storage.objectUser"
  member = "principalSet://iam.googleapis.com/${google_iam_workload_identity_pool.github.name}/attribute.repository/${var.github_repository}"
}
