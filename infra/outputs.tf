output "builds_url" {
  description = "Address under which the published builds are downloaded."
  value       = local.builds_url
}

output "workload_identity_provider" {
  description = "The value that the publish job of .github/workflows/ci.yml passes to google-github-actions/auth."
  value       = google_iam_workload_identity_pool_provider.github.name
}
