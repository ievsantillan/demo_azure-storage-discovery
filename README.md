# Azure Storage Discovery

This Bicep deployment creates a Standard Storage Discovery workspace and its resource group. By default, it includes every storage account in the deployment subscription, with no tag filters, and enables the preview Capacity details feature. Discovery reports cover Blob Storage and ADLS, not Azure Files, queues, or tables.

The defaults are `canadacentral`, `rg-storage-discovery`, and `storage-discovery-demo`. Override the Bicep parameters to use another region, resource group, workspace, or set of subscription or resource-group roots. The Standard plan is billed based on the storage accounts and objects analyzed. Adding an account to multiple paid workspaces incurs charges for each workspace.

## Prerequisites

- Azure CLI with Bicep, and `Microsoft.StorageDiscovery` registered in the deployment subscription.
- Permission to create the resource group and workspace, plus storage-account read permission on every workspace root.
- To enable Capacity details, the deploying identity also needs Storage Blob Data Reader at every root. This role grants access to blob data, not just metadata.

The template does not assign roles, enable last-access tracking, or change storage tiers or lifecycle policies. Capacity details is in preview, and last-access insights require tracking to be enabled separately.

## Deploy

From the project directory in PowerShell, select the intended subscription explicitly:

```powershell
az login
$subscriptionId = '<subscription-id>'
az deployment sub what-if --subscription $subscriptionId --name storage-discovery --location canadacentral --template-file .\infra\main.bicep
az deployment sub create --subscription $subscriptionId --name storage-discovery --location canadacentral --template-file .\infra\main.bicep
```

For example, append `--parameters workspaceName=my-discovery capacityDetailStatus=Disabled` to either deployment command to override defaults. Use the same parameters for preview and deployment.

The workspace, its scopes, roots, Capacity details configuration, and resource group are managed as desired state. Review the what-if output before every update and preserve any settings or tags that should remain.

## View insights

Open the workspace in the Azure portal and select **Reports**. Initial insights can take up to 24 hours to appear; Capacity details can take up to 48 hours. Confirm coverage against the subscription inventory and review preview coverage limits before drawing conclusions.

References: [Bicep deployment](https://learn.microsoft.com/en-us/azure/storage-discovery/create-workspace-bicep), [permissions and regions](https://learn.microsoft.com/en-us/azure/storage-discovery/deployment-planning), and [pricing](https://learn.microsoft.com/en-us/azure/storage-discovery/pricing).
