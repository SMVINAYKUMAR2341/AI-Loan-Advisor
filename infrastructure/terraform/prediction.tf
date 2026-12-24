# Deliberately disabled until an immutable image and authenticated gateway are available.
variable "prediction_service" {
  description = "Private inference revision. Set only after capacity and model review."
  type = object({
    image           = string
    gateway_account = string
    min_instances   = optional(number, 1)
    max_instances   = optional(number, 10)
  })
  default = null
  validation {
    condition = var.prediction_service == null ? true : (
      can(regex("@sha256:[0-9a-f]{64}$", var.prediction_service.image)) &&
      can(regex("^[a-zA-Z0-9.-]+@[a-zA-Z0-9.-]+[.]gserviceaccount[.]com$", var.prediction_service.gateway_account)) &&
      var.prediction_service.min_instances >= 0 &&
      var.prediction_service.max_instances >= 1 &&
      floor(var.prediction_service.min_instances) == var.prediction_service.min_instances &&
      floor(var.prediction_service.max_instances) == var.prediction_service.max_instances &&
      var.prediction_service.min_instances <= var.prediction_service.max_instances
    )
    error_message = "Supply a digest-pinned image, gateway service account email and valid scaling limits."
  }
}

locals {
  prediction_active  = 2
  prediction_waiting = 4
  prediction         = var.prediction_service == null ? {} : { active = var.prediction_service }
}

resource "google_service_account" "prediction" {
  for_each     = local.prediction
  account_id   = "loanadvisor-scoring"
  display_name = "Stateless inference without database access"
}

resource "google_cloud_run_v2_service" "prediction" {
  for_each            = local.prediction
  name                = "loanadvisor-scoring"
  location            = var.region
  ingress             = "INGRESS_TRAFFIC_INTERNAL_ONLY"
  deletion_protection = true

  template {
    service_account                  = google_service_account.prediction[each.key].email
    max_instance_request_concurrency = local.prediction_active + local.prediction_waiting
    timeout                          = "20s"
    scaling {
      min_instance_count = each.value.min_instances
      max_instance_count = each.value.max_instances
    }
    containers {
      image   = each.value.image
      command = ["python"]
      args    = ["-m", "uvicorn", "prediction_main:app", "--host", "0.0.0.0", "--port", "8080", "--workers", "1", "--no-access-log"]
      ports {
        container_port = 8080
      }
      resources {
        limits            = { cpu = "2", memory = "2Gi" }
        startup_cpu_boost = true
      }
      dynamic "env" {
        for_each = {
          PREDICTION_MAX_CONCURRENCY           = tostring(local.prediction_active)
          PREDICTION_MAX_WAITING               = tostring(local.prediction_waiting)
          PREDICTION_QUEUE_TIMEOUT_SECONDS     = "0.5"
          PREDICTION_EXECUTION_TIMEOUT_SECONDS = "10"
          OMP_NUM_THREADS                      = "1"
          OPENBLAS_NUM_THREADS                 = "1"
          MKL_NUM_THREADS                      = "1"
        }
        content {
          name  = env.key
          value = env.value
        }
      }
      startup_probe {
        http_get {
          path = "/health"
        }
        period_seconds    = 5
        timeout_seconds   = 3
        failure_threshold = 24
      }
      liveness_probe {
        http_get {
          path = "/health"
        }
        period_seconds    = 15
        timeout_seconds   = 5
        failure_threshold = 4
      }
    }
  }
}

resource "google_cloud_run_v2_service_iam_member" "gateway" {
  for_each = local.prediction
  location = var.region
  name     = google_cloud_run_v2_service.prediction[each.key].name
  role     = "roles/run.invoker"
  member   = "serviceAccount:${each.value.gateway_account}"
}

output "private_prediction_uri" {
  value = try(google_cloud_run_v2_service.prediction["active"].uri, null)
}
