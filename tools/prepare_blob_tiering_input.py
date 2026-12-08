#!/usr/bin/env python3
"""Prepare Blob Tiering Planner CSV from Blob Inventory and Log Analytics."""

from __future__ import annotations

import argparse
import csv
import io
import json
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


PLANNER_COLUMNS = [
    "blob",
    "blob_type",
    "size_bytes",
    "current_tier",
    "tier_age_days",
    "days_unchanged",
    "read_ops",
    "write_ops",
    "read_bytes",
    "usage_status",
]
AUDIT_COLUMNS = [
    "blob",
    "usage_status",
    "read_ops_provenance",
    "write_ops_provenance",
    "read_bytes_provenance",
    "successful_read_requests",
    "successful_write_requests",
    "failed_read_requests",
    "failed_write_requests",
    "delete_requests",
    "read_responses_with_size",
    "read_response_bytes",
]
MAX_BLOBS = 20_000
MAX_CSV_BYTES = 10 * 1024 * 1024
ARM_ACCOUNT_ID = re.compile(
    r"^/subscriptions/([0-9a-f-]{36})/resourceGroups/([^/]+)/providers/"
    r"Microsoft\.Storage/storageAccounts/([a-z0-9]{3,24})$",
    re.IGNORECASE,
)
WORKSPACE_ID = re.compile(r"^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$", re.I)


class CollectorError(Exception):
    """An expected input, Azure CLI, or Azure API failure."""


def run_az(args: list[str]) -> str:
    executable = shutil.which("az") or shutil.which("az.cmd")
    if executable is None:
        raise CollectorError("Azure CLI 'az' was not found. Install it and run 'az login'.")
    try:
        result = subprocess.run(
            [executable, *args],
            check=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
    except FileNotFoundError as problem:
        raise CollectorError("Azure CLI 'az' was not found. Install it and run 'az login'.") from problem
    except subprocess.CalledProcessError as problem:
        detail = problem.stderr.strip() or problem.stdout.strip() or "no error details returned"
        raise CollectorError(f"Azure CLI command failed: {detail}") from problem
    return result.stdout


def parse_utc(value: str, label: str) -> datetime:
    if not isinstance(value, str):
        raise CollectorError(f"{label} must be an ISO-8601 datetime string with a timezone.")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as problem:
        raise CollectorError(f"{label} must be an ISO-8601 datetime with a timezone.") from problem
    if parsed.tzinfo is None:
        raise CollectorError(f"{label} must include a timezone, preferably Z for UTC.")
    return parsed.astimezone(timezone.utc)


def format_utc(value: datetime) -> str:
    return value.strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def observation_days(start: datetime, end: datetime) -> int:
    if end <= start:
        raise CollectorError("--end must be later than --start.")
    window = end - start
    if not 1 <= window.days <= 3660 or window.seconds or window.microseconds:
        raise CollectorError(
            "The observation window must span 1 to 3,660 whole days to match the planner."
        )
    return window.days


def validate_scope(resource_id: str, prefix: str | None) -> tuple[str, str]:
    match = ARM_ACCOUNT_ID.fullmatch(resource_id.rstrip("/"))
    if not match:
        raise CollectorError(
            "--storage-account-id must be a full Microsoft.Storage/storageAccounts resource ID."
        )
    if prefix is None:
        raise CollectorError("--prefix is required to keep the inventory and log query within the selected scope.")
    if "://" in prefix or prefix.count("/") < 1:
        raise CollectorError("--prefix must be a case-sensitive container-relative path.")
    if any(ord(character) < 32 or ord(character) == 127 for character in prefix):
        raise CollectorError("--prefix cannot contain control characters.")
    parts = prefix.split("/")
    checked_parts = parts[:-1] if prefix.endswith("/") else parts
    if prefix.startswith("/") or any(part in {"", ".", ".."} for part in checked_parts):
        raise CollectorError("--prefix must be a container-relative path without empty or relative segments.")
    return match.group(1), match.group(3)


def get_account_defaults(resource_id: str, subscription_id: str) -> tuple[str, str]:
    account = json.loads(
        run_az(
            [
                "storage",
                "account",
                "show",
                "--ids",
                resource_id,
                "--subscription",
                subscription_id,
                "--only-show-errors",
                "--output",
                "json",
            ]
        )
    )
    if not isinstance(account, dict):
        raise CollectorError("Azure CLI returned invalid storage account metadata.")
    sku_info = account.get("sku", {})
    sku = sku_info.get("name", "") if isinstance(sku_info, dict) else ""
    if account.get("kind") != "StorageV2" or not sku.startswith("Standard_"):
        raise CollectorError("The selected account must be Standard general-purpose v2 (StorageV2).")
    default_tier = normalize_tier(account.get("accessTier", ""))
    if default_tier not in {"Hot", "Cool", "Cold"}:
        raise CollectorError("Could not determine the account's default Hot, Cool, or Cold access tier.")
    return str(account.get("name", "")), default_tier


def normalize_tier(value: Any) -> str:
    text = str(value or "").strip()
    return next((tier for tier in ("Hot", "Cool", "Cold", "Archive") if text.casefold() == tier.casefold()), text)


def list_inventory_manifests(
    account_name: str,
    subscription_id: str,
    container: str,
    rule_name: str,
) -> list[str]:
    blobs = json.loads(
        run_az(
            [
                "storage",
                "blob",
                "list",
                "--account-name",
                account_name,
                "--container-name",
                container,
                "--auth-mode",
                "login",
                "--num-results",
                "*",
                "--subscription",
                subscription_id,
                "--only-show-errors",
                "--output",
                "json",
            ]
        )
    )
    if not isinstance(blobs, list) or any(not isinstance(item, dict) for item in blobs):
        raise CollectorError("Azure CLI returned an invalid inventory-container listing.")
    expected_name = f"{rule_name}-manifest.json"
    return [
        item["name"]
        for item in blobs
        if item.get("name", "").rsplit("/", 1)[-1].casefold() == expected_name.casefold()
    ]


def download_blob(
    account_name: str,
    subscription_id: str,
    container: str,
    blob_name: str,
    destination: Path,
) -> None:
    run_az(
        [
            "storage",
            "blob",
            "download",
            "--account-name",
            account_name,
            "--container-name",
            container,
            "--name",
            blob_name,
            "--file",
            str(destination),
            "--auth-mode",
            "login",
            "--subscription",
            subscription_id,
            "--only-show-errors",
            "--output",
            "none",
        ]
    )


def load_latest_inventory(
    account_name: str,
    subscription_id: str,
    container: str,
    rule_name: str,
    temp_dir: Path,
    prefix: str | None = None,
) -> tuple[list[dict[str, str]], str]:
    manifest_names = list_inventory_manifests(account_name, subscription_id, container, rule_name)
    if not manifest_names:
        raise CollectorError(
            f"No manifest for inventory rule {rule_name!r} exists in container {container!r}."
        )

    manifests: list[tuple[datetime, str, dict[str, Any]]] = []
    for index, blob_name in enumerate(manifest_names):
        manifest_path = temp_dir / f"manifest-{index}.json"
        download_blob(account_name, subscription_id, container, blob_name, manifest_path)
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
        except json.JSONDecodeError as problem:
            raise CollectorError(f"Invalid inventory manifest {blob_name!r}: {problem}") from problem
        if not isinstance(manifest, dict):
            raise CollectorError(f"Invalid inventory manifest {blob_name!r}: expected a JSON object.")
        manifest_rule = manifest.get("ruleName")
        manifest_status = manifest.get("status")
        if not isinstance(manifest_rule, str) or not isinstance(manifest_status, str):
            continue
        if manifest_rule.casefold() != rule_name.casefold() or manifest_status.casefold() != "succeeded":
            continue
        definition = manifest.get("ruleDefinition", {})
        if not isinstance(definition, dict):
            raise CollectorError(f"Invalid inventory manifest {blob_name!r}: ruleDefinition must be an object.")
        object_type = definition.get("objectType")
        output_format = definition.get("format")
        if (
            not isinstance(object_type, str)
            or not isinstance(output_format, str)
            or object_type.casefold() != "blob"
            or output_format.casefold() != "csv"
        ):
            continue
        try:
            completed = parse_utc(manifest["inventoryCompletionTime"], "inventoryCompletionTime")
        except (KeyError, CollectorError) as problem:
            raise CollectorError(f"Invalid successful inventory manifest {blob_name!r}: {problem}") from problem
        manifests.append((completed, blob_name, manifest))

    if not manifests:
        raise CollectorError(
            f"No successful CSV blob-inventory run was found for rule {rule_name!r}."
        )
    _, manifest_name, manifest = max(manifests, key=lambda item: item[0])
    definition = manifest["ruleDefinition"]
    filters = definition.get("filters", {})
    if not isinstance(filters, dict):
        raise CollectorError(f"Inventory manifest {manifest_name!r} has invalid filters.")
    blob_types = [str(value).casefold() for value in filters.get("blobTypes", [])]
    if blob_types != ["blockblob"]:
        raise CollectorError("The selected inventory rule must include BlockBlob only.")
    if any(
        filters.get(flag, False)
        for flag in ("includeBlobVersions", "includeSnapshots", "includeDeleted")
    ):
        raise CollectorError(
            "The selected inventory rule must exclude versions, snapshots, and deleted blobs."
        )

    rows: list[dict[str, str]] = []
    seen: set[str] = set()
    files = manifest.get("files", [])
    if not isinstance(files, list):
        raise CollectorError(f"Manifest {manifest_name!r} has an invalid files list.")
    for index, item in enumerate(files):
        if not isinstance(item, dict):
            raise CollectorError(f"Manifest {manifest_name!r} contains an invalid file entry.")
        file_name = item.get("blob")
        if not isinstance(file_name, str) or not file_name:
            raise CollectorError(f"Manifest {manifest_name!r} contains an invalid file entry.")
        file_path = temp_dir / f"inventory-{index}.csv"
        download_blob(account_name, subscription_id, container, file_name, file_path)
        with file_path.open("r", encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream)
            required = {
                "Name",
                "BlobType",
                "Content-Length",
                "AccessTier",
                "AccessTierInferred",
                "AccessTierChangeTime",
            }
            if not reader.fieldnames or not required.issubset(reader.fieldnames):
                raise CollectorError(
                    f"Inventory file {file_name!r} must include {', '.join(sorted(required))}."
                )
            for row in reader:
                if str(row.get("BlobType") or "").strip().casefold() != "blockblob":
                    raise CollectorError(
                        f"Inventory file {file_name!r} contains non-BlockBlob entries."
                    )
                path = blob_path_from_inventory(row.get("Name"))
                if prefix and not path.startswith(prefix):
                    continue
                if path in seen:
                    raise CollectorError(f"Duplicate current blob in inventory: {path!r}.")
                seen.add(path)
                if len(seen) > MAX_BLOBS:
                    raise CollectorError(
                        f"More than {MAX_BLOBS:,} blobs matched. Select a narrower prefix."
                    )
                rows.append(dict(row))
        file_path.unlink()
    return rows, manifest_name


def load_lifetimes(path: Path | None) -> dict[str, str]:
    if path is None:
        return {}
    result: dict[str, str] = {}
    with path.open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if not reader.fieldnames or not {"blob", "days_unchanged"}.issubset(reader.fieldnames):
            raise CollectorError("Lifetime CSV must include the columns blob and days_unchanged.")
        for row in reader:
            blob = row.get("blob") or ""
            days = (row.get("days_unchanged") or "").strip()
            if not blob or not days or not days.isdecimal() or int(days) <= 0:
                raise CollectorError("Lifetime CSV rows need a unique blob path and positive whole days.")
            if blob in result:
                raise CollectorError(f"Duplicate blob path in lifetime CSV: {blob!r}.")
            result[blob] = days
    return result


def blob_path_from_inventory(value: Any) -> str:
    if not isinstance(value, str) or not value:
        raise CollectorError(f"Inventory Name is not a container/blob path: {value!r}.")
    path = value
    if path.startswith("/") or re.match(r"^[A-Za-z][A-Za-z0-9+.-]*://", path) or path.count("/") < 1:
        raise CollectorError(f"Inventory Name is not a container/blob path: {value!r}.")
    return path


def inventory_age(value: Any, now: datetime) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    try:
        changed = parse_utc(text, "AccessTierChangeTime")
    except CollectorError:
        return ""
    age = (now - changed).days
    return str(age) if age >= 0 else ""


def storage_logs_query(
    account_name: str,
    start: datetime,
    end: datetime,
    prefix: str | None,
) -> str:
    def quote(value: str) -> str:
        return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'

    lines = [
        f"let targetAccount = {quote(account_name)};",
        f"let rangeStart = datetime({format_utc(start)});",
        f"let rangeEnd = datetime({format_utc(end)});",
        "StorageBlobLogs",
        "| where TimeGenerated >= rangeStart and TimeGenerated < rangeEnd",
        "| where AccountName =~ targetAccount",
        '| where Category in ("StorageRead", "StorageWrite", "StorageDelete")',
        '| where not(tostring(Uri) matches regex @"(?i)[?&](snapshot|versionid)=")',
        "| extend BlobPath = tostring(parse_url(Uri).Path)",
        '| extend BlobPath = iif(BlobPath startswith_cs "/", substring(BlobPath, 1), BlobPath)',
        '| extend BlobPath = url_decode(replace_string(BlobPath, "+", "%2B"))',
        '| where BlobPath contains "/"',
    ]
    if prefix:
        lines.append(f"| where BlobPath startswith_cs {quote(prefix)}")
    lines.extend(
        [
            "| extend HttpStatus = toint(StatusCode)",
            "| summarize "
            'read_ops=countif(Category == "StorageRead" and '
            "(HttpStatus between (200 .. 299) or HttpStatus == 304)), "
            'write_ops=countif(Category == "StorageWrite" and '
            "(HttpStatus between (200 .. 299) or HttpStatus == 304)), "
            'failed_read_ops=countif(Category == "StorageRead" and HttpStatus >= 400), '
            'failed_write_ops=countif(Category == "StorageWrite" and HttpStatus >= 400), '
            'delete_ops=countif(Category == "StorageDelete"), '
            'read_bytes_observed=countif(Category == "StorageRead" and '
            "(HttpStatus between (200 .. 299) or HttpStatus == 304) and "
            "isnotnull(ResponseBodySize)), "
            'read_bytes=sumif(tolong(ResponseBodySize), Category == "StorageRead" and '
            "(HttpStatus between (200 .. 299) or HttpStatus == 304)) by BlobPath",
        ]
    )
    return "\n".join(lines)


def get_log_token(subscription_id: str) -> str:
    token = run_az(
        [
            "account",
            "get-access-token",
            "--subscription",
            subscription_id,
            "--resource",
            "https://api.loganalytics.io",
            "--query",
            "accessToken",
            "--output",
            "tsv",
        ]
    ).strip()
    if not token:
        raise CollectorError("Azure CLI returned an empty Log Analytics access token.")
    return token


def query_log_analytics(
    workspace_id: str,
    token: str,
    query: str,
    start: datetime,
    end: datetime,
) -> list[dict[str, Any]]:
    url = f"https://api.loganalytics.io/v1/workspaces/{workspace_id}/query"
    body = json.dumps(
        {"query": query, "timespan": f"{format_utc(start)}/{format_utc(end)}"}
    ).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=body,
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=120) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as problem:
        detail = problem.read().decode("utf-8", errors="replace")
        raise CollectorError(
            f"Log Analytics query failed (HTTP {problem.code}): {detail}"
        ) from problem
    except urllib.error.URLError as problem:
        raise CollectorError(f"Could not reach the Log Analytics Query API: {problem.reason}") from problem
    if not isinstance(payload, dict):
        raise CollectorError("Log Analytics query returned an invalid response object.")
    if payload.get("error"):
        raise CollectorError(f"Log Analytics query failed: {payload['error']}")
    tables = payload.get("tables", [])
    if not isinstance(tables, list):
        raise CollectorError("Log Analytics query returned an invalid tables collection.")
    primary = next(
        (
            table
            for table in tables
            if isinstance(table, dict) and table.get("name") == "PrimaryResult"
        ),
        None,
    )
    if primary is None:
        raise CollectorError("Log Analytics query returned no PrimaryResult table.")
    raw_columns = primary.get("columns", [])
    if not isinstance(raw_columns, list) or any(
        not isinstance(column, dict) or not isinstance(column.get("name"), str)
        for column in raw_columns
    ):
        raise CollectorError("Log Analytics query returned invalid result columns.")
    columns = [column["name"] for column in raw_columns]
    required = {
        "BlobPath",
        "read_ops",
        "write_ops",
        "failed_read_ops",
        "failed_write_ops",
        "delete_ops",
        "read_bytes_observed",
        "read_bytes",
    }
    if not required.issubset(columns):
        raise CollectorError("Log Analytics query response is missing required result columns.")
    rows = primary.get("rows", [])
    if not isinstance(rows, list):
        raise CollectorError("Log Analytics query returned an invalid row collection.")
    results = []
    for row in rows:
        if not isinstance(row, list):
            raise CollectorError("Log Analytics query returned an invalid result row.")
        if len(row) != len(columns):
            raise CollectorError("Log Analytics query returned a row with an unexpected column count.")
        results.append(dict(zip(columns, row, strict=True)))
    return results


def aggregate_usage(rows: list[dict[str, Any]]) -> dict[str, dict[str, int]]:
    totals: dict[str, dict[str, int]] = defaultdict(
        lambda: {
            "read_ops": 0,
            "write_ops": 0,
            "failed_read_ops": 0,
            "failed_write_ops": 0,
            "delete_ops": 0,
            "read_bytes_observed": 0,
            "read_bytes": 0,
        }
    )
    for row in rows:
        path = str(row.get("BlobPath") or "")
        if not path or path.count("/") < 1:
            raise CollectorError("Log Analytics returned a result without a container/blob path.")
        for column in totals[path]:
            try:
                value = row.get(column)
                if value is None and column != "read_bytes":
                    raise ValueError("missing aggregate")
                totals[path][column] += int(value or 0)
            except (TypeError, ValueError) as problem:
                raise CollectorError(f"Invalid {column} value for {path!r}.") from problem
    return dict(totals)


def planner_rows(
    inventory: list[dict[str, str]],
    usage: dict[str, dict[str, int]],
    default_tier: str,
    lifetimes: dict[str, str],
    prefix: str | None,
    assume_complete_logs: bool,
    now: datetime,
) -> tuple[list[list[str]], list[list[str]]]:
    planner: list[list[str]] = []
    audit: list[list[str]] = []
    seen: set[str] = set()
    for item in inventory:
        path = blob_path_from_inventory(item.get("Name"))
        if prefix and not path.startswith(prefix):
            continue
        if path in seen:
            raise CollectorError(f"Duplicate current blob in inventory: {path!r}.")
        seen.add(path)
        if len(seen) > MAX_BLOBS:
            raise CollectorError(
                f"More than {MAX_BLOBS:,} blobs matched. Select a narrower prefix."
            )

        measured = usage.get(path)
        if measured is None:
            read_status = write_status = read_bytes_status = (
                "assumed-zero" if assume_complete_logs else "unknown-no-log-match"
            )
            reads = writes = read_bytes = "0" if assume_complete_logs else ""
            measured = {
                "read_ops": 0,
                "write_ops": 0,
                "failed_read_ops": 0,
                "failed_write_ops": 0,
                "delete_ops": 0,
                "read_bytes_observed": 0,
                "read_bytes": 0,
            }
        else:
            read_status = (
                "observed"
                if measured["read_ops"]
                else "assumed-zero"
                if assume_complete_logs
                else "unknown-no-observed-reads"
            )
            write_status = (
                "observed"
                if measured["write_ops"]
                else "assumed-zero"
                if assume_complete_logs
                else "unknown-no-observed-writes"
            )
            reads = str(measured["read_ops"]) if measured["read_ops"] or assume_complete_logs else ""
            writes = str(measured["write_ops"]) if measured["write_ops"] or assume_complete_logs else ""
            if measured["read_ops"] == 0:
                read_bytes = "0" if assume_complete_logs else ""
                read_bytes_status = (
                    "assumed-zero" if assume_complete_logs else "unknown-no-observed-reads"
                )
            elif measured["read_bytes_observed"] == measured["read_ops"]:
                read_bytes = str(measured["read_bytes"])
                read_bytes_status = "observed"
            else:
                read_bytes = ""
                read_bytes_status = "unknown-incomplete-response-size"
        usage_status = (
            f"read_ops={read_status}; write_ops={write_status}; "
            f"read_bytes={read_bytes_status}"
        )

        is_inferred = str(item.get("AccessTierInferred") or "").strip().casefold() in {
            "true",
            "1",
            "yes",
        }
        tier = default_tier if is_inferred else normalize_tier(item.get("AccessTier"))
        blob_type = str(item.get("BlobType") or "").strip()
        if blob_type.casefold() != "blockblob":
            raise CollectorError(f"Unsupported blob type for {path!r}: {blob_type or 'unknown'}.")
        planner.append(
            [
                path,
                "BlockBlob",
                str(item.get("Content-Length") or "").strip(),
                tier,
                inventory_age(item.get("AccessTierChangeTime"), now)
                if tier in {"Cool", "Cold"} and not is_inferred
                else "",
                lifetimes.get(path, ""),
                reads,
                writes,
                read_bytes,
                usage_status,
            ]
        )
        audit.append(
            [
                path,
                usage_status,
                read_status,
                write_status,
                read_bytes_status,
                str(measured["read_ops"]),
                str(measured["write_ops"]),
                str(measured["failed_read_ops"]),
                str(measured["failed_write_ops"]),
                str(measured["delete_ops"]),
                str(measured["read_bytes_observed"]),
                str(measured["read_bytes"]),
            ]
        )
    return planner, audit


def render_csv(columns: list[str], rows: list[list[str]]) -> str:
    output = io.StringIO(newline="")
    writer = csv.writer(output, lineterminator="\r\n")
    writer.writerow(columns)
    writer.writerows(rows)
    return output.getvalue()


def write_output(path: Path, content: str) -> None:
    encoded = content.encode("utf-8-sig")
    if len(encoded) > MAX_CSV_BYTES:
        raise CollectorError(
            f"Output exceeds {MAX_CSV_BYTES // (1024 * 1024)} MiB. Select a narrower prefix."
        )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(encoded)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Build planner CSV from a completed Blob Inventory report and StorageBlobLogs."
    )
    parser.add_argument("--storage-account-id", required=True, help="Account resource ID copied from Discovery.")
    parser.add_argument("--inventory-container", required=True, help="Container holding the inventory manifests and CSV shards.")
    parser.add_argument("--inventory-rule", required=True, help="Blob Inventory rule name to select the latest successful run.")
    parser.add_argument("--workspace-id", required=True, help="Log Analytics workspace GUID containing StorageBlobLogs.")
    parser.add_argument("--start", required=True, help="UTC observation start, e.g. 2026-11-01T00:00:00Z.")
    parser.add_argument("--end", required=True, help="UTC observation end (exclusive), e.g. 2026-12-01T00:00:00Z.")
    parser.add_argument(
        "--prefix",
        required=True,
        help="Case-sensitive container-relative prefix, e.g. container/folder or container/folder/.",
    )
    parser.add_argument("--lifetime-csv", type=Path, help="Optional workload-owner CSV with blob,days_unchanged columns.")
    parser.add_argument("--output", type=Path, default=Path("blob-tiering-input.csv"))
    parser.add_argument(
        "--assume-complete-logs",
        action="store_true",
        help="Treat absent logged reads/writes as zero; use only after validating full-window read/write collection.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        subscription_id, account_name = validate_scope(args.storage_account_id, args.prefix)
        if not WORKSPACE_ID.fullmatch(args.workspace_id):
            raise CollectorError("--workspace-id must be a Log Analytics workspace GUID.")
        start = parse_utc(args.start, "--start")
        end = parse_utc(args.end, "--end")
        observed_days = observation_days(start, end)
        lifetimes = load_lifetimes(args.lifetime_csv)
        account_name, default_tier = get_account_defaults(args.storage_account_id, subscription_id)

        with tempfile.TemporaryDirectory(prefix="blob-tiering-") as directory:
            temp_dir = Path(directory)
            inventory, manifest_name = load_latest_inventory(
                account_name,
                subscription_id,
                args.inventory_container,
                args.inventory_rule,
                temp_dir,
                args.prefix,
            )
            if not inventory:
                raise CollectorError("No current blobs matched the selected inventory rule and prefix.")
            query = storage_logs_query(account_name, start, end, args.prefix)
            token = get_log_token(subscription_id)
            log_rows = query_log_analytics(args.workspace_id, token, query, start, end)

        usage = aggregate_usage(log_rows)
        now = datetime.now(timezone.utc)
        output_rows, audit_rows = planner_rows(
            inventory,
            usage,
            default_tier,
            lifetimes,
            args.prefix,
            args.assume_complete_logs,
            now,
        )
        if not output_rows:
            raise CollectorError("No current blobs matched the selected inventory rule and prefix.")
        output_content = render_csv(PLANNER_COLUMNS, output_rows)
        audit_content = render_csv(AUDIT_COLUMNS, audit_rows)
        audit_path = args.output.with_name(f"{args.output.stem}.audit.csv")
        for path, content in ((args.output, output_content), (audit_path, audit_content)):
            if len(content.encode("utf-8-sig")) > MAX_CSV_BYTES:
                raise CollectorError(
                    f"{path} exceeds {MAX_CSV_BYTES // (1024 * 1024)} MiB. Select a narrower prefix."
                )
        failed_read_index = AUDIT_COLUMNS.index("failed_read_requests")
        failed_write_index = AUDIT_COLUMNS.index("failed_write_requests")
        failed = sum(
            int(row[failed_read_index]) + int(row[failed_write_index])
            for row in audit_rows
        )
        write_output(args.output, output_content)
        write_output(audit_path, audit_content)
        unknown = sum(
            not all(value for value in row[6:9])
            for row in output_rows
        )
        print(f"Inventory run: {manifest_name}")
        print(f"Planner input: {args.output} ({len(output_rows):,} blobs)")
        print(f"Audit file: {audit_path}")
        print(f"Set the planner's Observed days to: {observed_days}")
        print(f"Blobs with incomplete or ambiguous usage fields: {unknown:,}")
        if failed:
            print(f"Failed read/write requests found in logs (see audit file): {failed:,}")
        print("Review the audit file and complete days_unchanged and tier rates before estimating.")
        print("Request counts and response bytes are telemetry, not a billing ledger.")
        if not args.assume_complete_logs:
            print("Unmatched or unobserved usage is blank; the planner will exclude those rows.")
        else:
            print("WARNING: absent request activity was treated as zero by explicit operator assumption.")
        return 0
    except (CollectorError, OSError, json.JSONDecodeError) as problem:
        print(f"Error: {problem}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
