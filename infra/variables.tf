# The Makefile passes every variable that has no default.

variable "project_id" {
  type = string
}

variable "region" {
  type = string
}

variable "zone" {
  type = string
}

variable "vm_name" {
  type        = string
  description = "Name of the Windows instance. The winvm-* targets of the Makefile address the instance by this name."
}

variable "developers_group" {
  type        = string
  description = "Email address of the Google group whose members may connect to the Windows instance."
}

variable "github_repository" {
  type        = string
  description = "The GitHub repository, as owner/name, whose workflows may write to the builds bucket."
}

variable "corpus_public_bucket" {
  type        = string
  description = "Name of the public bucket that holds the recordings of the public test cases."
}

variable "corpus_private_bucket" {
  type        = string
  description = "Name of the bucket that holds the private test cases."
}

variable "machine_type" {
  type    = string
  default = "e2-standard-4"
}

variable "disk_size_gb" {
  type    = number
  default = 80
}

variable "stop_schedule" {
  type        = string
  default     = "0 20 * * *"
  description = "Cron expression for the time at which the Windows instance is stopped every day."
}

variable "stop_time_zone" {
  type    = string
  default = "America/Los_Angeles"
}

variable "builds_kept_days" {
  type        = number
  default     = 30
  description = "Age in days at which a published build is deleted."
}
