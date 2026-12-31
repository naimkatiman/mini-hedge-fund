"""The plugin folder AI assistants install: its copy of the engine must match the source."""

import json
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PLUGIN = ROOT / "plugins" / "mini-hedge-fund"


class PluginTest(unittest.TestCase):
    def test_the_plugin_copy_is_current(self):
        result = subprocess.run([sys.executable, str(ROOT / "scripts" / "build_plugin.py"), "--check"],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_manifests_and_skill(self):
        for manifest in (".claude-plugin/plugin.json", ".codex-plugin/plugin.json"):
            data = json.loads((PLUGIN / manifest).read_text(encoding="utf-8"))
            self.assertEqual(data["name"], "mini-hedge-fund")
        skill = (PLUGIN / "skills" / "try-trading-rule" / "SKILL.md").read_text(encoding="utf-8")
        self.assertTrue(skill.startswith("---\nname: try-trading-rule\n"))
        self.assertIn("Not for", skill)
        self.assertGreater(len((PLUGIN / "README.md").read_text(encoding="utf-8").split()), 40)
        self.assertFalse((PLUGIN / "hooks").exists() or (PLUGIN / "bin").exists())  # ChatGPT and Claude chat refuse these
        names = sorted(p.name for p in (PLUGIN / "evals").iterdir() if p.is_dir())
        self.assertEqual(sum(n.startswith("implicit-") for n in names), 5)
        self.assertEqual(sum(n.startswith("named-") for n in names), 3)
        self.assertEqual(sum(n.startswith("not-") for n in names), 4)


if __name__ == "__main__":
    unittest.main()
