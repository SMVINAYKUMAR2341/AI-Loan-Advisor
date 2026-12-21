locals {
  # Regional EFS supports a single mount target per availability zone.
  subnets_by_zone = { for id, subnet in data.aws_subnet.private : subnet.availability_zone_id => id... }
}

resource "aws_efs_file_system" "shared" {
  count     = var.enable_storage ? 1 : 0
  encrypted = true
  tags      = { Name = "${var.cluster_name}-shared" }
}

resource "aws_security_group" "efs" {
  count       = var.enable_storage ? 1 : 0
  name_prefix = "${var.cluster_name}-efs-"
  vpc_id      = aws_security_group.api.vpc_id
}

resource "aws_vpc_security_group_ingress_rule" "nfs" {
  count                        = var.enable_storage ? 1 : 0
  security_group_id            = aws_security_group.efs[0].id
  referenced_security_group_id = aws_eks_cluster.this.vpc_config[0].cluster_security_group_id
  ip_protocol                  = "tcp"
  from_port                    = 2049
  to_port                      = 2049
}

resource "aws_efs_mount_target" "shared" {
  for_each        = var.enable_storage ? local.subnets_by_zone : {}
  file_system_id  = aws_efs_file_system.shared[0].id
  subnet_id       = sort(each.value)[0]
  security_groups = [aws_security_group.efs[0].id]
}

resource "helm_release" "efs_class" {
  count     = var.enable_storage ? 1 : 0
  name      = "loan-efs"
  namespace = "kube-system"
  chart     = "${path.module}/efs-class"
  atomic    = true
  values    = [yamlencode({ fileSystemId = aws_efs_file_system.shared[0].id })]
  depends_on = [
    aws_eks_addon.efs, aws_efs_mount_target.shared, aws_vpc_security_group_ingress_rule.nfs,
    aws_eks_access_policy_association.operator, aws_vpc_security_group_ingress_rule.operator
  ]
}

output "efs_file_system_id" {
  value = one(aws_efs_file_system.shared[*].id)
}

output "database_admin_secret_arn" {
  value = var.enable_database ? aws_db_instance.postgres[0].master_user_secret[0].secret_arn : null
}
