terraform {
  required_version = ">= 1.9.0, < 2.0.0"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
    helm = {
      source  = "hashicorp/helm"
      version = "~> 3.0"
    }
  }
}

provider "aws" {
  allowed_account_ids = [split(":", var.operator_role_arn)[4]]
  region              = var.region
}

data "aws_subnet" "private" {
  for_each = var.private_subnet_ids
  id       = each.value
}

resource "aws_security_group" "api" {
  name_prefix = "${var.cluster_name}-api-"
  description = "Private EKS API access"
  vpc_id      = data.aws_subnet.private[sort(tolist(var.private_subnet_ids))[0]].vpc_id
}

resource "aws_vpc_security_group_ingress_rule" "operator" {
  security_group_id            = aws_security_group.api.id
  referenced_security_group_id = var.operator_security_group_id
  ip_protocol                  = "tcp"
  from_port                    = 443
  to_port                      = 443
}

resource "aws_cloudwatch_log_group" "control" {
  name              = "/aws/eks/${var.cluster_name}/cluster"
  retention_in_days = 30
}

resource "aws_eks_cluster" "this" {
  name                      = var.cluster_name
  version                   = "1.35"
  role_arn                  = aws_iam_role.service["cluster"].arn
  enabled_cluster_log_types = ["api", "audit", "authenticator", "controllerManager", "scheduler"]

  access_config {
    authentication_mode                         = "API"
    bootstrap_cluster_creator_admin_permissions = false
  }

  vpc_config {
    subnet_ids              = var.private_subnet_ids
    security_group_ids      = [aws_security_group.api.id]
    endpoint_private_access = true
    endpoint_public_access  = false
  }

  lifecycle {
    precondition {
      condition = (
        length(distinct([for s in data.aws_subnet.private : s.vpc_id])) == 1 &&
        length(distinct([for s in data.aws_subnet.private : s.availability_zone])) >= 2 &&
        alltrue([for s in data.aws_subnet.private : !s.map_public_ip_on_launch])
      )
      error_message = "Use one VPC, at least two zones and no automatic public IP assignment."
    }
  }
  depends_on = [aws_cloudwatch_log_group.control, aws_iam_role_policy_attachment.base]
}

resource "aws_eks_access_entry" "operator" {
  cluster_name  = aws_eks_cluster.this.name
  principal_arn = var.operator_role_arn
}

resource "aws_eks_access_policy_association" "operator" {
  cluster_name  = aws_eks_access_entry.operator.cluster_name
  principal_arn = aws_eks_access_entry.operator.principal_arn
  policy_arn    = "arn:aws:eks::aws:cluster-access-policy/AmazonEKSClusterAdminPolicy"
  access_scope {
    type = "cluster"
  }
}

resource "aws_launch_template" "workers" {
  name_prefix = "${var.cluster_name}-linux-"
  metadata_options {
    http_tokens                 = "required"
    http_put_response_hop_limit = 1
  }
  block_device_mappings {
    device_name = "/dev/xvda"
    ebs {
      encrypted             = true
      volume_size           = 50
      volume_type           = "gp3"
      delete_on_termination = true
    }
  }
}

resource "aws_eks_node_group" "linux" {
  cluster_name    = aws_eks_cluster.this.name
  version         = aws_eks_cluster.this.version
  node_group_name = "linux"
  node_role_arn   = aws_iam_role.service["workers"].arn
  subnet_ids      = var.private_subnet_ids
  ami_type        = "AL2023_x86_64_STANDARD"
  instance_types  = ["m6i.large"]
  capacity_type   = "ON_DEMAND"

  launch_template {
    id      = aws_launch_template.workers.id
    version = aws_launch_template.workers.latest_version
  }
  scaling_config {
    min_size     = var.min_nodes
    desired_size = var.min_nodes
    max_size     = var.max_nodes
  }
  lifecycle {
    ignore_changes = [scaling_config[0].desired_size]
  }
  depends_on = [aws_iam_role_policy_attachment.base]
}

output "cluster_name" {
  value = aws_eks_cluster.this.name
}

output "kubeconfig_command" {
  value = "aws eks update-kubeconfig --region ${var.region} --name ${aws_eks_cluster.this.name}"
}

resource "aws_eks_addon" "metrics" {
  cluster_name = aws_eks_cluster.this.name
  addon_name   = "metrics-server"
  depends_on   = [aws_eks_node_group.linux]
}
