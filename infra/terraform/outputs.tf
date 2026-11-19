output "alb_dns_name" {
  description = "Point app_hostname and api_hostname (CNAME/alias) at this."
  value       = aws_lb.main.dns_name
}

output "app_url" {
  value = "https://${var.app_hostname}"
}

output "api_url" {
  value = "https://${var.api_hostname}"
}

output "ecr_repositories" {
  description = "Push images here (tag = var.image_tag)."
  value       = { for k, r in aws_ecr_repository.service : k => r.repository_url }
}

output "rds_endpoint" {
  value = aws_db_instance.main.address
}

output "documents_bucket" {
  value = aws_s3_bucket.documents.bucket
}

output "kms_key_arn" {
  value = aws_kms_key.main.arn
}

output "secrets_to_set_manually" {
  description = "Secrets whose values must be provided out-of-band (aws secretsmanager put-secret-value)."
  value       = [for n in local.external_secret_names : aws_secretsmanager_secret.app[n].name]
}
