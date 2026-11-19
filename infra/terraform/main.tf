# MediDoc on AWS: ECS Fargate behind an ALB, RDS PostgreSQL (pgvector), S3 for source
# documents, Secrets Manager, CloudWatch Logs, everything encrypted with a customer-
# managed KMS key. See README.md in this directory. Validated in CI; never applied here.

provider "aws" {
  region = var.region

  default_tags {
    tags = {
      Project     = var.project
      Environment = var.environment
      ManagedBy   = "terraform"
      DataClass   = "phi"
    }
  }
}

data "aws_availability_zones" "available" {
  state = "available"
}

data "aws_caller_identity" "current" {}

locals {
  name       = "${var.project}-${var.environment}"
  account_id = data.aws_caller_identity.current.account_id
  azs        = slice(data.aws_availability_zones.available.names, 0, var.az_count)
  services   = ["ai-service", "gateway", "web"]
}
