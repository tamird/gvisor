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

variable "executor_payload" {
  description = "Private Compute Engine image and SHA-256 of the executor it contains."
  type = object({
    image  = string
    sha256 = string
  })
  default = null

  validation {
    condition     = var.executor_payload == null ? true : can(regex("^[0-9a-f]{64}$", var.executor_payload.sha256))
    error_message = "The executor payload requires a lowercase SHA-256 digest."
  }
}

variable "workers" {
  description = "At most one worker per device profile. An empty map creates no workers."
  type = map(object({
    zone                 = string
    boot_image           = string
    service_account      = string
    kernel_release       = string
    nvidia_driver        = optional(string, "")
    executor_key_version = string
  }))
  default = {}

  validation {
    condition = alltrue([
      for profile, worker in var.workers :
      contains(["kvm", "gpu"], profile) &&
      can(regex("^projects/[^/]+/global/images/[^/]+$", worker.boot_image)) &&
      can(regex("^[0-9][0-9A-Za-z.+_-]*$", worker.kernel_release)) &&
      (profile == "gpu" ? can(regex("^[0-9]+[.][0-9]+[.][0-9]+$", worker.nvidia_driver)) : worker.nvidia_driver == "") &&
      can(regex("^projects/[^/]+/secrets/[^/]+/versions/[1-9][0-9]*$", worker.executor_key_version))
    ])
    error_message = "Pin the image and kernel release for each profile, the driver version for GPU, and the numbered secret version."
  }

  validation {
    condition = (
      length(distinct([for worker in var.workers : worker.executor_key_version])) == length(var.workers) &&
      length(distinct([for worker in var.workers : worker.service_account])) == length(var.workers)
    )
    error_message = "Each device profile needs its own executor key and worker service account."
  }
}

locals {
  machine_types = {
    kvm = "n2-standard-4"
    gpu = "g2-standard-4"
  }
  pools = {
    for profile, worker in var.workers : profile => "gvisor-${profile}-${substr(sha256(jsonencode({
      machine_type   = local.machine_types[profile]
      boot_image     = worker.boot_image
      kernel_release = worker.kernel_release
      nvidia_driver  = worker.nvidia_driver
      executor       = var.executor_payload
      policy         = filesha256("${path.module}/oci.apparmor")
      startup        = filesha256("${path.module}/start-worker.sh")
    })), 0, 24)}"
  }
}

output "device_pools" {
  description = "Versioned BuildBuddy pools for Bazel test actions."
  value       = local.pools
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

resource "google_compute_instance_template" "worker" {
  for_each     = var.workers
  project      = var.project
  name_prefix  = "gvisor-rbe-pilot-${each.key}-"
  machine_type = local.machine_types[each.key]

  disk {
    boot         = true
    auto_delete  = true
    source_image = each.value.boot_image
  }

  # Compute Engine only auto-deletes disks attached in read-write mode.
  # Startup mounts the ISO filesystem read-only and unmounts it before registration.
  disk {
    auto_delete  = true
    device_name  = "executor-payload"
    mode         = "READ_WRITE"
    source_image = var.executor_payload.image
  }

  network_interface {
    subnetwork = data.google_compute_subnetwork.pilot[0].self_link
  }

  service_account {
    email  = each.value.service_account
    scopes = ["cloud-platform"]
  }

  metadata_startup_script = file("${path.module}/start-worker.sh")

  metadata = {
    block-project-ssh-keys     = "TRUE"
    gvisor-rbe-kernel-release  = each.value.kernel_release
    gvisor-rbe-nvidia-driver   = each.value.nvidia_driver
    gvisor-rbe-profile         = each.key
    gvisor-rbe-pool            = local.pools[each.key]
    gvisor-rbe-key-version     = each.value.executor_key_version
    gvisor-rbe-aa-policy       = file("${path.module}/oci.apparmor")
    gvisor-rbe-executor-sha256 = var.executor_payload.sha256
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

  lifecycle {
    create_before_destroy = true

    precondition {
      condition     = can(regex("^projects/${var.project}/global/images/[^/]+$", var.executor_payload.image))
      error_message = "Set executor_payload to a pinned image in the pilot project and its executor digest."
    }
  }
}

resource "google_compute_instance_from_template" "worker" {
  for_each                 = var.workers
  project                  = var.project
  name                     = "gvisor-rbe-pilot-${each.key}"
  zone                     = each.value.zone
  source_instance_template = google_compute_instance_template.worker[each.key].self_link_unique

  # Register with BuildBuddy through NAT without a public VM address.
  depends_on = [google_compute_router_nat.pilot]
}
