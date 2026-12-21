variable "enable_database" {
  type    = bool
  default = false
}

variable "enable_registry" {
  type    = bool
  default = false
}

variable "enable_storage" {
  type    = bool
  default = false
}

variable "database_instance_class" {
  type    = string
  default = "db.m6i.large"
}

resource "aws_security_group" "database" {
  count       = var.enable_database ? 1 : 0
  name_prefix = "${var.cluster_name}-postgres-"
  vpc_id      = aws_security_group.api.vpc_id
}

resource "aws_vpc_security_group_ingress_rule" "postgres" {
  count                        = var.enable_database ? 1 : 0
  security_group_id            = aws_security_group.database[0].id
  referenced_security_group_id = aws_eks_cluster.this.vpc_config[0].cluster_security_group_id
  ip_protocol                  = "tcp"
  from_port                    = 5432
  to_port                      = 5432
}

resource "aws_db_subnet_group" "private" {
  count       = var.enable_database ? 1 : 0
  name_prefix = "${var.cluster_name}-"
  subnet_ids  = var.private_subnet_ids
}

resource "aws_db_instance" "postgres" {
  count                       = var.enable_database ? 1 : 0
  identifier                  = "${replace(var.cluster_name, "/-+/", "-")}pg"
  engine                      = "postgres"
  engine_version              = "17"
  instance_class              = var.database_instance_class
  db_name                     = "loan"
  username                    = "loan_owner"
  manage_master_user_password = true
  multi_az                    = true
  publicly_accessible         = false
  db_subnet_group_name        = aws_db_subnet_group.private[0].name
  vpc_security_group_ids      = [aws_security_group.database[0].id]
  storage_type                = "gp3"
  allocated_storage           = 100
  storage_encrypted           = true
  backup_retention_period     = 14
  deletion_protection         = true
  skip_final_snapshot         = false
  final_snapshot_identifier   = "${replace(var.cluster_name, "/-+/", "-")}pg-final"
}

resource "aws_ecr_repository" "app" {
  for_each             = var.enable_registry ? toset(["loan-api", "loan-admin", "loan-customer"]) : toset([])
  name                 = "${replace(trim(var.cluster_name, "-"), "/-+/", "-")}/${each.key}"
  image_tag_mutability = "IMMUTABLE"
  image_scanning_configuration {
    scan_on_push = true
  }
}

resource "aws_iam_role" "efs" {
  count       = var.enable_storage ? 1 : 0
  name_prefix = "${var.cluster_name}-efs-"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "pods.eks.amazonaws.com" }
      Action    = ["sts:AssumeRole", "sts:TagSession"]
      Condition = {
        StringEquals = {
          "aws:RequestTag/eks-cluster-arn"            = aws_eks_cluster.this.arn
          "aws:RequestTag/kubernetes-namespace"       = "kube-system"
          "aws:RequestTag/kubernetes-service-account" = "efs-csi-controller-sa"
        }
      }
    }]
  })
}

resource "aws_iam_role_policy_attachment" "efs" {
  count      = var.enable_storage ? 1 : 0
  role       = aws_iam_role.efs[0].name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AmazonEFSCSIDriverPolicy"
}

resource "aws_eks_addon" "efs" {
  count        = var.enable_storage ? 1 : 0
  cluster_name = aws_eks_cluster.this.name
  addon_name   = "aws-efs-csi-driver"
  pod_identity_association {
    role_arn        = aws_iam_role.efs[0].arn
    service_account = "efs-csi-controller-sa"
  }
  depends_on = [aws_eks_addon.identity, aws_iam_role_policy_attachment.efs]
}

output "image_registry" {
  value = var.enable_registry ? trimsuffix(aws_ecr_repository.app["loan-api"].repository_url, "/loan-api") : null
}

output "database_host" {
  value = var.enable_database ? aws_db_instance.postgres[0].address : null
}

output "storage_class" {
  depends_on  = [helm_release.efs_class]
  description = "Terraform-installed RWX StorageClass for the application claim."
  value       = var.enable_storage ? "loan-efs" : null
}

