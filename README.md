# Azure Storage Discovery

[![Deploy to Azure](https://aka.ms/deploytoazurebutton)](https://portal.azure.com/#create/Microsoft.Template/uri/https%3A%2F%2Fraw.githubusercontent.com%2Fievsantillan%2Fdemo_azure-storage-discovery%2Fmain%2Finfra%2Fazuredeploy.json)

Deploy a Storage Discovery workspace from the Azure portal using the button above. The template creates a resource group and a workspace. It does not modify storage accounts or their data.

## Before you deploy

Complete these checks before deploying:

1. **Subscription and tenant:** Select a deployment subscription in the same Microsoft Entra tenant as the storage accounts to discover. You can include roots from multiple subscriptions, but they must be in that tenant.
2. **Deployment permissions:** The identity deploying this subscription-scoped template needs permission to create the resource group and deploy resources at subscription scope. **Contributor** on the deployment subscription is the straightforward option. A custom role must allow resource-group creation, `Microsoft.Resources/deployments/*`, and Storage Discovery workspace creation at the relevant scopes.
3. **Discovery-root permissions:** The deploying identity needs at least **Reader** on every subscription or resource group in `workspaceRoots`, including `Microsoft.Storage/storageAccounts/read`. The workspace creation access check fails if any root is inaccessible. A workspace can include up to 100 roots by default.
4. **Resource provider:** `Microsoft.StorageDiscovery` must be registered in the deployment subscription. When a subscription Owner or Contributor deploys through the Azure portal, it is registered automatically; otherwise, ask a subscription Owner or Contributor to register it first.
5. **Region and policy:** Choose a [region supported for Storage Discovery](https://learn.microsoft.com/en-us/azure/storage-discovery/deployment-planning#select-an-azure-region-for-your-deployment). The workspace region may differ from the storage accounts' regions. Check your subscription's Azure Policy, naming rules, and service limits as well.

The button uses a subscription-scoped ARM template. In the Azure portal, select the deployment subscription and deployment location, then provide the template parameters.

The template creates the named resource group at the selected `location`. If you reuse an existing resource group, it must be in that location. The template doesn't manage resource-group tags.

## Template parameters

| Parameter | Default | Description |
|-----------|---------|-------------|
| `location` | `canadacentral` | Region for the new resource group and workspace. |
| `resourceGroupName` | `rg-storage-discovery` | Name of the resource group to create or use. Existing resource-group tags are not managed by the template. |
| `workspaceName` | `storage-discovery-demo` | Workspace name. Must start with a letter and contain 4-64 letters, numbers, or hyphens. |
| `workspaceSku` | `Free` | `Free` or `Standard`. Standard is paid based on the storage resources and objects analyzed. |
| `workspaceRoots` | Deployment subscription | Subscription and/or resource-group resource IDs to analyze. Roots can cover multiple subscriptions in the same tenant. |
| `workspaceScopes` | All storage accounts in the roots | Scopes used to organize reports. You can provide tag-filtered scopes as JSON. |
| `capacityDetailStatus` | `Disabled` | Set to `Enabled` only with the Standard plan and the required additional permissions. |
| `prefixConfigurations` | `[]` | Optional Blob prefixes for Capacity details analysis. |
| `tags` | `{}` | Optional tags applied to the workspace. |

For a simple deployment, keep the default roots and scopes. To include a specific resource group, replace `workspaceRoots` with its full ARM resource ID, for example:

```json
[
  "/subscriptions/<subscription-id>/resourceGroups/<resource-group-name>"
]
```

For multiple roots, provide an array of subscription and/or resource-group ARM resource IDs. The deployment subscription is selected separately in the Azure portal.

## Pricing and permissions

The default Free plan avoids Standard-plan charges. Free has a more limited report set and shorter history. Standard provides additional transaction and configuration insights and longer history; charges depend on the storage resources and objects analyzed. Review the [Storage Discovery pricing page](https://learn.microsoft.com/en-us/azure/storage-discovery/pricing) before selecting Standard. Adding the same account to multiple paid workspaces can incur charges in each workspace.

Capacity details is a preview feature, disabled by default. It is valid only with the Standard plan and requires **Contributor or Owner on the workspace**, plus **Storage Blob Data Reader** on every discovery root. Storage Blob Data Reader grants blob-data access, not only metadata. It also requires `Microsoft.Storage/storageAccounts/read` on every root, which Reader normally supplies. Preview coverage can vary by region and has account, object-count, and container limits. Review [advanced capacity prerequisites](https://learn.microsoft.com/en-us/azure/storage-discovery/deployment-planning#prerequisites-for-advanced-capacity-insights) and [preview coverage limits](https://learn.microsoft.com/en-us/azure/storage-discovery/analyze-blob-capacity-details#preview-coverage) before enabling it.

The template does not assign roles, enable last-access tracking, or change storage tiers or lifecycle policies.

To view reports after deployment, assign report viewers at least **Reader** on the workspace. This role is not automatically assigned by the template.

## Deploy with Azure CLI

The same Bicep source can be deployed from PowerShell after signing in and selecting the intended subscription. The identity running the CLI needs equivalent deployment and discovery-root permissions, and the resource provider must be registered beforehand when it isn't already registered:

```powershell
az login
$subscriptionId = '<subscription-id>'
az deployment sub what-if --subscription $subscriptionId --name storage-discovery --location canadacentral --template-file .\infra\main.bicep
az deployment sub create --subscription $subscriptionId --name storage-discovery --location canadacentral --template-file .\infra\main.bicep
```

For example, append `--parameters workspaceSku=Standard capacityDetailStatus=Disabled workspaceName=my-discovery` to either command. Use the same parameters for preview and deployment. Don't enable Capacity details with `workspaceSku=Free`.

This button is intended for initial workspace creation. Before redeploying an existing workspace, explicitly preserve its current roots, scopes, prefixes, tags, SKU, and Capacity details setting in the parameters; ARM deployments apply the template's desired state.

## View insights

After deployment, open the workspace in the Azure portal and select **Reports**. Initial insights can take up to 24 hours to appear; Capacity details can take up to 48 hours. Check the report's coverage information before drawing conclusions.

Storage Discovery reports cover Blob Storage and ADLS, not Azure Files, queues, or tables. For the service's reports and coverage limits, see [Get started with Storage Discovery insights](https://learn.microsoft.com/en-us/azure/storage-discovery/get-storage-estate-insights) and [Analyze Blob capacity details](https://learn.microsoft.com/en-us/azure/storage-discovery/analyze-blob-capacity-details).

## Maintainers

`infra/azuredeploy.json` is generated from the Bicep source. After changing `infra/main.bicep` or `infra/workspace.bicep`, regenerate the portal template:

```powershell
az bicep build --file .\infra\main.bicep --outfile .\infra\azuredeploy.json
```

The Deploy to Azure button targets the template on the repository's `main` branch.
