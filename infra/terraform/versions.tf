terraform {
  required_version = ">= 1.10.0"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
    random = {
      source  = "hashicorp/random"
      version = "~> 3.6"
    }
  }

  # Remote state (uncomment for real use). State contains generated secrets, so it must
  # live in an encrypted, access-controlled bucket with locking.
  # backend "s3" {
  #   bucket       = "medidoc-terraform-state-<account-id>"
  #   key          = "medidoc/prod/terraform.tfstate"
  #   region       = "us-east-1"
  #   encrypt      = true
  #   kms_key_id   = "alias/medidoc-terraform-state"
  #   use_lockfile = true
  # }
}
