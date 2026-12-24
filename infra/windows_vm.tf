# A Windows machine for testing the app by hand. It is reachable only over
# remote desktop (RDP) through Identity-Aware Proxy (IAP), and only by the
# members of the developers' group.

# The instance has a network of its own because the project's default network
# may carry a firewall rule that opens RDP to the whole internet.
resource "google_compute_network" "windows" {
  name                    = "windows-test"
  auto_create_subnetworks = false
}

resource "google_compute_subnetwork" "windows" {
  name          = "windows-test"
  network       = google_compute_network.windows.id
  region        = var.region
  ip_cidr_range = "10.0.0.0/24"
}

# This is the only ingress rule of the network. 35.235.240.0/20 is the range
# that IAP forwards TCP connections from.
resource "google_compute_firewall" "rdp_from_iap" {
  name          = "windows-test-rdp-from-iap"
  network       = google_compute_network.windows.id
  direction     = "INGRESS"
  source_ranges = ["35.235.240.0/20"]
  target_tags   = ["windows-test"]

  allow {
    protocol = "tcp"
    ports    = ["3389"]
  }
}

# IAP lets a member of the group open a tunnel to the instance. Starting and
# stopping the instance and setting a Windows password are covered by the
# writer role that the developers have on the project.
resource "google_project_iam_member" "developers_tunnel" {
  project = var.project_id
  role    = "roles/iap.tunnelResourceAccessor"
  member  = "group:${var.developers_group}"
}

# The instance is stopped every evening, in case somebody forgot to stop it.
# Nothing starts it again: `make winvm-connect` does that.
resource "google_compute_resource_policy" "daily_stop" {
  name   = "windows-test-daily-stop"
  region = var.region

  instance_schedule_policy {
    time_zone = var.stop_time_zone
    vm_stop_schedule {
      schedule = var.stop_schedule
    }
  }
}

# Compute Engine applies an instance schedule as its service agent, which has
# no permission to start or stop an instance until it is granted one.
resource "google_project_iam_custom_role" "instance_schedule" {
  role_id     = "instanceSchedule"
  title       = "Instance schedule"
  description = "Lets the Compute Engine service agent apply an instance schedule."
  permissions = ["compute.instances.start", "compute.instances.stop"]
}

resource "google_project_iam_member" "instance_schedule" {
  project = var.project_id
  role    = google_project_iam_custom_role.instance_schedule.id
  member  = "serviceAccount:service-${data.google_project.this.number}@compute-system.iam.gserviceaccount.com"
}

resource "google_compute_instance" "windows" {
  name         = var.vm_name
  zone         = var.zone
  machine_type = var.machine_type
  tags         = ["windows-test"]

  boot_disk {
    initialize_params {
      # Google Cloud offers no Windows 10 or 11 image, only Windows Server.
      image = "windows-cloud/windows-2025"
      size  = var.disk_size_gb
      type  = "pd-balanced"
    }
  }

  network_interface {
    subnetwork = google_compute_subnetwork.windows.id
    # An external address gives the instance its way out to the internet: the
    # builds, the WebView2 installer and the models. The firewall lets nothing
    # in through it.
    access_config {}
  }

  metadata = {
    windows-startup-script-ps1 = file("${path.module}/startup.ps1")
    # The commands that startup.ps1 puts on the instance download from these two.
    builds-url    = local.builds_url
    corpus-bucket = google_storage_bucket.corpus_public.name
  }

  resource_policies         = [google_compute_resource_policy.daily_stop.id]
  allow_stopping_for_update = true

  lifecycle {
    # `gcloud compute reset-windows-password` hands the new account to the
    # instance through this metadata key.
    ignore_changes = [metadata["windows-keys"]]
  }

  depends_on = [google_project_iam_member.instance_schedule]
}
