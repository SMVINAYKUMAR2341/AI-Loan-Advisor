resource "google_compute_global_address" "sql" {
  count         = var.enable_database ? 1 : 0
  name          = "${var.cluster_name}-sql-range"
  purpose       = "VPC_PEERING"
  address_type  = "INTERNAL"
  prefix_length = 20
  network       = google_compute_network.main.id
}

resource "google_service_networking_connection" "sql" {
  count                   = var.enable_database ? 1 : 0
  network                 = google_compute_network.main.id
  service                 = "servicenetworking.googleapis.com"
  reserved_peering_ranges = [google_compute_global_address.sql[0].name]
}

resource "google_sql_database_instance" "postgres" {
  count               = var.enable_database ? 1 : 0
  name                = "${var.cluster_name}-postgres"
  region              = var.region
  database_version    = "POSTGRES_16"
  deletion_protection = true
  depends_on          = [google_service_networking_connection.sql]

  settings {
    edition                     = "ENTERPRISE"
    tier                        = var.database_tier
    availability_type           = "REGIONAL"
    disk_type                   = "PD_SSD"
    disk_autoresize             = true
    deletion_protection_enabled = true

    backup_configuration {
      enabled                        = true
      point_in_time_recovery_enabled = true
    }

    ip_configuration {
      ipv4_enabled       = false
      private_network    = google_compute_network.main.id
      allocated_ip_range = google_compute_global_address.sql[0].name
      ssl_mode           = "ENCRYPTED_ONLY"
    }
  }
}

resource "google_sql_database" "app" {
  count           = var.enable_database ? 1 : 0
  name            = "loan_advisor"
  instance        = google_sql_database_instance.postgres[0].name
  deletion_policy = "PREVENT"
}

resource "google_artifact_registry_repository" "images" {
  count         = var.enable_registry ? 1 : 0
  location      = var.region
  repository_id = "${var.cluster_name}-images"
  format        = "DOCKER"
}

resource "google_artifact_registry_repository_iam_member" "pull" {
  count      = var.enable_registry ? 1 : 0
  location   = var.region
  repository = google_artifact_registry_repository.images[0].repository_id
  role       = "roles/artifactregistry.reader"
  member     = "serviceAccount:${google_service_account.nodes.email}"
}

resource "google_storage_bucket" "objects" {
  count                       = var.storage_bucket_name == null ? 0 : 1
  name                        = var.storage_bucket_name
  location                    = var.region
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"
  force_destroy               = false
}

output "image_registry" {
  value = var.enable_registry ? "${var.region}-docker.pkg.dev/${var.project_id}/${google_artifact_registry_repository.images[0].repository_id}" : null
}

output "database_host" {
  value = var.enable_database ? google_sql_database_instance.postgres[0].private_ip_address : null
}

output "storage_bucket" {
  value = one(google_storage_bucket.objects[*].name)
}

output "database_name" {
  value = one(google_sql_database.app[*].name)
}

locals {
  filestore_class = "${var.cluster_name}-filestore-rwx"
}

output "storage_class" {
  description = "Apply storage_class_manifest before creating claims."
  value       = local.filestore_class
  depends_on  = [google_container_cluster.main]
}

output "storage_class_manifest" {
  description = "Apply with kubectl from the authorized network. Each bound claim provisions a billable Filestore instance."
  value = yamlencode({
    apiVersion  = "storage.k8s.io/v1"
    kind        = "StorageClass"
    metadata    = { name = local.filestore_class }
    provisioner = "filestore.csi.storage.gke.io"
    parameters = {
      tier    = "standard"
      network = google_compute_network.main.name
    }
    allowVolumeExpansion = true
    reclaimPolicy        = "Retain"
    volumeBindingMode    = "WaitForFirstConsumer"
  })
  depends_on = [google_container_cluster.main]
}
