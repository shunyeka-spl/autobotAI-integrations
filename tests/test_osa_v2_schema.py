"""Unit tests for OSA v2 schema extensions in ``deep_agent_schema.py``."""

import pytest
from pydantic import ValidationError

from autobotAI_integrations.deep_agent_schema import (
    AgentKind,
    AuthPersona,
    DeepAgentPayload,
    EngagementType,
    EvidenceRole,
    LLMConfig,
    NoiseProfile,
    OffensiveSecurityConfig,
    OffensiveTarget,
    OffensiveTargetType,
    OSA_INTEGRATION_CATALOG,
    RetestVerdict,
    RulesOfEngagement,
    ScanMode,
    osa_integration_roles,
)


def _base_payload_kwargs(**overrides):
    data = {
        "job_id": "job-1",
        "state": {},
        "tasks": [],
        "output_url": {"url": "https://example.invalid/out", "fields": {}},
        "api_key": "k",
        "api_url": "https://api.example.invalid",
        "user_prompt": "run scan",
        "agent_kind": AgentKind.OFFENSIVE_SECURITY,
        "offensive_security": OffensiveSecurityConfig(
            targets=[OffensiveTarget(target="https://app.example.com")],
        ),
    }
    data.update(overrides)
    return data


def test_backward_compatible_minimal_osa_payload():
    payload = DeepAgentPayload(**_base_payload_kwargs())
    osc = payload.offensive_security
    assert osc is not None
    assert osc.scan_mode == ScanMode.STANDARD
    assert osc.engagement_type == EngagementType.PENTEST
    assert osc.auth_personas == []
    assert osc.retest_finding_ids == []
    assert osc.lessons_mode == "shadow"
    assert osc.runner_agent_id is None
    assert osc.worker_llm_config is None
    assert payload.fallback_llm_configs == []


def test_new_enums_and_expanded_roe_fields():
    roe = RulesOfEngagement(
        allowed_hosts=["app.example.com"],
        deny_hosts=["payments.app.example.com"],
        deny_cidrs=["10.0.0.0/8"],
        allow_private_networks=False,
        noise_profile=NoiseProfile.QUIET,
        max_rps=2.5,
        purple_team_detection_check=True,
        mitre_objectives=["T1190", "AML.T0051"],
        oast_domain="oast.autobot.example",
    )
    assert roe.noise_profile == NoiseProfile.QUIET
    assert roe.max_rps == 2.5
    assert roe.deny_hosts == ["payments.app.example.com"]
    assert roe.purple_team_detection_check is True

    with pytest.raises(ValidationError):
        RulesOfEngagement(max_rps=0)

    assert RetestVerdict.STILL_REPRODUCIBLE.value == "still_reproducible"
    assert RetestVerdict.FIXED.value == "fixed"
    assert RetestVerdict.CANNOT_CONFIRM.value == "cannot_confirm"
    assert {r.value for r in EvidenceRole} == {
        "baseline",
        "proof",
        "verification",
        "supporting",
    }


def test_expanded_target_types_retest_personas_and_failover_llms():
    osc = OffensiveSecurityConfig(
        targets=[
            OffensiveTarget(
                target="aws://123456789012",
                target_type=OffensiveTargetType.CLOUD_ACCOUNT,
                label="prod-audit",
            ),
            OffensiveTarget(
                target="https://ai.example.com/v1/chat",
                target_type=OffensiveTargetType.AI_ENDPOINT,
            ),
            OffensiveTarget(
                target="10.20.0.0/24",
                target_type=OffensiveTargetType.NETWORK_CIDR,
            ),
        ],
        scan_mode=ScanMode.RETEST,
        engagement_type=EngagementType.RED_TEAM,
        retest_finding_ids=["task-101", "task-102"],
        auth_personas=[
            AuthPersona(role="user_a", headers={"Authorization": "Bearer a"}),
            AuthPersona(role="user_b", secret_ref="vault://qa/user_b"),
        ],
        browser_bridge_device_id="dev-42",
        runner_agent_id="agent-vpc-1",
        lessons_mode="inject",
        purple_team_integration_ids=["int-crowdstrike", "int-splunk"],
        worker_llm_config=LLMConfig(provider="aws_bedrock", model="claude-haiku-4-5"),
    )
    payload = DeepAgentPayload(
        **_base_payload_kwargs(
            offensive_security=osc,
            llm_config=LLMConfig(provider="azure_foundry_openai", model="gpt-5.4"),
            fallback_llm_configs=[
                LLMConfig(provider="aws_bedrock", model="claude-sonnet-4-6"),
                LLMConfig(provider="openrouter", model="anthropic/claude-sonnet-4-6"),
            ],
        )
    )
    dumped = payload.model_dump()
    roundtrip = DeepAgentPayload.model_validate(dumped)
    assert roundtrip.offensive_security.scan_mode == ScanMode.RETEST
    assert len(roundtrip.offensive_security.auth_personas) == 2
    assert roundtrip.offensive_security.runner_agent_id == "agent-vpc-1"
    assert len(roundtrip.fallback_llm_configs) == 2
    assert roundtrip.offensive_security.worker_llm_config.model == "claude-haiku-4-5"


def test_osa_integration_catalog_and_target_integration_bindings():
    assert "aws" in OSA_INTEGRATION_CATALOG["cloud"]
    assert "azure" in OSA_INTEGRATION_CATALOG["cloud"]
    assert "gcp" in OSA_INTEGRATION_CATALOG["cloud"]
    assert "kubernetes" in OSA_INTEGRATION_CATALOG["kubernetes"]
    assert "okta" in OSA_INTEGRATION_CATALOG["identity"]
    assert "azure_entra_id" in OSA_INTEGRATION_CATALOG["identity"]
    assert "crowdstrike" in OSA_INTEGRATION_CATALOG["purple_siem_edr"]
    assert "splunk" in OSA_INTEGRATION_CATALOG["purple_siem_edr"]
    assert "shodan" in OSA_INTEGRATION_CATALOG["osint_recon"]
    assert "wiz" in OSA_INTEGRATION_CATALOG["cspm_vuln"]

    assert "cloud" in osa_integration_roles("aws")
    assert "secrets" in osa_integration_roles("aws")
    assert "identity" in osa_integration_roles("okta")
    assert "purple_siem_edr" in osa_integration_roles("okta")
    assert osa_integration_roles("unknown_vendor") == []

    osc = OffensiveSecurityConfig(
        targets=[
            OffensiveTarget(
                target="aws://prod-security",
                target_type=OffensiveTargetType.CLOUD_ACCOUNT,
                integration_id="acc-aws-1",
            )
        ],
        target_integration_ids=["acc-aws-1", "acc-okta-1", "acc-shodan-1"],
        purple_team_integration_ids=["acc-splunk-1"],
        secrets_integration_id="acc-aws-1",
    )
    roundtrip = OffensiveSecurityConfig.model_validate(osc.model_dump())
    assert roundtrip.target_integration_ids == ["acc-aws-1", "acc-okta-1", "acc-shodan-1"]
    assert roundtrip.secrets_integration_id == "acc-aws-1"
    assert roundtrip.targets[0].integration_id == "acc-aws-1"
