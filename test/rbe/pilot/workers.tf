terraform {
  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "7.21.0"
    }
  }
}

variable "project" {
  type        = string
  description = "GCP project approved for the isolated pilot."
}

variable "subnet" {
  description = "Existing private subnet shared by both pilot workers."
  type = object({
    name   = string
    region = string
  })
}

variable "workers" {
  description = "At most one worker per device profile. An empty map creates no workers."
  type = map(object({
    zone                 = string
    boot_image           = string
    service_account      = string
    executor_key_version = string
  }))
  default = {}

  validation {
    condition = alltrue([
      for profile, worker in var.workers :
      contains(["kvm", "gpu"], profile) &&
      can(regex("^projects/[^/]+/global/images/[^/]+$", worker.boot_image)) &&
      can(regex("^projects/[^/]+/secrets/[^/]+/versions/[1-9][0-9]*$", worker.executor_key_version))
    ])
    error_message = "Use kvm or gpu profiles with explicit image names and numbered secret versions."
  }

  validation {
    condition = (
      length(distinct([for worker in var.workers : worker.executor_key_version])) == length(var.workers) &&
      length(distinct([for worker in var.workers : worker.service_account])) == length(var.workers)
    )
    error_message = "Each device profile needs its own executor key and worker service account."
  }
}

data "google_compute_subnetwork" "pilot" {
  count   = length(var.workers) == 0 ? 0 : 1
  project = var.project
  name    = var.subnet.name
  region  = var.subnet.region
}

resource "google_compute_router" "pilot" {
  count   = length(data.google_compute_subnetwork.pilot)
  project = var.project
  name    = "gvisor-rbe-pilot"
  region  = var.subnet.region
  network = data.google_compute_subnetwork.pilot[0].network
}

resource "google_compute_router_nat" "pilot" {
  count   = length(google_compute_router.pilot)
  project = var.project
  name    = "gvisor-rbe-pilot"
  region  = var.subnet.region
  router  = google_compute_router.pilot[0].name

  nat_ip_allocate_option             = "AUTO_ONLY"
  source_subnetwork_ip_ranges_to_nat = "LIST_OF_SUBNETWORKS"

  subnetwork {
    name                    = data.google_compute_subnetwork.pilot[0].self_link
    source_ip_ranges_to_nat = ["PRIMARY_IP_RANGE"]
  }
}

resource "google_compute_instance" "worker" {
  for_each     = var.workers
  project      = var.project
  name         = "gvisor-rbe-pilot-${each.key}"
  zone         = each.value.zone
  machine_type = each.key == "kvm" ? "n2-standard-4" : "g2-standard-4"

  boot_disk {
    auto_delete = true
    initialize_params {
      image = each.value.boot_image
    }
  }

  # Register with BuildBuddy through NAT without a public VM address.
  depends_on = [google_compute_router_nat.pilot]

  network_interface {
    subnetwork = data.google_compute_subnetwork.pilot[0].self_link
  }

  service_account {
    email  = each.value.service_account
    scopes = ["cloud-platform"]
  }

  metadata_startup_script = file("${path.module}/start-worker.sh")

  metadata = {
    block-project-ssh-keys = "TRUE"
    gvisor-rbe-pool        = "gvisor-${each.key}"
    gvisor-rbe-key-version = each.value.executor_key_version
  }

  dynamic "advanced_machine_features" {
    for_each = each.key == "kvm" ? [1] : []
    content {
      enable_nested_virtualization = true
    }
  }

  scheduling {
    automatic_restart           = false
    instance_termination_action = "DELETE"
    on_host_maintenance         = "TERMINATE"
    preemptible                 = true
    provisioning_model          = "SPOT"

    max_run_duration {
      seconds = 7200
    }
  }
}
