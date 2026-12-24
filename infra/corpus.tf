# The two buckets of the test corpus (tests/corpus/README.md). The public one
# holds the recordings of the public cases. The private one holds the private
# cases whole, and it is their only copy outside the developers' machines.

resource "google_storage_bucket" "corpus_public" {
  name                        = var.corpus_public_bucket
  location                    = var.region
  uniform_bucket_level_access = true

  lifecycle {
    prevent_destroy = true
  }
}

resource "google_storage_bucket_iam_member" "corpus_public_readers" {
  bucket = google_storage_bucket.corpus_public.name
  role   = "roles/storage.objectViewer"
  member = "allUsers"
}

# The private bucket grants nothing of its own: the developers reach it
# through their role on the project.
resource "google_storage_bucket" "corpus_private" {
  name                        = var.corpus_private_bucket
  location                    = var.region
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"

  # An overwritten or deleted file can be brought back.
  versioning {
    enabled = true
  }

  lifecycle {
    prevent_destroy = true
  }
}
