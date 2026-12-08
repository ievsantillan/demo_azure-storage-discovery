# Blob Tiering Planner guide

The planner compares Hot, Cool, and Cold costs for individual blobs and estimates savings for a selected set. It runs locally in your browser: it does not connect to Azure or change storage tiers. The screenshots below use **fictional blobs and rates**, not Azure prices or customer savings.

## 1. Open the planner

From the [repository on GitHub](https://github.com/ievsantillan/demo_azure-storage-discovery), open [`tools/blob-tiering-planner.html`](../tools/blob-tiering-planner.html), select **Download raw file**, and save it as an `.html` file. Open that file in a browser. If you have cloned the repository, open `tools\blob-tiering-planner.html` from your local checkout instead. The collector is a separate Python script: choose **Code > Download ZIP** in the repository so the `tools` folder is available locally.

The screenshots show **Load fictional example**, but customers do not need to use it. For a customer assessment, prepare a CSV and enter the applicable customer rates as described below.

![The load section with the fictional example loaded and a notice that its rates are not Azure pricing.](images/planner-load.png)

## 2. Prepare and load your CSV

**Storage Discovery does not contain a ready-made planner CSV.** Discovery helps choose accounts or prefixes to investigate. The local collector below can join an existing Blob Inventory report with per-blob usage telemetry, but the customer or their data team must provide the inventory/log configuration, expected blob lifetime, and applicable rates. Prepare one UTF-8 CSV for **one Standard GPv2 account** and a single applicable rate and billing cohort.

The collector is an opt-in local pilot, not part of the Storage Discovery workspace. It uses the customer's Azure CLI sign-in to read existing Azure data; it does not create resources, configure inventory or logging, change tiers, or populate rates. Storage Discovery remains the scope-selection step, while the collector performs the inventory/log join.

### Start with Storage Discovery

1. In the Azure portal, open the **Storage Discovery workspace > Reports** and select the scope and account to investigate. Use **Activity** to understand transaction trends and **Capacity details** to investigate tier and recency, size distribution, and minimum-retention exposure.
2. In **Capacity details**, use **Size by tier and recency** to find candidate data in a hotter tier. Select **View resources** to identify the relevant accounts, containers, or configured prefixes; use **Download as CSV** if you want to share those aggregate findings. Check report coverage and whether last-access tracking is enabled before interpreting recency. See [Analyze Blob capacity details](https://learn.microsoft.com/en-us/azure/storage-discovery/analyze-blob-capacity-details).
3. Use those findings to select the account and prefix for the inventory and usage collection below. Capacity details requires Standard with advanced capacity insights enabled; initial data can take up to 48 hours and preview coverage limits apply.

Capacity details aggregates metadata by account, container, or configured prefix; it does **not** list individual blobs. The Activity report supplies aggregate activity, not the per-blob usage totals needed by the planner. Consequently, a downloaded Discovery report cannot be imported directly as the planner CSV. Do not spread an aggregate count or cost evenly over blobs as if it were measured per-blob usage.

### A. Obtain a blob inventory report

1. In the [Azure portal](https://portal.azure.com/), open the target **Storage account**. Under **Data management**, select **Blob inventory**. If a suitable report already exists, use that rule and its destination container rather than creating another.
2. Otherwise select **Add your first inventory rule** (or add a rule), name it, and select an **existing** destination container in that account. Choose object type **Blob**, subtype **Block blob**, CSV format, and a daily or weekly schedule. Leave snapshots, versions, and deleted blobs out. Optionally filter to the container or prefix under review.
3. Configure the rule for **BlockBlob only**, CSV format, and no versions, snapshots, or deleted blobs. Include `Name`, `BlobType`, `Content-Length`, `AccessTier`, `AccessTierInferred`, and `AccessTierChangeTime`; save the rule. The [inventory policy schema](https://learn.microsoft.com/en-us/dotnet/api/azure.resourcemanager.storage.models.blobinventorypolicydefinition.schemafields?view=azure-dotnet) lists `AccessTierInferred` even though the general inventory field table omits it. If the portal does not offer it, ask an administrator to configure the rule's `schemaFields` using the [inventory policy instructions](https://learn.microsoft.com/en-us/azure/storage/blobs/blob-inventory-how-to); preserve all existing rules because policy updates replace the full policy.
4. After a successful run, open the selected destination container under **Data storage > Containers** in the same storage account. Find the run's `YYYY/MM/DD/HH-MM-SS/<rule-name>` folder and inspect the manifest for the report files. The collector downloads the files itself; download them manually only for the fallback workflow. Runs are scheduled, not immediate; large runs can take longer. Use a recent report and check the run status and coverage.

Creating or changing an inventory rule requires storage-account management permissions; downloading its reports requires access to the destination container, such as **Storage Blob Data Reader**. Inventory and stored report files can incur charges. The inventory includes blob properties, **not** per-blob read/write counts or retrieved bytes.

### B. Obtain per-blob usage

First check whether suitable telemetry already exists for the account and period. If not, an administrator can enable Blob service resource logs:

1. In the storage account, open **Monitoring > Diagnostic settings**, select **blob** as the service, and choose **Add diagnostic setting**. Name it, select **StorageRead** and **StorageWrite**, choose **Send to Log Analytics workspace**, select a workspace, choose the resource-specific destination table when offered, and save. See [collect resource logs](https://learn.microsoft.com/en-us/azure/azure-monitor/data-collection/tutorial-resource-logs) and [monitor Blob Storage](https://learn.microsoft.com/en-us/azure/storage/blobs/monitor-blob-storage).
2. Wait for a representative observation period, for example 30 days. Logs begin after collection is configured; they do not backfill earlier requests. Select a retention period long enough for the analysis. Diagnostic configuration needs appropriate management permissions, and analysts need permission to query the workspace, such as **Log Analytics Reader**. Log ingestion, retention, and queries may incur costs.
3. Open the destination **Log Analytics workspace > Logs**. The resource-specific table is [`StorageBlobLogs`](https://learn.microsoft.com/en-us/azure/azure-monitor/reference/tables/storagebloblogs). In a shared workspace, filter to the intended account and observation window. The following **inspection query**, not a planner-ready aggregate, returns request details without the URI query string. Replace the account name and UTC dates; the end is exclusive.

```kusto
let account = "<storage-account-name>";
let start = datetime(2026-01-01T00:00:00Z);
let end = datetime(2026-01-31T00:00:00Z);
StorageBlobLogs
| where TimeGenerated >= start and TimeGenerated < end
| where AccountName =~ account
| project TimeGenerated, AccountName, Category, OperationName, StatusCode,
          ResponseBodySize, UriWithoutQuery = tostring(split(Uri, "?")[0])
```

Set the Logs time-range control to include the specified dates. You can run this query to inspect coverage and request details. The local collector queries the Logs API directly, so exporting query results is not required. Restrict access to any output: blob paths and usage patterns can be sensitive. This query deliberately omits URI query strings, which may contain SAS tokens.

**Logs are evidence, not a billing ledger.** Storage requests are logged on a best-effort basis, and failed requests and different operations may be billable differently. `ResponseBodySize` is response-body bytes, not automatically billable retrieval bytes, and `_IsBillable` describes log ingestion, not the storage transaction. Have the data or FinOps team validate operation names, statuses, range reads, bytes, endpoint behavior, and billing mapping for the workload; reconcile against available account-level metrics and billing. Do not silently interpret a missing log row as zero: use zero only if independent evidence supports it. Otherwise leave usage blank and the planner will exclude that blob.

### C. Run the local collector (recommended pilot)

The collector joins the latest successful CSV inventory run for a rule with the selected account's `StorageBlobLogs` rows. It supports Standard GPv2 accounts with Hot, Cool, or Cold defaults and BlockBlob-only reports. It requires Python 3.10 or later, the Azure CLI, and an existing `az login` session. Use public Azure; sovereign-cloud Log Analytics endpoints are not currently configurable.

Before running it, confirm that:

- The inventory destination container is in the **same storage account** and the named rule's latest completed run includes the scope being investigated.
- The signed-in identity can read account metadata, has **Storage Blob Data Reader** access to the inventory container, and can query the Log Analytics workspace (for example, **Log Analytics Reader**).
- The workspace contains resource-specific `StorageBlobLogs` for the whole UTC observation window, with both read and write categories collected. Logs are best-effort and are not backfilled.
- The customer or workload owner can provide `days_unchanged` and the applicable rate card separately. The optional lifetime CSV must have exact `blob,days_unchanged` columns and case-sensitive `container/blob-path` names.

Find the storage-account resource ID on the account's **Overview** page using **JSON View** (or **Properties**). Find the workspace GUID on the Log Analytics workspace **Overview** as **Workspace ID**. Run the script from the repository root in PowerShell. Use the account resource ID selected in Storage Discovery, the inventory rule and destination container, and that workspace GUID. The end timestamp is exclusive; the collector requires a whole-day observation window from 1 to 3,660 days and prints the value to enter as the planner's **Observed days**. `--prefix` is required to scope both inventory rows and the log query; use the literal, case-sensitive container-relative name, not a URL-encoded path. For example, a folder named `my folder` containing a literal `+` can use `container/my folder/a+`. In PowerShell, quote the prefix with single quotes and double any embedded apostrophe.

The optional lifetime CSV must preserve each blob name exactly (including any leading or trailing spaces in a valid name). For example:

```csv
blob,days_unchanged
container/folder/report-2026.csv,180
container/folder/archive.bin,365
```

```powershell
az login
python .\tools\prepare_blob_tiering_input.py `
  --storage-account-id "/subscriptions/<subscription-id>/resourceGroups/<resource-group>/providers/Microsoft.Storage/storageAccounts/<account-name>" `
  --inventory-container "<inventory-destination-container>" `
  --inventory-rule "<inventory-rule-name>" `
  --workspace-id "<log-analytics-workspace-guid>" `
  --start "2026-11-01T00:00:00Z" `
  --end "2026-12-01T00:00:00Z" `
  --prefix 'container/folder' `
  --lifetime-csv .\blob-lifetime.csv `
  --output .\blob-tiering-input.csv
```

The script uses `az storage ... --auth-mode login` and requests a Log Analytics token from Azure CLI for the API call. Tokens are held in memory; downloaded inventory shards are kept in a temporary directory and removed when the command exits. It filters each shard as it is read and retains only matching rows in memory, but it still downloads every shard listed in the selected inventory run; a narrow prefix reduces processing and output size, not inventory download volume. The two output files remain on your computer: `blob-tiering-input.csv` for the planner and `blob-tiering-input.audit.csv` for request counts, field-by-field observed/assumed/unknown provenance, failed requests, and response-size coverage. Existing files with those names are overwritten. Protect the outputs as sensitive customer data.

By default, unmatched or incomplete usage stays blank, so the planner excludes those rows from estimates. `--assume-complete-logs` explicitly treats absent request activity as zero only after the operator has verified complete, representative read/write logging for the full window. Assumptions are labeled separately from observed values in both CSV outputs and the planner evidence column. This option does not fill in missing response-size evidence for a logged read. The collector counts successful 2xx/304 read and write log rows and sums `ResponseBodySize` where present; these are telemetry indicators, **not billable transaction or retrieval-byte calculations**. Have the workload/FinOps team validate operation names, statuses, range reads, endpoint behavior, and billing mapping before using estimates.

For safe scope, the script rejects reports containing non-BlockBlob types, versions, snapshots, or deleted blobs, and excludes snapshot/version requests from the base-blob log join. It requires `AccessTierInferred` to resolve account-inherited tiers. Inferred Cool/Cold tiers have unknown tier age, so their `tier_age_days` stays blank. It limits a run to 20,000 matching blobs and 10 MiB per output file; narrow the prefix if either limit is exceeded. If no lifetime CSV is provided, `days_unchanged` stays blank and those rows cannot be estimated until the lifetime is supplied.

### D. Manual preparation fallback and planner schema

If you do not use the collector, or need to review/correct its output, select **Download CSV header** in the planner. In a spreadsheet, data pipeline, or other trusted processing tool, create one row per current base blob in the inventory:

1. Map inventory `Name` to `blob` as `container/blob-path`, `BlobType` to `blob_type`, `Content-Length` to `size_bytes`, and `AccessTier` to `current_tier`. Resolve inferred tiers from the account default. Keep path case and decode URL-encoded log paths when matching; remove the account host and query string. Match against the exact inventory path, and investigate unmatched or ambiguous paths.
2. Classify attributable requests using the workload-specific billing mapping, then aggregate read counts, write counts, and retrieved bytes per blob across the **same** observation window. Populate `read_ops`, `write_ops`, and `read_bytes`. Do not guess missing values or attribute account/container operations to a blob. Use that window's length for **Observed days** in the planner.
3. Calculate whole `tier_age_days` at forecast start from `AccessTierChangeTime` for Cool or Cold. If that time is missing or unreliable, leave it blank; do not substitute last modified. Ask the workload owner for `days_unchanged`, the expected days until deletion, full overwrite, or the next tier change.
4. Save the joined data with the required header below as UTF-8 CSV and select **Choose File** under **Prepared CSV (UTF-8)**. A successful import reports the number of blobs loaded. Each file may contain at most 20,000 blobs and be no larger than 10 MiB. An optional `usage_status` column is supported; the collector adds it to identify observed, assumed-zero, and unknown fields. It is not required for manually prepared CSVs.

| Column | What to provide |
|---|---|
| `blob` | Unique, case-sensitive `container/blob-path`; omit the account URL and SAS token. |
| `blob_type` | `BlockBlob`. Other blob types are not modeled. |
| `size_bytes` | Current content length in bytes. |
| `current_tier` | Effective `Hot`, `Cool`, or `Cold` tier; resolve inferred tiers from the account default. |
| `tier_age_days` | Whole days already spent in the current tier at forecast start. Required for Cool and Cold; Hot may be blank. Do not substitute last modified. |
| `days_unchanged` | Expected whole days until deletion, full overwrite, or the next tier change. |
| `read_ops`, `write_ops`, `read_bytes` | Read/write request counts and response bytes for the observation window. Blank means unknown, not zero; these are not automatically billable units. |
| `usage_status` (optional) | Per-field provenance appended by the collector. Keep it when editing collector output so assumed zeros remain distinguishable from observed values. |

For format only, these fictional rows represent a 1 GiB Hot blob with confirmed zero activity and a 2 GiB Cool blob:

```csv
blob,blob_type,size_bytes,current_tier,tier_age_days,days_unchanged,read_ops,write_ops,read_bytes
example/idle.bin,BlockBlob,1073741824,Hot,,180,0,0,0
example/read.bin,BlockBlob,2147483648,Cool,45,120,10,0,1073741824
```

In real data, use zero only when telemetry supports it. Missing or inconsistent usage leaves the blob visible but excluded from estimates and totals.

## 3. Enter rates and forecast assumptions

![Pricing and forecast inputs populated with fictional rates and a 90-day forecast.](images/planner-assumptions.png)

1. Enter a three-letter **Currency code**, **Observed days** equal to the exact whole-day duration between the collector's `--start` and exclusive `--end` timestamps, and the **Forecast days** to model. Do not leave the default value unless it matches that observation window. The forecast for each blob stops at the earlier of the forecast horizon or `days_unchanged`.
2. Set **Read activity multiplier** to `1` for the observed rate, or another value to explore a different read volume. It scales both read operations and bytes retrieved.
3. Leave **Compare with** at **Recommended tier** to compare each blob with its lowest modeled-cost tier, including staying where it is. To compare a particular destination instead, select **Hot**, **Cool**, or **Cold**.
4. Enter the customer's applicable rates for each tier: capacity per GiB-month, reads and writes per 10,000 operations, retrieval per GiB, and minimum billable bytes per blob. Use rates for the account's region, redundancy, endpoints, currency, and billing agreement. Enter zero only for meters with no charge or no minimum. The sample rates are fictional; loading a real CSV after the example clears them.
5. Confirm the eligibility checkbox and select **Calculate estimates**. Changing an assumption clears the displayed estimates; select **Calculate estimates** again to refresh them.

See [Azure Blob Storage pricing](https://azure.microsoft.com/pricing/details/storage/blobs/) and the customer's agreement for rates. Split the input when different rates or billing rules apply.

## 4. Review, select, and export

![Fictional recommendations, selected-set totals, and one blob excluded because usage is missing.](images/planner-results.png)

- **Current** is the existing tier; **Recommended** is the lowest modeled-cost choice; **Modeled tier** is the recommendation or the explicitly selected destination. A recommendation may be to stay in the current tier.
- The tool initially selects all modeled blobs. Clear individual checkboxes, use **Clear selection**, or filter by path and choose **Select matching estimates**. Selections outside the filter still count in the totals. Use **Previous** and **Next** for additional pages.
- **Current cost** and **Proposed cost** are summed for the selected blobs over their modeled periods. **Estimated net savings** is current minus proposed cost; a negative value means the proposed scenario costs more. **Proposed move and early-exit fees** is included in proposed cost, not an additional amount to subtract.
- To compare the same selected blobs against a specific tier, change **Compare with** and calculate again. The selected set is retained across scenario recalculations. Loading a new file resets it.
- Select **Export selected CSV** to download the selected estimates for review. Incomplete or unsupported rows cannot be selected; the **Evidence / eligibility** column explains why.

## 5. Interpret the estimate

The model uses a 30-day month, extrapolates observed usage, and includes tier-change operations and applicable Cool/Cold minimum-residence fees. If the expected exit occurs within the forecast, its early-exit fee is included. Results depend on the input rates, access pattern, expected lifetime, and billing assumptions; review workload and availability requirements before taking action.

This is not a billing forecast or a migration manifest. Premium accounts, Smart tier, Archive/rehydration, retained copies, unallocated transactions, bandwidth, monitoring costs, and taxes are outside the model. For details, see [Azure access-tier pricing and billing](https://learn.microsoft.com/en-us/azure/storage/blobs/access-tiers-overview#pricing-and-billing) and [Azure cost examples](https://learn.microsoft.com/en-us/azure/storage/blobs/blob-storage-estimate-costs).
