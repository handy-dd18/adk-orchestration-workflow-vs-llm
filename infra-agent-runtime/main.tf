terraform {
  required_version = ">= 1.9"
  required_providers {
    google = {
      source  = "hashicorp/google"
      version = ">= 7.0, < 8.0"
    }
    random = {
      source  = "hashicorp/random"
      version = ">= 3.6"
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

variable "tester" {
  type        = string
  description = "Member that may act as each service account, to try what it must not be able to do."
}

variable "agent_urls" {
  type        = map(string)
  default     = {}
  description = "Role => A2A URL. Empty until the agents exist; the workflow is created after them."
}

variable "workflow_file" {
  type    = string
  default = "main.yaml"
}

locals {
  prefix = "exp2ar"
  roles  = ["triage", "order", "policy", "draft", "review", "orchestrator"]

  # What every agent needs to run at all. None of these lets it call another agent or read data.
  agent_roles = {
    model   = google_project_iam_custom_role.model_caller.name
    usage   = "roles/serviceusage.serviceUsageConsumer"
    logs    = "roles/logging.logWriter"
    metrics = "roles/monitoring.metricWriter"
    traces  = "roles/cloudtrace.agent"
  }
  bindings = merge(
    { for p in setproduct(local.roles, keys(local.agent_roles)) :
    "${p[0]}/${p[1]}" => { account = p[0], role = local.agent_roles[p[1]] } },
    { "workflow/logs" = { account = "workflow", role = "roles/logging.logWriter" } },
  )
  readers = { orders = "order", policies = "policy" }
}

# Only the APIs that were off before this experiment. The two depend on each other.
resource "google_project_service" "workflows" {
  for_each                   = toset(["workflows.googleapis.com", "workflowexecutions.googleapis.com"])
  service                    = each.value
  disable_on_destroy         = false # turned off together by hand, see the design
  disable_dependent_services = false
}

resource "google_service_account" "account" {
  for_each     = toset(concat(local.roles, ["workflow"]))
  account_id   = "${local.prefix}-${each.key}"
  display_name = "${local.prefix} ${each.key}"
}

resource "google_project_iam_custom_role" "model_caller" {
  role_id     = "${local.prefix}_model_caller"
  title       = "exp2ar model caller"
  permissions = ["aiplatform.endpoints.predict"]
}

# Granted on each called agent by deploy.py, not here: the provider has no resource for it.
resource "google_project_iam_custom_role" "agent_invoker" {
  role_id     = "${local.prefix}_agent_invoker"
  title       = "exp2ar agent invoker"
  permissions = ["aiplatform.reasoningEngines.get", "aiplatform.reasoningEngines.query"]
}

resource "google_project_iam_member" "account" {
  for_each = local.bindings
  project  = var.project_id
  role     = each.value.role
  member   = google_service_account.account[each.value.account].member
}

resource "google_service_account_iam_member" "tester" {
  for_each           = google_service_account.account
  service_account_id = each.value.name
  role               = "roles/iam.serviceAccountTokenCreator"
  member             = var.tester
}

resource "random_id" "bucket" {
  byte_length = 3
}

resource "google_storage_bucket" "bucket" {
  for_each                    = toset(["orders", "policies", "staging"])
  name                        = "${local.prefix}-${each.key}-${random_id.bucket.hex}"
  location                    = var.region
  uniform_bucket_level_access = true
  force_destroy               = true
}

resource "google_storage_bucket_iam_member" "reader" {
  for_each = local.readers
  bucket   = google_storage_bucket.bucket[each.key].name
  role     = "roles/storage.objectViewer"
  member   = google_service_account.account[each.value].member
}

resource "google_workflows_workflow" "main" {
  count               = length(var.agent_urls) > 0 ? 1 : 0
  name                = "${local.prefix}-main"
  region              = var.region
  service_account     = google_service_account.account["workflow"].id
  source_contents     = file("${path.module}/../workflow-agent-runtime/${var.workflow_file}")
  user_env_vars       = { for role, url in var.agent_urls : "${upper(role)}_URL" => url }
  deletion_protection = false
  depends_on          = [google_project_service.workflows]
}

output "accounts" {
  value = { for k, v in google_service_account.account : k => v.email }
}

output "buckets" {
  value = { for k, v in google_storage_bucket.bucket : k => v.name }
}

output "invoker_role" {
  value = google_project_iam_custom_role.agent_invoker.name
}
