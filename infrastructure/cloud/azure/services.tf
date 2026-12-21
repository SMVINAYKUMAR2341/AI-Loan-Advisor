resource "azurerm_container_registry" "app" {
  count                  = var.registry_name == null ? 0 : 1
  name                   = var.registry_name
  location               = azurerm_resource_group.aks.location
  resource_group_name    = azurerm_resource_group.aks.name
  sku                    = "Standard"
  admin_enabled          = false
  anonymous_pull_enabled = false
}

resource "azurerm_role_assignment" "pull" {
  count                = var.registry_name == null ? 0 : 1
  scope                = azurerm_container_registry.app[0].id
  role_definition_name = "AcrPull"
  principal_id         = azurerm_kubernetes_cluster.aks.kubelet_identity[0].object_id
  principal_type       = "ServicePrincipal"
}

locals {
  db = var.database == null ? {} : { app = var.database }
}

# Keep the existing AKS-managed node network and discover it after creation.
data "azurerm_resources" "nodes" {
  for_each            = local.db
  resource_group_name = azurerm_kubernetes_cluster.aks.node_resource_group
  type                = "Microsoft.Network/virtualNetworks"
  lifecycle {
    postcondition {
      condition     = length(self.resources) == 1
      error_message = "Expected exactly one managed AKS VNet in the node resource group."
    }
  }
}

resource "azurerm_virtual_network" "db" {
  for_each            = local.db
  name                = "${each.value.name}-vnet"
  resource_group_name = azurerm_resource_group.aks.name
  location            = azurerm_resource_group.aks.location
  address_space       = [each.value.network_cidr]
}

resource "azurerm_subnet" "db" {
  for_each             = local.db
  name                 = "postgres"
  resource_group_name  = azurerm_resource_group.aks.name
  virtual_network_name = azurerm_virtual_network.db[each.key].name
  address_prefixes     = [each.value.network_cidr]
  delegation {
    name = "postgres"
    service_delegation {
      name    = "Microsoft.DBforPostgreSQL/flexibleServers"
      actions = ["Microsoft.Network/virtualNetworks/subnets/join/action"]
    }
  }
}

resource "azurerm_virtual_network_peering" "outbound" {
  for_each                  = local.db
  name                      = "to-postgres"
  resource_group_name       = azurerm_kubernetes_cluster.aks.node_resource_group
  virtual_network_name      = one(data.azurerm_resources.nodes[each.key].resources).name
  remote_virtual_network_id = azurerm_virtual_network.db[each.key].id
}

resource "azurerm_virtual_network_peering" "inbound" {
  for_each                  = local.db
  name                      = "to-aks"
  resource_group_name       = azurerm_resource_group.aks.name
  virtual_network_name      = azurerm_virtual_network.db[each.key].name
  remote_virtual_network_id = one(data.azurerm_resources.nodes[each.key].resources).id
  depends_on                = [azurerm_virtual_network_peering.outbound]
}

resource "azurerm_private_dns_zone" "db" {
  for_each            = local.db
  name                = "${each.value.name}.private.postgres.database.azure.com"
  resource_group_name = azurerm_resource_group.aks.name
}

resource "azurerm_private_dns_zone_virtual_network_link" "db" {
  for_each              = var.database == null ? toset([]) : toset(["aks", "postgres"])
  name                  = each.key
  resource_group_name   = azurerm_resource_group.aks.name
  private_dns_zone_name = azurerm_private_dns_zone.db["app"].name
  virtual_network_id    = each.key == "aks" ? one(data.azurerm_resources.nodes["app"].resources).id : azurerm_virtual_network.db["app"].id
  registration_enabled  = false
}

resource "azurerm_postgresql_flexible_server" "db" {
  for_each                      = local.db
  name                          = each.value.name
  location                      = azurerm_resource_group.aks.location
  resource_group_name           = azurerm_resource_group.aks.name
  version                       = "16"
  sku_name                      = each.value.sku
  storage_mb                    = 32768
  backup_retention_days         = 14
  delegated_subnet_id           = azurerm_subnet.db[each.key].id
  private_dns_zone_id           = azurerm_private_dns_zone.db[each.key].id
  public_network_access_enabled = false
  zone                          = each.value.primary_zone
  high_availability {
    mode                      = "ZoneRedundant"
    standby_availability_zone = each.value.standby_zone
  }
  administrator_login               = each.value.admin_login
  administrator_password_wo         = each.value.admin_login == null ? null : var.database_admin_password
  administrator_password_wo_version = each.value.admin_login == null ? null : each.value.password_version
  authentication {
    active_directory_auth_enabled = each.value.admin_group_id != null
    password_auth_enabled         = each.value.admin_login != null
    tenant_id                     = each.value.admin_group_id == null ? null : data.azurerm_client_config.current.tenant_id
  }
  lifecycle {
    ignore_changes = [zone, high_availability[0].standby_availability_zone]
  }
  depends_on = [azurerm_private_dns_zone_virtual_network_link.db, azurerm_virtual_network_peering.inbound]
}

resource "azurerm_postgresql_flexible_server_active_directory_administrator" "group" {
  for_each            = { for k, db in local.db : k => db if db.admin_group_id != null }
  server_name         = azurerm_postgresql_flexible_server.db[each.key].name
  resource_group_name = azurerm_resource_group.aks.name
  tenant_id           = data.azurerm_client_config.current.tenant_id
  object_id           = each.value.admin_group_id
  principal_name      = each.value.admin_group_name
  principal_type      = "Group"
}

resource "azurerm_postgresql_flexible_server_database" "app" {
  for_each  = local.db
  name      = "loan"
  server_id = azurerm_postgresql_flexible_server.db[each.key].id
  charset   = "UTF8"
  collation = "en_US.utf8"
}
