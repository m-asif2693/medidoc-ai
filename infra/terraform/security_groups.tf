# Least-privilege network paths (security group references, not CIDRs):
#
#   internet --443/80--> ALB --3000--> web
#                            --4000--> gateway --8000--> ai-service
#                                      gateway --5432--> RDS <--5432-- ai-service
#
# The AI service is reachable ONLY from the gateway, which is the network half of the
# trust in its identity headers (the other half is the internal token).

resource "aws_security_group" "alb" {
  name        = "${local.name}-alb"
  description = "Public load balancer"
  vpc_id      = aws_vpc.main.id
}

resource "aws_security_group" "web" {
  name        = "${local.name}-web"
  description = "Next.js web tasks"
  vpc_id      = aws_vpc.main.id
}

resource "aws_security_group" "gateway" {
  name        = "${local.name}-gateway"
  description = "API gateway tasks"
  vpc_id      = aws_vpc.main.id
}

resource "aws_security_group" "ai" {
  name        = "${local.name}-ai-service"
  description = "AI service tasks (internal only)"
  vpc_id      = aws_vpc.main.id
}

resource "aws_security_group" "db" {
  name        = "${local.name}-db"
  description = "RDS PostgreSQL (no egress)"
  vpc_id      = aws_vpc.main.id
}

# --- ALB ------------------------------------------------------------------------------

resource "aws_vpc_security_group_ingress_rule" "alb_https" {
  security_group_id = aws_security_group.alb.id
  description       = "HTTPS from the internet"
  cidr_ipv4         = "0.0.0.0/0"
  ip_protocol       = "tcp"
  from_port         = 443
  to_port           = 443
}

resource "aws_vpc_security_group_ingress_rule" "alb_http" {
  security_group_id = aws_security_group.alb.id
  description       = "HTTP from the internet (redirected to HTTPS)"
  cidr_ipv4         = "0.0.0.0/0"
  ip_protocol       = "tcp"
  from_port         = 80
  to_port           = 80
}

resource "aws_vpc_security_group_egress_rule" "alb_to_web" {
  security_group_id            = aws_security_group.alb.id
  referenced_security_group_id = aws_security_group.web.id
  ip_protocol                  = "tcp"
  from_port                    = 3000
  to_port                      = 3000
}

resource "aws_vpc_security_group_egress_rule" "alb_to_gateway" {
  security_group_id            = aws_security_group.alb.id
  referenced_security_group_id = aws_security_group.gateway.id
  ip_protocol                  = "tcp"
  from_port                    = 4000
  to_port                      = 4000
}

# --- web ------------------------------------------------------------------------------

resource "aws_vpc_security_group_ingress_rule" "web_from_alb" {
  security_group_id            = aws_security_group.web.id
  referenced_security_group_id = aws_security_group.alb.id
  ip_protocol                  = "tcp"
  from_port                    = 3000
  to_port                      = 3000
}

# --- gateway --------------------------------------------------------------------------

resource "aws_vpc_security_group_ingress_rule" "gateway_from_alb" {
  security_group_id            = aws_security_group.gateway.id
  referenced_security_group_id = aws_security_group.alb.id
  ip_protocol                  = "tcp"
  from_port                    = 4000
  to_port                      = 4000
}

resource "aws_vpc_security_group_egress_rule" "gateway_to_ai" {
  security_group_id            = aws_security_group.gateway.id
  referenced_security_group_id = aws_security_group.ai.id
  ip_protocol                  = "tcp"
  from_port                    = 8000
  to_port                      = 8000
}

resource "aws_vpc_security_group_egress_rule" "gateway_to_db" {
  security_group_id            = aws_security_group.gateway.id
  referenced_security_group_id = aws_security_group.db.id
  ip_protocol                  = "tcp"
  from_port                    = 5432
  to_port                      = 5432
}

# --- ai-service -------------------------------------------------------------------------

resource "aws_vpc_security_group_ingress_rule" "ai_from_gateway" {
  security_group_id            = aws_security_group.ai.id
  description                  = "Only the gateway may call the AI service"
  referenced_security_group_id = aws_security_group.gateway.id
  ip_protocol                  = "tcp"
  from_port                    = 8000
  to_port                      = 8000
}

resource "aws_vpc_security_group_egress_rule" "ai_to_db" {
  security_group_id            = aws_security_group.ai.id
  referenced_security_group_id = aws_security_group.db.id
  ip_protocol                  = "tcp"
  from_port                    = 5432
  to_port                      = 5432
}

# --- HTTPS egress for tasks: ECR pulls, Secrets Manager, CloudWatch, the LLM API,
#     and the EHR. (Interface VPC endpoints would keep the AWS calls off the NAT.)

resource "aws_vpc_security_group_egress_rule" "https_out" {
  for_each = {
    web     = aws_security_group.web.id
    gateway = aws_security_group.gateway.id
    ai      = aws_security_group.ai.id
  }

  security_group_id = each.value
  description       = "HTTPS egress via NAT"
  cidr_ipv4         = "0.0.0.0/0"
  ip_protocol       = "tcp"
  from_port         = 443
  to_port           = 443
}

# --- database -----------------------------------------------------------------------

resource "aws_vpc_security_group_ingress_rule" "db_from_app" {
  for_each = {
    gateway = aws_security_group.gateway.id
    ai      = aws_security_group.ai.id
  }

  security_group_id            = aws_security_group.db.id
  referenced_security_group_id = each.value
  ip_protocol                  = "tcp"
  from_port                    = 5432
  to_port                      = 5432
}
