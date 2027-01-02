"""The Teams app manifest template must upload: Teams rejects channel-enabled
apps below manifest 1.25 without ``supportsChannelFeatures``."""
import json
import os
import unittest

import autobotAI_integrations.integrations.ms_teams_bot as pkg

_TEMPLATE = os.path.join(os.path.dirname(pkg.__file__), "manifest_template.json")
_BOT_ID = "0c9064c2-1305-4b23-b5da-1127040b8acb"


def _manifest():
    with open(_TEMPLATE, encoding="utf-8") as fh:
        text = fh.read()
    text = text.replace("{{BOT_ID}}", _BOT_ID).replace(
        "{{VALID_DOMAINS_JSON}}", json.dumps(["api.autobot.live"])
    )
    return json.loads(text)


class TestMsTeamsBotManifestTemplate(unittest.TestCase):
    def test_manifest_version_supports_channel_features(self):
        m = _manifest()
        major, minor = (int(x) for x in m["manifestVersion"].split("."))
        self.assertGreaterEqual((major, minor), (1, 27))
        self.assertIn(f"/v{m['manifestVersion']}/", m["$schema"])
        self.assertEqual(m["supportsChannelFeatures"], "tier1")
        self.assertNotIn("supportedChannelTypes", m)

    def test_bot_scopes_use_current_casing(self):
        scopes = _manifest()["bots"][0]["scopes"]
        self.assertIn("groupChat", scopes)
        self.assertNotIn("groupchat", scopes)

    def test_prompt_starters_fit_schema_limits(self):
        lists = _manifest()["bots"][0]["commandLists"]
        self.assertLessEqual(len(lists), 3)
        for entry in lists:
            self.assertLessEqual(len(entry["commands"]), 12)
            for cmd in entry["commands"]:
                self.assertEqual(cmd["type"], "prompt")
                self.assertLessEqual(len(cmd["title"]), 128)
                self.assertLessEqual(len(cmd["prompt"]), 4000)

    def test_app_version_is_above_last_shipped(self):
        version = tuple(int(x) for x in _manifest()["version"].split("."))
        self.assertGreater(version, (1, 2, 0))

    def test_no_resource_specific_consent(self):
        # RSC (read every message in a team/chat) needs admin or owner consent
        # and greys out "Add" for ordinary users. Optimus only needs messages
        # sent to it, which Teams delivers without RSC.
        m = _manifest()
        self.assertNotIn("authorization", m)
        self.assertNotIn("webApplicationInfo", m)


if __name__ == "__main__":
    unittest.main()
