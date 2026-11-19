# MediDoc on AWS (Terraform)

Production-shaped infrastructure for the stack. **Validated, never applied** from this repo:
CI runs `terraform fmt -check`, `init -backend=false` and `validate`.

```mermaid
flowchart TB
    internet((Internet)) -->|443 TLS 1.2/1.3<br/>80 redirects| alb[ALB<br/>public subnets]
    subgraph vpc[VPC 10.20.0.0/16 - 2 AZs]
        alb -->|app host :3000| web[ECS Fargate: web]
        alb -->|api host :4000| gw[ECS Fargate: gateway]
        gw -->|Cloud Map DNS :8000<br/>SG: gateway only| ai[ECS Fargate: ai-service<br/>CPU autoscaling]
        gw -->|5432 TLS| rds[(RDS PostgreSQL 16 + pgvector<br/>Multi-AZ, KMS, isolated subnets)]
        ai -->|5432 TLS| rds
        ai -->|S3 gateway endpoint| s3[(S3 documents<br/>KMS, versioned, TLS-only)]
        ai -->|NAT| llm[BAA-covered LLM<br/>Azure OpenAI]
    end
    sm[Secrets Manager<br/>KMS] -.->|injected at start| web & gw & ai
    gw & ai & web -.->|awslogs| cw[CloudWatch Logs<br/>KMS, retention]
```

| File | What |
|---|---|
| `network.tf` | VPC with three subnet tiers per AZ. *Public* holds the ALB and NAT. *App* holds the ECS tasks, with egress via a per-AZ NAT. *Data* holds RDS and has **no route to the internet**. Also: S3 gateway endpoint, VPC flow logs, a deny-all default security group. |
| `security_groups.tf` | Security-group-to-security-group rules. The AI service accepts traffic **only from the gateway**. The DB accepts only the gateway and AI service, and has no egress. |
| `kms.tf` | Customer-managed key with rotation, used by RDS, S3, Secrets Manager, CloudWatch Logs and ECR. |
| `rds.tf` | PostgreSQL 16: encrypted, not public, `rds.force_ssl=1`, Multi-AZ, backups, deletion protection, IAM auth enabled, Performance Insights (KMS), logs exported. |
| `s3.tf` | Documents bucket: all public access blocked, ACLs disabled, versioning, SSE-KMS with bucket keys, TLS-only bucket policy, retention lifecycle (Glacier IR after 90 days, expiry at about 7 years). |
| `ecr_secrets_logs.tf` | ECR (immutable tags, scan on push, KMS). Secrets Manager (generated secrets plus ones set out-of-band). Log groups with KMS and retention. |
| `iam.tf` | Execution role, which can read only this app's secrets. Task role per service: only the AI service gets its S3 bucket. |
| `alb.tf` | HTTPS listener (`ELBSecurityPolicy-TLS13-1-2-2021-06`), HTTP→HTTPS redirect, host-based routing (app → web, api → gateway), `drop_invalid_header_fields`. |
| `ecs.tf` | Fargate cluster, three services in private subnets with no public IPs, secrets injected by ECS, container health checks, deployment circuit breaker with rollback, Cloud Map discovery for the AI service, CPU autoscaling for OCR. |

## Usage (plan only)

```bash
cp terraform.tfvars.example terraform.tfvars    # hostnames, ACM certificate, image tag
terraform init                                   # configure the S3 backend in versions.tf first
terraform plan
```

After an apply (outside this repo):

1. **Set the out-of-band secrets** listed in the `secrets_to_set_manually` output (OpenAI or
   Azure key, demo passwords). They never enter code or Terraform state.
2. **Build and push images** to the ECR repositories, building the web image with
   `--build-arg NEXT_PUBLIC_GATEWAY_URL=https://<api_hostname>`.
3. **Apply the schema** with a one-off ECS task running `db/init.sql` (it's idempotent).
   Production would use a migration tool such as Alembic or Flyway.
4. Point DNS for both hostnames at `alb_dns_name`.

## Deliberate trade-offs and next steps

* **State contains generated secrets** (DB password, JWT key, internal token). Use the
  encrypted S3 backend with restricted access. Stricter alternatives: RDS
  `manage_master_user_password` plus IAM DB auth, or write-only secret arguments.
* **One CMK** for all stores keeps this readable. Larger deployments split keys per data class.
* **Not included, but needed for production:** AWS WAF on the ALB, ALB access logs,
  CloudTrail (with S3 data events) to an Object Lock bucket, GuardDuty/Security Hub, interface
  VPC endpoints (ECR, Secrets Manager, Logs) to cut NAT traffic, backup vault with
  cross-region copies, and CloudWatch alarms.
* Every service here must be listed as HIPAA-eligible, and covered by a **BAA with AWS**
  before any real PHI is stored.
