# ECS Fargate: three services in private app subnets, no public IPs.
#   web, gateway -> registered with the ALB
#   ai-service   -> no load balancer; discovered by the gateway via Cloud Map DNS
#                   (ai-service.<name>.internal), reachable only from the gateway SG.

resource "aws_ecs_cluster" "main" {
  name = local.name

  setting {
    name  = "containerInsights"
    value = "enabled"
  }
}

resource "aws_service_discovery_private_dns_namespace" "main" {
  name = "${local.name}.internal"
  vpc  = aws_vpc.main.id
}

resource "aws_service_discovery_service" "ai" {
  name = "ai-service"

  dns_config {
    namespace_id   = aws_service_discovery_private_dns_namespace.main.id
    routing_policy = "MULTIVALUE"

    dns_records {
      type = "A"
      ttl  = 10
    }
  }
}

locals {
  image  = { for s in local.services : s => "${aws_ecr_repository.service[s].repository_url}:${var.image_tag}" }
  secret = { for k, s in aws_secretsmanager_secret.app : k => s.arn }

  log_options = {
    for s in local.services : s => {
      logDriver = "awslogs"
      options = {
        "awslogs-group"         = aws_cloudwatch_log_group.service[s].name
        "awslogs-region"        = var.region
        "awslogs-stream-prefix" = s
      }
    }
  }

  ai_service_url = "http://ai-service.${aws_service_discovery_private_dns_namespace.main.name}:8000"
}

# --- task definitions -------------------------------------------------------------------

resource "aws_ecs_task_definition" "ai_service" {
  family                   = "${local.name}-ai-service"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = var.ai_service_cpu
  memory                   = var.ai_service_memory
  execution_role_arn       = aws_iam_role.execution.arn
  task_role_arn            = aws_iam_role.task["ai-service"].arn

  runtime_platform {
    operating_system_family = "LINUX"
    cpu_architecture        = "X86_64"
  }

  container_definitions = jsonencode([{
    name             = "ai-service"
    image            = local.image["ai-service"]
    essential        = true
    portMappings     = [{ containerPort = 8000, protocol = "tcp" }]
    logConfiguration = local.log_options["ai-service"]
    linuxParameters  = { initProcessEnabled = true }
    environment = [
      { name = "LLM_PROVIDER", value = var.llm_provider },
      { name = "AZURE_OPENAI_ENDPOINT", value = var.azure_openai_endpoint },
      { name = "CHAT_MODEL", value = var.chat_model },
      # Embeddings run inside the task (bge-small ONNX baked into the image), so
      # document text is never sent out to be indexed. Must match vector(384).
      { name = "EMBEDDING_PROVIDER", value = "local" },
      { name = "EMBEDDING_DIMENSIONS", value = "384" },
      { name = "PHI_REDACTION_ENABLED", value = "true" },
      { name = "LOG_LEVEL", value = "INFO" },
    ]
    secrets = [
      { name = "DATABASE_URL", valueFrom = local.secret["database-url"] },
      { name = "OPENAI_API_KEY", valueFrom = local.secret["openai-api-key"] },
      { name = "PSEUDONYM_SECRET", valueFrom = local.secret["pseudonym-secret"] },
      { name = "INTERNAL_API_TOKEN", valueFrom = local.secret["internal-api-token"] },
    ]
    healthCheck = {
      command     = ["CMD", "python", "-c", "import sys, urllib.request; sys.exit(urllib.request.urlopen('http://localhost:8000/health', timeout=3).status != 200)"]
      interval    = 15
      timeout     = 5
      retries     = 3
      startPeriod = 30
    }
  }])
}

resource "aws_ecs_task_definition" "gateway" {
  family                   = "${local.name}-gateway"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = var.gateway_cpu
  memory                   = var.gateway_memory
  execution_role_arn       = aws_iam_role.execution.arn
  task_role_arn            = aws_iam_role.task["gateway"].arn

  runtime_platform {
    operating_system_family = "LINUX"
    cpu_architecture        = "X86_64"
  }

  container_definitions = jsonencode([{
    name                   = "gateway"
    image                  = local.image["gateway"]
    essential              = true
    readonlyRootFilesystem = true
    portMappings           = [{ containerPort = 4000, protocol = "tcp" }]
    logConfiguration       = local.log_options["gateway"]
    environment = [
      { name = "NODE_ENV", value = "production" },
      { name = "PORT", value = "4000" },
      { name = "TRUST_PROXY", value = "1" }, # exactly one hop: the ALB
      { name = "AI_SERVICE_URL", value = local.ai_service_url },
      { name = "WEB_ORIGIN", value = "https://${var.app_hostname}" },
      { name = "SMART_REDIRECT_URI", value = "https://${var.api_hostname}/fhir/callback" },
      { name = "SMART_APP_REDIRECT", value = "https://${var.app_hostname}/ehr" },
    ]
    secrets = [
      { name = "DATABASE_URL", valueFrom = local.secret["database-url"] },
      { name = "INTERNAL_API_TOKEN", valueFrom = local.secret["internal-api-token"] },
      { name = "JWT_SECRET", valueFrom = local.secret["jwt-secret"] },
      { name = "DEMO_CLINICIAN_PASSWORD", valueFrom = local.secret["demo-clinician-password"] },
      { name = "DEMO_ADMIN_PASSWORD", valueFrom = local.secret["demo-admin-password"] },
    ]
    healthCheck = {
      command     = ["CMD", "node", "-e", "fetch('http://localhost:4000/livez').then(r => process.exit(r.ok ? 0 : 1)).catch(() => process.exit(1))"]
      interval    = 15
      timeout     = 5
      retries     = 3
      startPeriod = 15
    }
  }])
}

resource "aws_ecs_task_definition" "web" {
  family                   = "${local.name}-web"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = var.web_cpu
  memory                   = var.web_memory
  execution_role_arn       = aws_iam_role.execution.arn
  task_role_arn            = aws_iam_role.task["web"].arn

  runtime_platform {
    operating_system_family = "LINUX"
    cpu_architecture        = "X86_64"
  }

  # NEXT_PUBLIC_GATEWAY_URL is baked in at image build time:
  #   docker build --build-arg NEXT_PUBLIC_GATEWAY_URL=https://<api_hostname> web/
  container_definitions = jsonencode([{
    name             = "web"
    image            = local.image["web"]
    essential        = true
    portMappings     = [{ containerPort = 3000, protocol = "tcp" }]
    logConfiguration = local.log_options["web"]
    environment = [
      { name = "PORT", value = "3000" },
      { name = "HOSTNAME", value = "0.0.0.0" },
    ]
  }])
}

# --- services -------------------------------------------------------------------------

resource "aws_ecs_service" "ai_service" {
  name            = "ai-service"
  cluster         = aws_ecs_cluster.main.id
  task_definition = aws_ecs_task_definition.ai_service.arn
  desired_count   = var.desired_count
  launch_type     = "FARGATE"
  propagate_tags  = "SERVICE"

  network_configuration {
    subnets          = aws_subnet.app[*].id
    security_groups  = [aws_security_group.ai.id]
    assign_public_ip = false
  }

  service_registries {
    registry_arn = aws_service_discovery_service.ai.arn
  }

  deployment_circuit_breaker {
    enable   = true
    rollback = true
  }
}

resource "aws_ecs_service" "gateway" {
  name            = "gateway"
  cluster         = aws_ecs_cluster.main.id
  task_definition = aws_ecs_task_definition.gateway.arn
  desired_count   = var.desired_count
  launch_type     = "FARGATE"
  propagate_tags  = "SERVICE"

  network_configuration {
    subnets          = aws_subnet.app[*].id
    security_groups  = [aws_security_group.gateway.id]
    assign_public_ip = false
  }

  load_balancer {
    target_group_arn = aws_lb_target_group.gateway.arn
    container_name   = "gateway"
    container_port   = 4000
  }

  deployment_circuit_breaker {
    enable   = true
    rollback = true
  }

  depends_on = [aws_lb_listener.https]
}

resource "aws_ecs_service" "web" {
  name            = "web"
  cluster         = aws_ecs_cluster.main.id
  task_definition = aws_ecs_task_definition.web.arn
  desired_count   = var.desired_count
  launch_type     = "FARGATE"
  propagate_tags  = "SERVICE"

  network_configuration {
    subnets          = aws_subnet.app[*].id
    security_groups  = [aws_security_group.web.id]
    assign_public_ip = false
  }

  load_balancer {
    target_group_arn = aws_lb_target_group.web.arn
    container_name   = "web"
    container_port   = 3000
  }

  deployment_circuit_breaker {
    enable   = true
    rollback = true
  }

  depends_on = [aws_lb_listener.https]
}

# OCR is CPU-bound: scale the AI service on CPU.
resource "aws_appautoscaling_target" "ai_service" {
  service_namespace  = "ecs"
  scalable_dimension = "ecs:service:DesiredCount"
  resource_id        = "service/${aws_ecs_cluster.main.name}/${aws_ecs_service.ai_service.name}"
  min_capacity       = var.desired_count
  max_capacity       = var.desired_count * 4
}

resource "aws_appautoscaling_policy" "ai_service_cpu" {
  name               = "${local.name}-ai-service-cpu"
  policy_type        = "TargetTrackingScaling"
  service_namespace  = aws_appautoscaling_target.ai_service.service_namespace
  scalable_dimension = aws_appautoscaling_target.ai_service.scalable_dimension
  resource_id        = aws_appautoscaling_target.ai_service.resource_id

  target_tracking_scaling_policy_configuration {
    target_value = 60

    predefined_metric_specification {
      predefined_metric_type = "ECSServiceAverageCPUUtilization"
    }
  }
}
