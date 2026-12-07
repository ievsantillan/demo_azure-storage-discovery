# Blob Tiering Planner guide

The planner compares Hot, Cool, and Cold costs for individual blobs and estimates savings for a selected set. It runs locally in your browser: it does not connect to Azure or change storage tiers. The screenshots below use **fictional blobs and rates**, not Azure prices or customer savings.

## 1. Open the planner

From the repository on GitHub, open [`tools/blob-tiering-planner.html`](../tools/blob-tiering-planner.html), select **Download raw file**, and save it as an `.html` file. Open that file in a browser. If you have cloned the repository, open `tools\blob-tiering-planner.html` from your local checkout instead.

Select **Load fictional example** to populate sample blobs and sample rates and calculate the example automatically. The screenshots show this state. For a customer assessment, replace the example with a prepared CSV and the applicable customer rates as described below.

![The load section with the fictional example loaded and a notice that its rates are not Azure pricing.](images/planner-load.png)

## 2. Prepare and load your CSV

The planner does not collect inventory or usage for you. Prepare one UTF-8 CSV for **one Standard GPv2 account** and a single applicable rate and billing cohort:

1. Select **Download CSV header** to get the required column names. Export current base blobs from [Azure Blob Inventory](https://learn.microsoft.com/en-us/azure/storage/blobs/blob-inventory), and obtain expected remaining lifetimes from the workload owner. Exclude snapshots, versions, and deleted blobs.
2. Join each blob to its usage totals for the **same observation window** from Blob service diagnostic logs such as [`StorageBlobLogs`](https://learn.microsoft.com/en-us/azure/azure-monitor/reference/tables/storagebloblogs), or equivalent telemetry. Group billable reads, writes, and bytes retrieved by exact container/blob path. Account for range reads and the operation names used by your endpoint. Verify log coverage before treating a missing join as zero.
3. Populate the fields below, save as CSV, and select **Choose File** under **Prepared CSV (UTF-8)**. A successful import reports the number of blobs loaded. The file may contain at most 20,000 blobs and be no larger than 10 MiB.

| Column | What to provide |
|---|---|
| `blob` | Unique, case-sensitive `container/blob-path`; omit the account URL and SAS token. |
| `blob_type` | `BlockBlob`. Other blob types are not modeled. |
| `size_bytes` | Current content length in bytes. |
| `current_tier` | Effective `Hot`, `Cool`, or `Cold` tier; resolve inferred tiers from the account default. |
| `tier_age_days` | Whole days already spent in the current tier at forecast start. Required for Cool and Cold; Hot may be blank. Do not substitute last modified. |
| `days_unchanged` | Expected whole days until deletion, full overwrite, or the next tier change. |
| `read_ops`, `write_ops`, `read_bytes` | Billable read and write counts and retrieved bytes for the observation window. Blank means unknown, not zero. |

For format only, these fictional rows represent a 1 GiB Hot blob with confirmed zero activity and a 2 GiB Cool blob:

```csv
blob,blob_type,size_bytes,current_tier,tier_age_days,days_unchanged,read_ops,write_ops,read_bytes
example/idle.bin,BlockBlob,1073741824,Hot,,180,0,0,0
example/read.bin,BlockBlob,2147483648,Cool,45,120,10,0,1073741824
```

In real data, use zero only when telemetry supports it. Missing or inconsistent usage leaves the blob visible but excluded from estimates and totals.

## 3. Enter rates and forecast assumptions

![Pricing and forecast inputs populated with fictional rates and a 90-day forecast.](images/planner-assumptions.png)

1. Enter a three-letter **Currency code**, the **Observed days** covered by the usage totals, and the **Forecast days** to model. The forecast for each blob stops at the earlier of the forecast horizon or `days_unchanged`.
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
