# Azure Storage Discovery

[![Deploy to Azure](https://aka.ms/deploytoazurebutton)](https://portal.azure.com/#create/Microsoft.Template/uri/https%3A%2F%2Fraw.githubusercontent.com%2Fievsantillan%2Fdemo_azure-storage-discovery%2Fmain%2Finfra%2Fazuredeploy.json)

Deploy a Storage Discovery workspace from the Azure portal using the button above. By default, the template uses an existing resource group without modifying it; it can optionally create a new group. It does not modify storage accounts or their data.

## Before you deploy

Complete these checks before deploying:

1. **Subscription and tenant:** Select a deployment subscription in the same Microsoft Entra tenant as the storage accounts to discover. You can include roots from multiple subscriptions, but they must be in that tenant.
2. **Deployment permissions:** The identity deploying this subscription-scoped template needs permission to deploy at subscription scope and create the workspace in the target resource group. **Contributor** on the deployment subscription is the straightforward option. A custom role must allow `Microsoft.Resources/deployments/*` and Storage Discovery workspace creation at the relevant scopes; creating a new group also requires resource-group creation permission.
3. **Discovery-root permissions:** The deploying identity needs at least **Reader** on every subscription or resource group in `workspaceRoots`, including `Microsoft.Storage/storageAccounts/read`. The workspace creation access check fails if any root is inaccessible. A workspace can include up to 100 roots by default.
4. **Resource provider:** `Microsoft.StorageDiscovery` must be registered in the deployment subscription. When a subscription Owner or Contributor deploys through the Azure portal, it is registered automatically; otherwise, ask a subscription Owner or Contributor to register it first.
5. **Region and policy:** Choose a [region supported for Storage Discovery](https://learn.microsoft.com/en-us/azure/storage-discovery/deployment-planning#select-an-azure-region-for-your-deployment). The workspace region may differ from the storage accounts' regions. Check your subscription's Azure Policy, naming rules, and service limits as well.

The button uses a subscription-scoped ARM template. In the Azure portal, select the deployment subscription and deployment location, then provide the template parameters.

By default, `createResourceGroup` is `false`: the named group must already exist, and the template does not redeploy it or change its tags. To create a new dedicated group, set `createResourceGroup` to `true`. **Do not set it to `true` for an existing group** unless you intend to redeploy that group and supply its complete required tag set; the default empty tags can clear existing tags.

## Template parameters

| Parameter | Default | Description |
|-----------|---------|-------------|
| `location` | `canadacentral` | Region for the workspace and, if created, the new resource group. |
| `resourceGroupName` | `rg-storage-discovery` | Name of an existing group, or of a new group when `createResourceGroup` is `true`. |
| `createResourceGroup` | `false` | Set to `true` only to create a new dedicated group. The default leaves an existing group and its tags untouched. |
| `resourceGroupTags` | `{}` | Tags for a group deployed when `createResourceGroup` is `true`; ignored when it is `false`. |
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

For example, append `--parameters resourceGroupName=<existing-group> workspaceSku=Standard capacityDetailStatus=Disabled workspaceName=my-discovery` to either command. To create a new group instead, use a unique group name and add `createResourceGroup=true`. Use the same parameters for preview and deployment. Don't enable Capacity details with `workspaceSku=Free`.

This button is intended for initial workspace creation. Before redeploying an existing workspace, explicitly preserve its current roots, scopes, prefixes, tags, SKU, and Capacity details setting in the parameters; ARM deployments apply the template's desired state.

## View insights

After deployment, open the workspace in the Azure portal and select **Reports**. Initial insights can take up to 24 hours to appear; Capacity details can take up to 48 hours. Check the report's coverage information before drawing conclusions.

Storage Discovery reports cover Blob Storage and ADLS, not Azure Files, queues, or tables. For the service's reports and coverage limits, see [Get started with Storage Discovery insights](https://learn.microsoft.com/en-us/azure/storage-discovery/get-storage-estate-insights) and [Analyze Blob capacity details](https://learn.microsoft.com/en-us/azure/storage-discovery/analyze-blob-capacity-details).

## Plan blob tier changes and estimate savings

Storage Discovery helps identify accounts and containers to investigate. The [Blob Tiering Planner](tools/blob-tiering-planner.html) compares **Hot, Cool, and Cold** for individual blobs and totals the estimated cost difference for any selected set. Download the HTML file from GitHub and open it locally in a browser. Use **Load fictional example** to try it without customer data. No Azure credentials are needed; the tool doesn't send data over the network or change blob tiers.

**The handoff is supported by an opt-in local collector:** clone or download this repository, then run [`tools/prepare_blob_tiering_input.py`](tools/prepare_blob_tiering_input.py) to combine a completed Blob Inventory report with `StorageBlobLogs` and produce planner and audit CSVs. The collector uses the customer's Azure CLI sign-in and Python standard library; it does not deploy resources, change diagnostic settings, or modify blobs. It requires an existing inventory rule and suitable logs for the observation window.

For a step-by-step walkthrough with screenshots, Azure portal instructions for obtaining inventory and usage, and CSV preparation guidance, see the [Blob Tiering Planner guide](docs/blob-tiering-planner.md).

1. **Prepare the inventory.** Start with one Standard GPv2 account and a representative container or prefix. Use an existing [Azure Blob Inventory](https://learn.microsoft.com/en-us/azure/storage/blobs/blob-inventory) rule with CSV format, BlockBlob only, and no versions, snapshots, or deleted blobs. Include `Name`, `BlobType`, `Content-Length`, `AccessTier`, `AccessTierInferred`, and `AccessTierChangeTime`. Get each cohort's expected time until removal, overwrite, or another tier change from the workload owner.
2. **Collect and review.** Sign in with `az login`, then follow the [collector instructions](docs/blob-tiering-planner.md#c-run-the-local-collector-recommended-pilot). The collector selects the latest successful inventory run for the named rule, queries the chosen account and UTC window in `StorageBlobLogs`, and writes a planner CSV plus an audit CSV. Missing or incomplete usage stays blank by default; zero-activity assumptions require an explicit option and validated log coverage.
3. **Run the what-if.** Load the generated planner CSV and enter the customer's rates for that account, region, redundancy, and currency. Start with **Recommended tier**, then select a specific destination tier to compare moving the same set. Use the read multiplier to test a busier month. Filter or select blobs, then export the selected estimates for review.

| CSV field | Expected value |
|---|---|
| `blob` | Unique case-sensitive `container/blob-path`, without an account URL or SAS token. |
| `blob_type`, `size_bytes`, `current_tier` | `BlockBlob`, content length in bytes, and effective `Hot`, `Cool`, or `Cold` tier. |
| `tier_age_days` | Whole days already in the current tier at forecast start. Required for Cool and Cold; blank is allowed for Hot. Don't substitute last modified for tier age. |
| `days_unchanged` | Expected whole days the blob will remain before it is deleted, fully overwritten, or changes tier again. |
| `read_ops`, `write_ops`, `read_bytes` | Usage counts and bytes over the observation window. Collector values are log evidence, not automatically billable units; blank means unknown. |

The recommendation is the lowest modeled cost over the forecast, including keeping the current tier. Net savings are **current-tier cost minus proposed cost**; a forced move can have negative savings. The model prorates capacity, extrapolates observed usage, and includes tier-change operations and applicable Cool/Cold early-exit fees. The forecast for each blob stops at the expected exit or forecast horizon, whichever comes first; if a planned exit falls within the horizon, its fee is included. Enter the applicable minimum billable size rather than relying on a universal default. See [Azure billing for access tiers](https://learn.microsoft.com/en-us/azure/storage/blobs/access-tiers-overview#pricing-and-billing) and [Azure cost examples](https://learn.microsoft.com/en-us/azure/storage/blobs/blob-storage-estimate-costs).

Use the results as estimates, not a billing forecast or a migration manifest. Review availability and workload requirements before changing anything. Premium accounts, Smart tier, Archive/rehydration, retained copies, unallocated transactions, bandwidth, and monitoring costs are outside the model. Split inputs by account and applicable price/billing cohort (up to 20,000 blobs or 10 MiB per file).

## Maintainers

`infra/azuredeploy.json` is generated from the Bicep source. After changing `infra/main.bicep` or `infra/workspace.bicep`, regenerate the portal template:

```powershell
az bicep build --file .\infra\main.bicep --outfile .\infra\azuredeploy.json
```

The Deploy to Azure button targets the template on the repository's `main` branch.
