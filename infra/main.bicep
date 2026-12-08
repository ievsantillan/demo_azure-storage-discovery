targetScope = 'subscription'

@description('Region for the resource group and Storage Discovery workspace.')
param location string = 'canadacentral'

@description('Existing resource group to use, or a new resource group to create when createResourceGroup is true.')
param resourceGroupName string = 'rg-storage-discovery'

@description('Create the named resource group. Leave false when using an existing group to avoid changing its tags.')
param createResourceGroup bool = false

@description('Tags for the resource group when createResourceGroup is true. This parameter is ignored for existing groups when false.')
param resourceGroupTags object = {}

@description('Storage Discovery workspace name.')
@minLength(4)
@maxLength(64)
param workspaceName string = 'storage-discovery-demo'

@description('Storage Discovery pricing plan. Standard is billed based on analyzed storage resources and objects.')
@allowed([
  'Free'
  'Standard'
])
param workspaceSku string = 'Free'

@description('Subscription or resource group resource IDs to discover. All roots must be in the same Microsoft Entra tenant.')
@minLength(1)
@maxLength(100)
param workspaceRoots array = [
  subscription().id
]

@description('Storage Discovery scopes. The default includes all storage accounts in the roots. Scopes can filter by resource tags.')
@minLength(1)
param workspaceScopes array = [
  {
    displayName: 'All storage accounts'
    resourceTypes: [
      'Microsoft.Storage/storageAccounts'
    ]
  }
]

@description('Enable preview Capacity details only for a Standard workspace with the required data access permissions.')
@allowed([
  'Enabled'
  'Disabled'
])
param capacityDetailStatus string = 'Disabled'

@description('Optional account, container, and prefix configurations for Capacity details.')
param prefixConfigurations array = []

@description('Optional tags applied to the Storage Discovery workspace.')
param tags object = {}

resource newDiscoveryResourceGroup 'Microsoft.Resources/resourceGroups@2025-04-01' = if (createResourceGroup) {
  name: resourceGroupName
  location: location
  tags: resourceGroupTags
}

resource discoveryResourceGroup 'Microsoft.Resources/resourceGroups@2025-04-01' existing = {
  name: resourceGroupName
}

module workspace './workspace.bicep' = {
  name: '${deployment().name}-workspace'
  scope: discoveryResourceGroup
  dependsOn: [
    newDiscoveryResourceGroup
  ]
  params: {
    location: location
    workspaceName: workspaceName
    workspaceSku: workspaceSku
    workspaceRoots: workspaceRoots
    workspaceScopes: workspaceScopes
    capacityDetailStatus: capacityDetailStatus
    prefixConfigurations: prefixConfigurations
    tags: tags
  }
}

output workspaceId string = workspace.outputs.workspaceId
