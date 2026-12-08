import json
import unittest
from pathlib import Path


class ResourceGroupDeploymentTests(unittest.TestCase):
    def test_existing_group_is_not_redeployed_by_default(self):
        template_path = Path(__file__).resolve().parents[1] / "infra" / "azuredeploy.json"
        template = json.loads(template_path.read_text(encoding="utf-8"))
        self.assertFalse(template["parameters"]["createResourceGroup"]["defaultValue"])

        groups = [
            resource for resource in template["resources"]
            if resource["type"] == "Microsoft.Resources/resourceGroups"
        ]
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0]["condition"], "[parameters('createResourceGroup')]")
        self.assertEqual(groups[0]["tags"], "[parameters('resourceGroupTags')]")

        deployment = next(
            resource for resource in template["resources"]
            if resource["type"] == "Microsoft.Resources/deployments"
        )
        self.assertEqual(deployment["resourceGroup"], "[parameters('resourceGroupName')]")
        self.assertIn(
            "[subscriptionResourceId('Microsoft.Resources/resourceGroups', parameters('resourceGroupName'))]",
            deployment["dependsOn"],
        )


if __name__ == "__main__":
    unittest.main()
