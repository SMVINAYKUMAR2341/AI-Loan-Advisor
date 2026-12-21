resource "aws_iam_role" "service" {
  for_each = {
    cluster    = "eks.amazonaws.com"
    workers    = "ec2.amazonaws.com"
    autoscaler = "pods.eks.amazonaws.com"
  }
  name_prefix = "${var.cluster_name}-${each.key}-"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = each.value }
      Action    = each.key == "autoscaler" ? ["sts:AssumeRole", "sts:TagSession"] : ["sts:AssumeRole"]
    }]
  })
}

resource "aws_iam_role_policy_attachment" "base" {
  for_each = {
    AmazonEKSClusterPolicy             = "cluster"
    AmazonEKSWorkerNodePolicy          = "workers"
    AmazonEC2ContainerRegistryPullOnly = "workers"
    AmazonEKS_CNI_Policy               = "workers"
  }
  role       = aws_iam_role.service[each.value].name
  policy_arn = "arn:aws:iam::aws:policy/${each.key}"
}

resource "aws_iam_role_policy" "scaling" {
  role = aws_iam_role.service["autoscaler"].id
  name = "worker-scaling"
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect = "Allow"
        Action = [
          "autoscaling:DescribeAutoScalingGroups", "autoscaling:DescribeAutoScalingInstances",
          "autoscaling:DescribeLaunchConfigurations", "autoscaling:DescribeScalingActivities",
          "autoscaling:DescribeTags", "ec2:DescribeImages", "ec2:DescribeInstanceTypes",
          "ec2:DescribeLaunchTemplateVersions", "ec2:GetInstanceTypesFromInstanceRequirements",
          "eks:DescribeNodegroup"
        ]
        Resource = "*"
      },
      {
        Effect   = "Allow"
        Action   = ["autoscaling:SetDesiredCapacity", "autoscaling:TerminateInstanceInAutoScalingGroup"]
        Resource = "arn:aws:autoscaling:${var.region}:${split(":", aws_eks_cluster.this.arn)[4]}:autoScalingGroup:*:autoScalingGroupName/${aws_eks_node_group.linux.resources[0].autoscaling_groups[0].name}"
      }
    ]
  })
}

resource "aws_eks_addon" "identity" {
  cluster_name = aws_eks_cluster.this.name
  addon_name   = "eks-pod-identity-agent"
  depends_on   = [aws_eks_node_group.linux]
}

resource "aws_eks_pod_identity_association" "scaling" {
  cluster_name    = aws_eks_cluster.this.name
  namespace       = "kube-system"
  service_account = "loan-cluster-autoscaler"
  role_arn        = aws_iam_role.service["autoscaler"].arn
}

provider "helm" {
  kubernetes = {
    host                   = aws_eks_cluster.this.endpoint
    cluster_ca_certificate = base64decode(aws_eks_cluster.this.certificate_authority[0].data)
    exec = {
      api_version = "client.authentication.k8s.io/v1beta1"
      command     = "aws"
      args        = ["eks", "get-token", "--region", var.region, "--cluster-name", aws_eks_cluster.this.name]
    }
  }
}

resource "helm_release" "autoscaler" {
  name       = "cluster-autoscaler"
  namespace  = aws_eks_pod_identity_association.scaling.namespace
  repository = "https://kubernetes.github.io/autoscaler"
  chart      = "cluster-autoscaler"
  version    = "9.59.0"
  atomic     = true
  timeout    = 600
  values = [yamlencode({
    cloudProvider = "aws"
    awsRegion     = var.region
    autoDiscovery = { clusterName = aws_eks_cluster.this.name }
    rbac          = { serviceAccount = { name = aws_eks_pod_identity_association.scaling.service_account } }
    resources     = { requests = { cpu = "100m", memory = "300Mi" } }
  })]
  depends_on = [
    aws_eks_addon.identity, aws_iam_role_policy.scaling,
    aws_eks_access_policy_association.operator, aws_vpc_security_group_ingress_rule.operator
  ]
}
