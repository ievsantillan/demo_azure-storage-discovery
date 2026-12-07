targetScope = 'subscription'

@description('Region for the resource group and Storage Discovery workspace.')
param location string = 'canadacentral'

@description('Resource group managed by this deployment.')
param resourceGroupName string = 'rg-storage-discovery'

@description('Storage Discovery workspace name.')
param workspaceName string = 'storage-discovery-demo'

@description('Subscription or resource group IDs to discover.')
@minLength(1)
param workspaceRoots array = [
  subscription().id
]

@description('Storage Discovery scopes. The default includes all storage accounts in the roots.')
param workspaceScopes array = [
  {
    displayName: 'All storage accounts'
    resourceTypes: [
      'Microsoft.Storage/storageAccounts'
    ]
  }
]

@description('Enable or disable the preview Capacity details feature.')
@allowed([
  'Enabled'
  'Disabled'
])
param capacityDetailStatus string = 'Enabled'

@description('Optional account, container, and prefix configurations for Capacity details.')
param prefixConfigurations array = []

@description('Tags applied to the resource group and workspace.')
param tags object = {}

resource discoveryResourceGroup 'Microsoft.Resources/resourceGroups@2025-04-01' = {
  name: resourceGroupName
  location: location
  tags: tags
}

module workspace './workspace.bicep' = {
  name: '${deployment().name}-workspace'
  scope: discoveryResourceGroup
  params: {
    location: location
    workspaceName: workspaceName
    workspaceRoots: workspaceRoots
    workspaceScopes: workspaceScopes
    capacityDetailStatus: capacityDetailStatus
    prefixConfigurations: prefixConfigurations
    tags: tags
  }
}

output workspaceId string = workspace.outputs.workspaceId
