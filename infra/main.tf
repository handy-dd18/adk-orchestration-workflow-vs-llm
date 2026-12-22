terraform {
  required_version = ">= 1.9"
  required_providers {
    google = {
      source  = "hashicorp/google"
      version = ">= 7.0, < 8.0"
    }
  }
}

provider "google" {
  project               = var.project_id
  region                = var.region
  billing_project       = var.project_id
  user_project_override = true
}

variable "project_id" {
  type        = string
  description = "Set with TF_VAR_project_id. Not committed."
}

variable "region" {
  type    = string
  default = "us-central1"
}

variable "model" {
  type        = string
  default     = "gemini-3.5-flash-lite"
  description = "\"stub\" gives fixed replies without calling a model."
}

variable "image_tag" {
  type    = string
  default = "v1"
}

locals {
  image = "${var.region}-docker.pkg.dev/${var.project_id}/${google_artifact_registry_repository.images.repository_id}/app:${var.image_tag}"
  roles = {
    workflow    = ["roles/logging.logWriter"]
    coordinator = ["roles/aiplatform.user", "roles/cloudtrace.agent"]
    steps       = ["roles/aiplatform.user", "roles/cloudtrace.agent"]
  }
  role_pairs = merge([
    for name, roles in local.roles : { for role in roles : "${name}:${role}" => { name = name, role = role } }
  ]...)
}

# Only the APIs that were off before this experiment. Destroy turns them off again.
resource "google_project_service" "workflows" {
  for_each           = toset(["workflows.googleapis.com", "workflowexecutions.googleapis.com"])
  service            = each.value
  disable_on_destroy = true
  # The two depend on each other, so neither can be turned off alone.
  disable_dependent_services = true
}

resource "google_artifact_registry_repository" "images" {
  repository_id = "exp2-images"
  location      = var.region
  format        = "DOCKER"
}

resource "google_service_account" "runtime" {
  for_each     = local.roles
  account_id   = "exp2-${each.key}"
  display_name = "exp2 ${each.key}"
}

resource "google_project_iam_member" "runtime" {
  for_each = local.role_pairs
  project  = var.project_id
  role     = each.value.role
  member   = google_service_account.runtime[each.value.name].member
}

resource "google_cloud_run_v2_service" "steps" {
  name                = "exp2-steps"
  location            = var.region
  deletion_protection = false

  template {
    service_account                  = google_service_account.runtime["steps"].email
    timeout                          = "120s"
    max_instance_request_concurrency = 80
    scaling {
      min_instance_count = 0
      max_instance_count = 1 # call records and fault counters live in memory
    }
    containers {
      image = local.image
      resources {
        limits            = { cpu = "1", memory = "1Gi" }
        cpu_idle          = true
        startup_cpu_boost = true
      }
      dynamic "env" {
        for_each = {
          SERVICE              = "steps"
          MODEL                = var.model
          TRACING              = "true"
          GOOGLE_CLOUD_PROJECT = var.project_id
        }
        content {
          name  = env.key
          value = env.value
        }
      }
    }
  }
}

resource "google_cloud_run_v2_service" "coordinator" {
  name                = "exp2-coordinator"
  location            = var.region
  deletion_protection = false

  template {
    service_account                  = google_service_account.runtime["coordinator"].email
    timeout                          = "600s"
    max_instance_request_concurrency = 80
    scaling {
      min_instance_count = 0
      max_instance_count = 1
    }
    containers {
      image = local.image
      resources {
        limits            = { cpu = "1", memory = "1Gi" }
        cpu_idle          = true
        startup_cpu_boost = true
      }
      dynamic "env" {
        for_each = {
          SERVICE              = "coordinator"
          MODEL                = var.model
          TRACING              = "true"
          GOOGLE_CLOUD_PROJECT = var.project_id
          STEPS_URL            = google_cloud_run_v2_service.steps.uri
        }
        content {
          name  = env.key
          value = env.value
        }
      }
    }
  }
}

resource "google_cloud_run_v2_service_iam_member" "steps_invoker" {
  for_each = toset(["workflow", "coordinator"])
  name     = google_cloud_run_v2_service.steps.name
  location = var.region
  role     = "roles/run.invoker"
  member   = google_service_account.runtime[each.value].member
}

resource "google_workflows_workflow" "main" {
  name                = "exp2-main"
  region              = var.region
  service_account     = google_service_account.runtime["workflow"].id
  source_contents     = file("${path.module}/../workflow/main.yaml")
  call_log_level      = "LOG_ERRORS_ONLY"
  deletion_protection = false
  user_env_vars       = { STEPS_URL = google_cloud_run_v2_service.steps.uri }
  depends_on          = [google_project_service.workflows]
}

resource "google_workflows_workflow" "hybrid" {
  name                = "exp2-hybrid"
  region              = var.region
  service_account     = google_service_account.runtime["workflow"].id
  source_contents     = file("${path.module}/../workflow/hybrid.yaml")
  call_log_level      = "LOG_ERRORS_ONLY"
  deletion_protection = false
  user_env_vars       = { STEPS_URL = google_cloud_run_v2_service.steps.uri }
  depends_on          = [google_project_service.workflows]
}

output "steps_url" {
  value = google_cloud_run_v2_service.steps.uri
}

output "coordinator_url" {
  value = google_cloud_run_v2_service.coordinator.uri
}
