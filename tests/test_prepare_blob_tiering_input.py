import csv
import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from io import BytesIO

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

    def test_aggregate_decodes_uri_path_once_and_preserves_case_and_plus(self):
        aggregated = collector.aggregate_usage(
            [
                usage_row(BlobPath="Container/a%2Fb", read_ops=1, read_bytes_observed=1),
                usage_row(BlobPath="container/a%252Fb", read_ops=3, read_bytes_observed=3),
                usage_row(BlobPath="container/a+b", read_ops=4, read_bytes_observed=4),
            ]
        )
        self.assertIn("Container/a/b", aggregated)
        self.assertIn("container/a%2Fb", aggregated)
        self.assertIn("container/a+b", aggregated)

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
            ["container/folder/blob.bin", "BlockBlob", "1024", "Cool", "", "90", "2", "1", "2048"],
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
        self.assertEqual(conservative[0][6:], ["", "", ""])
        self.assertEqual(assumed[0][6:], ["0", "0", "0"])
        self.assertEqual(audit[0][1], "no-log-match")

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
        self.assertEqual(rows[0][6:], ["1", "0", ""])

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
                    "account", "subscription", "inventory", "weekly", Path(directory)
                )
        self.assertEqual(manifest_name, "run-one/weekly-manifest.json")
        self.assertEqual(rows[0]["Name"], "container/blob")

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
