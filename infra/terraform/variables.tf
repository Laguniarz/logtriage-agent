variable "region" {
  description = "Region AWS. Frankfurt, żeby dane klienta zostały w UE."
  type        = string
  default     = "eu-central-1"
}

variable "project" {
  description = "Prefiks nazw zasobów."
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
  description = "Limit incydentów na plik: zabezpieczenie kosztów przed ogromnym plikiem."
  type        = number
  default     = 50
}

variable "retention_days" {
  description = "Po ilu dniach usuwać pliki z S3 i logi (minimalizacja danych)."
  type        = number
  default     = 14
}

variable "monthly_budget_usd" {
  description = "Miesięczny budżet AWS, po przekroczeniu którego przychodzi e-mail."
  type        = number
  default     = 5
}

variable "alert_email" {
  description = "Adres e-mail na alerty budżetu."
  type        = string
}
