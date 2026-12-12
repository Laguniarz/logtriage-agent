variable "region" {
  description = "AWS region. Frankfurt, so customer data stays in the EU."
  type        = string
  default     = "eu-central-1"
}

variable "project" {
  description = "Resource name prefix."
  type        = string
  default     = "logtriage"
}

variable "image_tag" {
  description = "Tag obrazu w ECR. Pusty przy pierwszym uruchomieniu (wtedy Lambda nie powstaje)."
  type        = string
  default     = ""
}

variable "model" {
  description = "Model Claude do klasyfikacji (wynik ewaluacji: Haiku wystarcza)."
  type        = string
  default     = "claude-haiku-5-5"
}

variable "max_incidents_per_file" {
  description = "Max incidents per file: a cost guard against huge files."
  type        = number
  default     = 50
}

variable "retention_days" {
  description = "Days after which S3 files and logs are deleted (data minimisation)."
  type        = number
  default     = 14
}

variable "monthly_budget_usd" {
  description = "Monthly AWS budget; an e-mail is sent when it is exceeded."
  type        = number
  default     = 5
}

variable "alert_email" {
  description = "E-mail address for budget alerts."
  type        = string
}
