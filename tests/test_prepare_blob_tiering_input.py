import csv
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
from io import BytesIO, StringIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.error import HTTPError

from tools import prepare_blob_tiering_input as collector


NOW = datetime(2026, 12, 1, tzinfo=timezone.utc)


def inventory_row(**overrides):
    row = {
        "Name": "container/folder/blob.bin",
        "BlobType": "BlockBlob",
        "Content-Length": "1024",
        "AccessTier": "Hot",
        "AccessTierInferred": "false",
        "AccessTierChangeTime": "",
    }
    return row | overrides


def usage_row(**overrides):
    row = {
        "BlobPath": "container/folder/blob.bin",
        "read_ops": 2,
        "write_ops": 1,
        "failed_read_ops": 0,
        "failed_write_ops": 0,
        "delete_ops": 0,
        "read_bytes_observed": 2,
        "read_bytes": 2048,
    }
    return row | overrides


class CollectorTests(unittest.TestCase):
    def test_observation_window_matches_planner_limits(self):
        self.assertEqual(collector.observation_days(NOW, NOW + timedelta(days=1)), 1)
        self.assertEqual(collector.observation_days(NOW, NOW + timedelta(days=3660)), 3660)
        for duration in (
            timedelta(0),
            timedelta(hours=12),
            timedelta(days=30, seconds=1),
            timedelta(days=3661),
        ):
            with self.subTest(duration=duration):
                with self.assertRaises(collector.CollectorError):
                    collector.observation_days(NOW, NOW + duration)

    def test_main_rejects_unrepresentable_window_before_azure_calls(self):
        args = [
            "--storage-account-id",
            "/subscriptions/12345678-1234-1234-1234-123456789012/resourceGroups/rg/providers/Microsoft.Storage/storageAccounts/sample",
            "--inventory-container", "inventory",
            "--inventory-rule", "weekly",
            "--workspace-id", "12345678-1234-1234-1234-123456789012",
            "--start", "2026-11-01T00:00:00Z",
            "--end", "2026-11-01T12:00:00Z",
            "--prefix", "container/",
        ]
        stderr = StringIO()
        with patch.object(collector, "run_az") as run_az, redirect_stderr(stderr):
            self.assertEqual(collector.main(args), 1)
        run_az.assert_not_called()
        self.assertIn("1 to 3,660 whole days", stderr.getvalue())

    def test_validate_scope_requires_storage_account_resource_id(self):
        subscription, account = collector.validate_scope(
            "/subscriptions/12345678-1234-1234-1234-123456789012/resourceGroups/rg/providers/Microsoft.Storage/storageAccounts/sample",
            "container/folder/",
        )
        self.assertEqual(subscription, "12345678-1234-1234-1234-123456789012")
        self.assertEqual(account, "sample")
        with self.assertRaises(collector.CollectorError):
            collector.validate_scope("https://sample.blob.core.windows.net", None)
        with self.assertRaises(collector.CollectorError):
            collector.validate_scope(
                "/subscriptions/12345678-1234-1234-1234-123456789012/resourceGroups/rg/providers/Microsoft.Storage/storageAccounts/sample",
                "https://sample.blob.core.windows.net/container",
            )
        with self.assertRaises(collector.CollectorError):
            collector.validate_scope(
                "/subscriptions/12345678-1234-1234-1234-123456789012/resourceGroups/rg/providers/Microsoft.Storage/storageAccounts/sample",
                "container/\n| project",
            )
        with self.assertRaises(collector.CollectorError):
            collector.validate_scope(
                "/subscriptions/12345678-1234-1234-1234-123456789012/resourceGroups/rg/providers/Microsoft.Storage/storageAccounts/sample",
                None,
            )
        self.assertEqual(
            collector.validate_scope(
                "/subscriptions/12345678-1234-1234-1234-123456789012/resourceGroups/rg/providers/Microsoft.Storage/storageAccounts/sample",
                "container/report 2026?+%",
            )[1],
            "sample",
        )

    def test_run_az_resolves_windows_command_path(self):
        with (
            patch.object(collector.shutil, "which", side_effect=[None, r"C:\Azure CLI\az.cmd"]),
            patch.object(
                collector.subprocess,
                "run",
                return_value=SimpleNamespace(stdout="ok"),
            ) as run,
        ):
            self.assertEqual(collector.run_az(["account", "show"]), "ok")
        self.assertEqual(
            run.call_args.args[0],
            [r"C:\Azure CLI\az.cmd", "account", "show"],
        )

    def test_cold_account_default_is_supported(self):
        with patch.object(
            collector,
            "run_az",
            return_value=json.dumps(
                {
                    "kind": "StorageV2",
                    "sku": {"name": "Standard_LRS"},
                    "accessTier": "Cold",
                    "name": "sample",
                }
            ),
        ):
            self.assertEqual(
                collector.get_account_defaults("account-id", "subscription-id"),
                ("sample", "Cold"),
            )

    def test_storage_query_uses_parsed_path_and_excludes_versions_and_snapshots(self):
        query = collector.storage_logs_query(
            "sample",
            NOW,
            NOW,
            "container/report-2026",
        )
        self.assertIn("BlobPath = tostring(parse_url(Uri).Path)", query)
        self.assertIn('iif(BlobPath startswith_cs "/", substring(BlobPath, 1), BlobPath)', query)
        self.assertIn(r'not(tostring(Uri) matches regex @"(?i)[?&](snapshot|versionid)=")', query)
        self.assertIn('url_decode(replace_string(BlobPath, "+", "%2B"))', query)
        self.assertLess(
            query.index("url_decode("),
            query.index('startswith_cs "container/report-2026"'),
        )

    def test_inventory_blob_paths_preserve_whitespace(self):
        self.assertEqual(
            collector.blob_path_from_inventory("container/blob "),
            "container/blob ",
        )

    def test_aggregate_preserves_decoded_path_case_and_literal_percent_and_plus(self):
        aggregated = collector.aggregate_usage(
            [
                usage_row(BlobPath="Container/a/b", read_ops=1, read_bytes_observed=1),
                usage_row(BlobPath="container/a%2Fb", read_ops=3, read_bytes_observed=3),
                usage_row(BlobPath="container/a+b", read_ops=4, read_bytes_observed=4),
            ]
        )
        self.assertIn("Container/a/b", aggregated)
        self.assertIn("container/a%2Fb", aggregated)
        self.assertIn("container/a+b", aggregated)

    def test_main_writes_matching_usage_and_reports_failed_requests(self):
        blob = "container/space here/blob%2F++name"
        manifest_name = "run/weekly-manifest.json"
        inventory_name = "run/weekly.csv"
        manifest = {
            "ruleName": "weekly",
            "status": "Succeeded",
            "inventoryCompletionTime": "2026-11-30T12:00:00Z",
            "ruleDefinition": {
                "objectType": "Blob",
                "format": "Csv",
                "filters": {"blobTypes": ["blockBlob"]},
            },
            "files": [{"blob": inventory_name}],
        }
        files = {
            manifest_name: json.dumps(manifest),
            inventory_name: (
                "Name,BlobType,Content-Length,AccessTier,AccessTierInferred,AccessTierChangeTime\n"
                f"{blob},BlockBlob,1024,Hot,false,\n"
                "container/space here/unmatched,BlockBlob,2048,Hot,false,\n"
                "container/other/blob,BlockBlob,1,Hot,false,\n"
            ),
        }
        log_row = usage_row(
            BlobPath=blob,
            read_ops=1,
            write_ops=1,
            failed_read_ops=1,
            failed_write_ops=2,
            read_bytes_observed=1,
            read_bytes=100,
        )
        columns = list(log_row)
        payload = {
            "tables": [{
                "name": "PrimaryResult",
                "columns": [{"name": name} for name in columns],
                "rows": [[log_row[name] for name in columns]],
            }]
        }

        def fake_az(args):
            if args[:3] == ["storage", "account", "show"]:
                return json.dumps({
                    "name": "sample",
                    "kind": "StorageV2",
                    "sku": {"name": "Standard_LRS"},
                    "accessTier": "Hot",
                })
            if args[:3] == ["storage", "blob", "list"]:
                return json.dumps([{"name": manifest_name}])
            if args[:3] == ["storage", "blob", "download"]:
                name = args[args.index("--name") + 1]
                destination = Path(args[args.index("--file") + 1])
                destination.write_text(files[name], encoding="utf-8")
                return ""
            if args[:2] == ["account", "get-access-token"]:
                return "test-token"
            self.fail(f"Unexpected Azure CLI arguments: {args}")

        def fake_urlopen(request, timeout):
            self.assertEqual(timeout, 120)
            body = json.loads(request.data)
            self.assertIn('startswith_cs "container/space here/"', body["query"])
            return BytesIO(json.dumps(payload).encode("utf-8"))

        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "planner.csv"
            lifetime = Path(directory) / "lifetimes.csv"
            lifetime.write_text(f"blob,days_unchanged\n{blob},90\n", encoding="utf-8")
            args = [
                "--storage-account-id",
                "/subscriptions/12345678-1234-1234-1234-123456789012/resourceGroups/rg/providers/Microsoft.Storage/storageAccounts/sample",
                "--inventory-container", "inventory",
                "--inventory-rule", "weekly",
                "--workspace-id", "12345678-1234-1234-1234-123456789012",
                "--start", "2026-11-01T00:00:00Z",
                "--end", "2026-12-01T00:00:00Z",
                "--prefix", "container/space here/",
                "--lifetime-csv", str(lifetime),
                "--output", str(output),
            ]
            stdout = StringIO()
            with (
                patch.object(collector, "run_az", side_effect=fake_az),
                patch.object(collector.urllib.request, "urlopen", side_effect=fake_urlopen),
                redirect_stdout(stdout),
            ):
                self.assertEqual(collector.main(args), 0)
            with output.open(encoding="utf-8-sig", newline="") as stream:
                planner = list(csv.DictReader(stream))
            with output.with_name("planner.audit.csv").open(
                encoding="utf-8-sig", newline=""
            ) as stream:
                audit = list(csv.DictReader(stream))

        self.assertEqual([row["blob"] for row in planner], [blob, "container/space here/unmatched"])
        self.assertEqual(
            [planner[0][column] for column in ("days_unchanged", "read_ops", "write_ops", "read_bytes")],
            ["90", "1", "1", "100"],
        )
        self.assertEqual(planner[1]["read_ops"], "")
        self.assertEqual(audit[0]["failed_read_requests"], "1")
        self.assertEqual(audit[0]["failed_write_requests"], "2")
        self.assertIn("Set the planner's Observed days to: 30", stdout.getvalue())
        self.assertIn("Failed read/write requests found in logs (see audit file): 3", stdout.getvalue())

    def test_usage_join_and_inferred_tier_use_account_default(self):
        rows, _ = collector.planner_rows(
            [
                inventory_row(
                    AccessTier="Hot",
                    AccessTierInferred="true",
                    AccessTierChangeTime="2026-01-01T00:00:00Z",
                )
            ],
            {"container/folder/blob.bin": usage_row()},
            "Cool",
            {"container/folder/blob.bin": "90"},
            None,
            False,
            NOW,
        )
        self.assertEqual(
            rows[0],
            [
                "container/folder/blob.bin",
                "BlockBlob",
                "1024",
                "Cool",
                "",
                "90",
                "2",
                "1",
                "2048",
                "read_ops=observed; write_ops=observed; read_bytes=observed",
            ],
        )

    def test_missing_non_inferred_tier_is_not_guessed(self):
        rows, _ = collector.planner_rows(
            [inventory_row(AccessTier="", AccessTierInferred="false")],
            {},
            "Hot",
            {},
            None,
            False,
            NOW,
        )
        self.assertEqual(rows[0][3], "")

    def test_missing_usage_is_blank_unless_zero_assumption_is_explicit(self):
        inventory = [inventory_row()]
        conservative, audit = collector.planner_rows(
            inventory, {}, "Hot", {}, None, False, NOW
        )
        assumed, _ = collector.planner_rows(inventory, {}, "Hot", {}, None, True, NOW)
        self.assertEqual(conservative[0][6:9], ["", "", ""])
        self.assertEqual(assumed[0][6:9], ["0", "0", "0"])
        self.assertIn("assumed-zero", assumed[0][9])
        self.assertIn("unknown-no-log-match", audit[0][1])
        self.assertEqual(len(assumed[0]), len(collector.PLANNER_COLUMNS))
        self.assertEqual(len(audit[0]), len(collector.AUDIT_COLUMNS))

    def test_assumed_zero_provenance_is_per_usage_field(self):
        rows, audit = collector.planner_rows(
            [inventory_row()],
            {
                "container/folder/blob.bin": usage_row(
                    read_ops=1,
                    write_ops=0,
                    read_bytes_observed=1,
                    read_bytes=512,
                )
            },
            "Hot",
            {},
            None,
            True,
            NOW,
        )
        self.assertEqual(rows[0][6:9], ["1", "0", "512"])
        self.assertEqual(
            audit[0][2:5],
            ["observed", "assumed-zero", "observed"],
        )
        self.assertIn("write_ops=assumed-zero", rows[0][9])

    def test_missing_response_size_stays_unknown_even_with_zero_assumption(self):
        rows, _ = collector.planner_rows(
            [inventory_row()],
            {
                "container/folder/blob.bin": usage_row(
                    read_ops=1,
                    write_ops=0,
                    read_bytes_observed=0,
                    read_bytes=0,
                )
            },
            "Hot",
            {},
            None,
            True,
            NOW,
        )
        self.assertEqual(rows[0][6:9], ["1", "0", ""])
        self.assertIn("read_bytes=unknown-incomplete-response-size", rows[0][9])

    def test_duplicate_inventory_paths_are_rejected(self):
        with self.assertRaisesRegex(collector.CollectorError, "Duplicate current blob"):
            collector.planner_rows(
                [inventory_row(), inventory_row()],
                {},
                "Hot",
                {},
                None,
                False,
                NOW,
            )

    def test_latest_successful_manifest_ignores_pending_run(self):
        completed_manifest = {
            "ruleName": "weekly",
            "status": "Succeeded",
            "inventoryCompletionTime": "2026-11-30T12:00:00Z",
            "ruleDefinition": {
                "objectType": "Blob",
                "format": "Csv",
                "filters": {
                    "blobTypes": ["blockBlob"],
                    "includeSnapshots": False,
                    "includeBlobVersions": False,
                },
            },
            "files": [{"blob": "2026/11/30/weekly.csv"}],
        }
        pending_manifest = {"ruleName": "weekly", "status": "Pending"}
        file_data = {
            "run-one/weekly-manifest.json": json.dumps(completed_manifest),
            "run-two/weekly-manifest.json": json.dumps(pending_manifest),
            "2026/11/30/weekly.csv": (
                "Name,BlobType,Content-Length,AccessTier,AccessTierInferred,AccessTierChangeTime\n"
                "container/blob,BlockBlob,1024,Hot,false,\n"
            ),
        }

        def fake_download(_account, _subscription, _container, blob_name, destination):
            destination.write_text(file_data[blob_name], encoding="utf-8")

        with tempfile.TemporaryDirectory() as directory:
            with (
                patch.object(
                    collector,
                    "list_inventory_manifests",
                    return_value=[
                        "run-one/weekly-manifest.json",
                        "run-two/weekly-manifest.json",
                    ],
                ),
                patch.object(collector, "download_blob", side_effect=fake_download),
            ):
                rows, manifest_name = collector.load_latest_inventory(
                    "account",
                    "subscription",
                    "inventory",
                    "weekly",
                    Path(directory),
                    "container/blob",
                )
        self.assertEqual(manifest_name, "run-one/weekly-manifest.json")
        self.assertEqual(rows[0]["Name"], "container/blob")

    def test_inventory_prefix_filter_accepts_partial_blob_prefix(self):
        manifest = {
            "ruleName": "weekly",
            "status": "Succeeded",
            "inventoryCompletionTime": "2026-11-30T12:00:00Z",
            "ruleDefinition": {
                "objectType": "Blob",
                "format": "Csv",
                "filters": {
                    "blobTypes": ["blockBlob"],
                    "includeSnapshots": False,
                    "includeBlobVersions": False,
                },
            },
            "files": [{"blob": "2026/11/30/weekly.csv"}],
        }
        file_data = {
            "run-one/weekly-manifest.json": json.dumps(manifest),
            "2026/11/30/weekly.csv": (
                "Name,BlobType,Content-Length,AccessTier,AccessTierInferred,AccessTierChangeTime\n"
                "container/report-2026.csv,BlockBlob,1024,Hot,false,\n"
                "container/report-2025.csv,BlockBlob,1024,Hot,false,\n"
            ),
        }

        def fake_download(_account, _subscription, _container, blob_name, destination):
            destination.write_text(file_data[blob_name], encoding="utf-8")

        with tempfile.TemporaryDirectory() as directory:
            with (
                patch.object(
                    collector,
                    "list_inventory_manifests",
                    return_value=["run-one/weekly-manifest.json"],
                ),
                patch.object(collector, "download_blob", side_effect=fake_download),
            ):
                rows, _ = collector.load_latest_inventory(
                    "account",
                    "subscription",
                    "inventory",
                    "weekly",
                    Path(directory),
                    "container/report-2026",
                )
        self.assertEqual([row["Name"] for row in rows], ["container/report-2026.csv"])

    def test_query_api_errors_are_reported(self):
        error = HTTPError(
            "https://api.loganalytics.io/query",
            403,
            "Forbidden",
            {},
            BytesIO(b'{"error":{"message":"denied"}}'),
        )
        with patch.object(collector.urllib.request, "urlopen", side_effect=error):
            with self.assertRaisesRegex(collector.CollectorError, "HTTP 403"):
                collector.query_log_analytics(
                    "12345678-1234-1234-1234-123456789012",
                    "token",
                    "query",
                    NOW,
                    NOW,
                )

    def test_csv_output_keeps_planner_header_and_quotes_blob_paths(self):
        rows = [["container/folder,one.bin", "BlockBlob", "1", "Hot", "", "90", "0", "0", "0"]]
        parsed = list(csv.reader(collector.render_csv(collector.PLANNER_COLUMNS, rows).splitlines()))
        self.assertEqual(parsed[0], collector.PLANNER_COLUMNS)
        self.assertEqual(parsed[1][0], "container/folder,one.bin")


if __name__ == "__main__":
    unittest.main()
