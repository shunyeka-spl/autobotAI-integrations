"""Bedrock per-model compatibility gates.

Both checks exist because Bedrock answers an unsupported field with a 400
ValidationException that takes the entire turn down — there is no graceful
degradation to fall back on.
"""

import unittest

from autobotAI_integrations.utils.agent_settings import claude_thinking_kind
from autobotAI_integrations.utils.model_helpers import (
    bedrock_model_rejects_temperature,
    bedrock_model_supports_extended_cache_ttl,
    model_rejects_forced_tool_choice,
)


class TestTemperatureRejection(unittest.TestCase):
    def test_every_grok_rejects_temperature(self):
        # "This model doesn't support the temperature field. Remove
        # temperature and try again." Matched on the family: grok-4.6 is the
        # one that broke production, the rest are the ones that would have.
        for model in (
            "global.xai.grok-4.6",
            "us.xai.grok-4.6",
            "xai.grok-4.6",
            "global.xai.grok-4",
            "xai.grok-4-fast",
            "us.xai.grok-3",
            "global.xai.grok-5",
        ):
            self.assertTrue(bedrock_model_rejects_temperature(model), model)

    def test_claude_opus_5_5_rejects_temperature_on_every_geo(self):
        for model in (
            "global.anthropic.claude-opus-5-5",
            "us.anthropic.claude-opus-5-5",
            "eu.anthropic.claude-opus-5-5",
            "anthropic.claude-opus-5-5",
        ):
            self.assertTrue(bedrock_model_rejects_temperature(model), model)

    def test_gpt_5_6_sol_rejects_temperature(self):
        for model in (
            "global.openai.gpt-5.6-sol",
            "us.openai.gpt-5.6-sol",
            "openai.gpt-5.6-sol",
        ):
            self.assertTrue(bedrock_model_rejects_temperature(model), model)

    def test_december_2026_models_reject_temperature(self):
        for model in (
            "global.anthropic.claude-sonnet-5-6",
            "global.anthropic.claude-opus-5-6",
            "global.anthropic.claude-haiku-5-5",
            "global.openai.gpt-6.3-astra",
            "global.amazon.ergo-1.0",
            "us.amazon.ergo-1.0",
            "global.moonshotai.kimi-k3",
            "global.moonshotai.kimi-k3.1",
        ):
            self.assertTrue(bedrock_model_rejects_temperature(model), model)

    def test_openrouter_latest_aliases_follow_their_family_rules(self):
        for model in (
            "~anthropic/claude-opus-latest",
            "~anthropic/claude-sonnet-latest",
            "~anthropic/claude-haiku-latest",
            "~anthropic/claude-fable-latest",
            "~openai/gpt-astra-latest",
            "~openai/gpt-sol-latest",
            "~openai/gpt-terra-latest",
            "~openai/gpt-luna-latest",
            "~x-ai/grok-latest",
        ):
            self.assertTrue(bedrock_model_rejects_temperature(model), model)
        self.assertFalse(bedrock_model_rejects_temperature("~deepseek/deepseek-flash-latest"))
        self.assertTrue(model_rejects_forced_tool_choice("~anthropic/claude-opus-latest"))
        self.assertFalse(model_rejects_forced_tool_choice("~anthropic/claude-haiku-latest"))
        self.assertEqual(claude_thinking_kind("~anthropic/claude-opus-latest"), "adaptive")

    def test_claude_5_6_rejects_forced_tool_choice(self):
        for model in (
            "global.anthropic.claude-sonnet-5-6",
            "global.anthropic.claude-opus-5-6",
            "anthropic/claude-opus-5.6",
        ):
            self.assertTrue(model_rejects_forced_tool_choice(model), model)
        self.assertFalse(model_rejects_forced_tool_choice("global.openai.gpt-6.3-astra"))

    def test_bedrock_model_omits_forced_tool_choice_only_where_rejected(self):
        from pydantic_ai.providers.bedrock import BedrockProvider

        from autobotAI_integrations.utils.bedrock_fallback import build_model

        provider = BedrockProvider(
            aws_access_key_id="k", aws_secret_access_key="s", region_name="us-east-1"
        )
        for model, supported in (
            ("global.anthropic.claude-sonnet-5-6", False),
            ("global.anthropic.claude-opus-5-5", False),
            ("global.anthropic.claude-sonnet-4-6", True),
        ):
            profile = build_model(model, provider).profile
            self.assertEqual(bool(profile.get("bedrock_supports_tool_choice")), supported, model)

    def test_other_models_still_take_temperature(self):
        for model in (
            "global.amazon.nova-2-lite-v1:0",
            "us.meta.llama4-maverick-17b-instruct-v1:0",
            "",
        ):
            self.assertFalse(bedrock_model_rejects_temperature(model), model)


class TestExtendedCacheTTL(unittest.TestCase):
    def test_only_anthropic_models_accept_an_explicit_ttl(self):
        self.assertTrue(
            bedrock_model_supports_extended_cache_ttl(
                "global.anthropic.claude-sonnet-5-20250929-v1:0"
            )
        )
        self.assertTrue(
            bedrock_model_supports_extended_cache_ttl(
                "anthropic.claude-3-5-sonnet-20240620-v1:0"
            )
        )

    def test_non_anthropic_models_must_use_the_bare_cache_point(self):
        # "Extended TTL prompt caching is only supported for Anthropic models"
        for model in (
            "global.amazon.nova-2-lite-v1:0",
            "global.xai.grok-4.6",
            "us.meta.llama4-maverick-17b-instruct-v1:0",
            "",
        ):
            self.assertFalse(bedrock_model_supports_extended_cache_ttl(model), model)


if __name__ == "__main__":
    unittest.main()
