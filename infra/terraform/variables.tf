variable "project" {
  description = "Project name, used as a prefix for resource names."
  type        = string
  default     = "medidoc"
}

variable "environment" {
  description = "Deployment environment (e.g. staging, prod)."
  type        = string
  default     = "prod"
}

variable "region" {
  description = "AWS region. Use a region where all services in use are HIPAA eligible."
  type        = string
  default     = "us-east-1"
}

variable "vpc_cidr" {
  description = "CIDR block of the VPC."
  type        = string
  default     = "10.20.0.0/16"
}

variable "az_count" {
  description = "Number of availability zones (>= 2 for high availability)."
  type        = number
  default     = 2

  validation {
    condition     = var.az_count >= 2 && var.az_count <= 3
    error_message = "az_count must be 2 or 3."
  }
}

variable "app_hostname" {
  description = "Public hostname of the web app, e.g. app.medidoc.example.com."
  type        = string
}

variable "api_hostname" {
  description = "Public hostname of the gateway API, e.g. api.medidoc.example.com."
  type        = string
}

variable "certificate_arn" {
  description = "ACM certificate covering app_hostname and api_hostname (TLS terminates at the ALB)."
  type        = string
}

variable "image_tag" {
  description = "Image tag deployed for all services (ECR tags are immutable)."
  type        = string
  default     = "v0.1.0"
}

variable "desired_count" {
  description = "Tasks per service (>= 2 spreads tasks across AZs)."
  type        = number
  default     = 2
}

variable "ai_service_cpu" {
  description = "Fargate CPU units for the AI service (OCR is CPU-bound)."
  type        = number
  default     = 1024
}

variable "ai_service_memory" {
  description = "Fargate memory (MiB) for the AI service."
  type        = number
  default     = 2048
}

variable "gateway_cpu" {
  description = "Fargate CPU units for the gateway."
  type        = number
  default     = 256
}

variable "gateway_memory" {
  description = "Fargate memory (MiB) for the gateway."
  type        = number
  default     = 512
}

variable "web_cpu" {
  description = "Fargate CPU units for the web app."
  type        = number
  default     = 256
}

variable "web_memory" {
  description = "Fargate memory (MiB) for the web app."
  type        = number
  default     = 512
}

variable "llm_provider" {
  description = "\"azure\" (Azure OpenAI under a BAA) for real PHI; \"openai\" only with synthetic data."
  type        = string
  default     = "azure"

  validation {
    condition     = contains(["azure", "openai"], var.llm_provider)
    error_message = "llm_provider must be \"azure\" or \"openai\"."
  }
}

variable "azure_openai_endpoint" {
  description = "Azure OpenAI endpoint when llm_provider = \"azure\"."
  type        = string
  default     = ""
}

variable "chat_model" {
  description = "Chat model (deployment name on Azure)."
  type        = string
  default     = "gpt-4o-mini"
}

variable "embedding_model" {
  description = "Embedding model (deployment name on Azure); must produce 1536-dim vectors."
  type        = string
  default     = "text-embedding-3-small"
}

variable "db_instance_class" {
  description = "RDS instance class."
  type        = string
  default     = "db.t4g.medium"
}

variable "db_allocated_storage" {
  description = "Initial RDS storage in GiB (autoscaling up to 4x)."
  type        = number
  default     = 50
}

variable "db_multi_az" {
  description = "Run RDS as Multi-AZ (synchronous standby in a second AZ)."
  type        = bool
  default     = true
}

variable "db_backup_retention_days" {
  description = "Automated backup retention for RDS."
  type        = number
  default     = 14
}

variable "log_retention_days" {
  description = "CloudWatch log retention. Audit-relevant logs are kept >= 1 year here and archived longer per policy."
  type        = number
  default     = 365
}

variable "document_retention_days" {
  description = "Days before source documents expire from S3 (set per medical-records retention law)."
  type        = number
  default     = 2555 # ~7 years
}
