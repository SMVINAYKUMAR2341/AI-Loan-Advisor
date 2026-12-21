output "cluster_name" {
  description = "Name of the AKS cluster."
  value       = azurerm_kubernetes_cluster.aks.name
}

output "kubeconfig_command" {
  description = "Run as an authenticated Azure CLI operator to merge the AKS user context into kubeconfig."
  value       = "az aks get-credentials --subscription ${var.subscription_id} --resource-group ${azurerm_resource_group.aks.name} --name ${azurerm_kubernetes_cluster.aks.name} --format exec"
}

output "image_registry" {
  description = "ACR login server for image prefixes, without scheme or trailing slash."
  depends_on  = [azurerm_role_assignment.pull]
  value       = one(azurerm_container_registry.app[*].login_server)
}

output "database_host" {
  value = one(values(azurerm_postgresql_flexible_server.db)[*].fqdn)
}

output "storage_class" {
  description = "AKS-managed Azure Files CSI class for ReadWriteMany PVCs."
  value       = var.enable_storage ? "azurefile-csi" : null
}
