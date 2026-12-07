targetScope = 'resourceGroup'

param location string
param workspaceName string
param workspaceSku string
param workspaceRoots array
param workspaceScopes array
param capacityDetailStatus string
param prefixConfigurations array
param tags object

resource workspace 'Microsoft.StorageDiscovery/storageDiscoveryWorkspaces@2026-10-01-preview' = {
  name: workspaceName
  location: location
  tags: tags
  properties: {
    sku: workspaceSku
    description: 'Storage Discovery for the configured Azure storage estate.'
    workspaceRoots: workspaceRoots
    scopes: workspaceScopes
    capabilities: {
      azureBlobStorage: {
        capacityDetails: {
          status: capacityDetailStatus
        }
        prefixConfigurations: prefixConfigurations
      }
    }
  }
}

output workspaceId string = workspace.id
