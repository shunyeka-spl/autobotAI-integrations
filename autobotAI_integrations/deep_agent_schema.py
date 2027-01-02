"""
Shared Pydantic models for the Deep Agent.

These types are the contract between autobotAI-core (server) and
autobotAI-agents (runtime). Keep this file the single source of truth — both
repos import from here so the payload format cannot drift.

``DeepAgentPayload`` extends the standard autobotAI ``Payload`` with fields
needed by the deep agent: LLM config, prompts, MCP servers, workspace URLs,
AppSync streaming, HITL mode, and skills.
"""

from __future__ import annotations

from enum import Enum
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field, field_validator, model_validator

from autobotAI_integrations.payload_schema import Payload, PayloadCommonContext


# ---------------------------------------------------------------------------
# LLM configuration
# ---------------------------------------------------------------------------


class LLMConfig(BaseModel):
    """Credentials and settings for the LLM provider."""

    provider: str = Field(
        ...,
        description=(
            "LLM provider: openai, anthropic, aws_bedrock, "
            "azure_foundry_openai, google_genai, openrouter, openai_compatible"
        ),
    )
    model: str = Field(
        ...,
        description="Model identifier, e.g. gpt-5-mini, claude-sonnet-4-20250514",
    )
    public_name: Optional[str] = Field(
        None,
        description=(
            "Name the agent uses for itself. Set only for the platform model. "
            "Never sent to the provider; ``model`` remains the provider id."
        ),
    )
    api_key: Optional[str] = Field(
        None, description="API key (OpenAI, Anthropic, Google)"
    )
    base_url: Optional[str] = Field(None, description="Custom endpoint URL")
    default_headers: Optional[Dict[str, str]] = Field(
        None,
        description=(
            "Extra HTTP headers sent on every LLM request (openai_compatible "
            "gateways: custom auth header, routing headers)"
        ),
    )
    verify_ssl: bool = Field(
        True, description="Verify the endpoint's TLS certificate (openai_compatible)"
    )
    model_aliases: Optional[Dict[str, str]] = Field(
        None,
        description=(
            "Gateway model name -> underlying model id. Only used to decide which "
            "parameters the model accepts; the gateway name is what is sent."
        ),
    )
    region: Optional[str] = Field(None, description="AWS region (for Bedrock)")
    access_key: Optional[str] = Field(None, description="AWS access key (for Bedrock)")
    secret_key: Optional[str] = Field(None, description="AWS secret key (for Bedrock)")
    session_token: Optional[str] = Field(
        None, description="AWS session token (for Bedrock)"
    )
    temperature: Optional[float] = Field(
        0.7,
        description=(
            "Sampling temperature. None sends no temperature, so the provider's "
            "default applies (reasoning models reject or ignore other values)."
        ),
    )
    reasoning_effort: Optional[str] = Field(
        None,
        description=(
            "off | low | medium | high | max. None uses the runtime default. Applied "
            "only where the model supports adjustable reasoning."
        ),
    )
    max_tokens: int = Field(8192, description="Maximum tokens in response")
    max_iterations: int | None = Field(50, description="Max number of iteration agent can do on single run.")


# ---------------------------------------------------------------------------
# MCP remote servers
# ---------------------------------------------------------------------------


class MCPRemoteServer(BaseModel):
    """Configuration for a remote MCP server (streamable HTTP transport)."""

    name: str = Field(..., description="Human-readable server name")
    url: str = Field(..., description="Streamable HTTP endpoint URL")
    headers: Dict[str, str] = Field(
        default_factory=dict, description="Additional HTTP headers"
    )
    ignore_ssl: bool = False
    # Optional IAM auth for AWS MCP Server (SigV4)
    aws_access_key_id: Optional[str] = Field(
        None, description="Temporary AWS access key for AWS MCP Server"
    )
    aws_secret_access_key: Optional[str] = Field(
        None, description="Temporary AWS secret key for AWS MCP Server"
    )
    aws_session_token: Optional[str] = Field(
        None, description="Temporary AWS session token for AWS MCP Server"
    )
    aws_sigv4_region: Optional[str] = Field(
        None, description="Region used to SigV4-sign AWS MCP HTTP requests"
    )
    aws_sigv4_service: Optional[str] = Field(
        None, description="SigV4 service name (defaults to aws-mcp)"
    )
    aws_default_region: Optional[str] = Field(
        None, description="Default AWS resource region for MCP tool calls"
    )


# ---------------------------------------------------------------------------
# AppSync streaming
# ---------------------------------------------------------------------------


class AppSyncConfig(BaseModel):
    """AppSync Events HTTP API configuration for real-time streaming.

    Authentication: provide either ``api_key`` (API_KEY mode) **or** the
    ``aws_*`` fields (AWS_IAM mode with SigV4 signing).  IAM credentials
    take priority when both are present.
    """

    http_endpoint: str = Field(..., description="AppSync Events HTTP endpoint")
    channel: str = Field(
        ...,
        description="Channel namespace for this execution (publish/subscribe)",
    )
    realtime_endpoint: Optional[str] = Field(
        None,
        description="AppSync realtime WebSocket endpoint (for HITL subscribe)",
    )

    # --- API Key auth (legacy) -----------------------------------------------
    api_key: Optional[str] = Field(None, description="API key for authentication")

    # --- IAM / SigV4 auth (preferred) ----------------------------------------
    aws_access_key_id: Optional[str] = Field(
        None, description="AWS temporary access key ID (for IAM auth)"
    )
    aws_secret_access_key: Optional[str] = Field(
        None, description="AWS temporary secret access key (for IAM auth)"
    )
    aws_session_token: Optional[str] = Field(
        None, description="AWS temporary session token (for IAM auth)"
    )
    aws_region: Optional[str] = Field(
        None, description="AWS region for SigV4 signing (e.g. us-east-1)"
    )


# ---------------------------------------------------------------------------
# Memory spaces
# ---------------------------------------------------------------------------


class MemorySpaceConfig(BaseModel):
    """Describes a single memory space available to the agent."""

    id: str = Field(..., description="Unique memory space identifier")
    name: str = Field(..., description="Human-readable memory space name")
    description: str = Field(
        "", description="What this memory space contains / is used for"
    )


# ---------------------------------------------------------------------------
# Skills lifecycle
# ---------------------------------------------------------------------------


class SkillAction(str, Enum):
    """Action to perform for a skill entry in the payload."""

    ADD = "add"
    REMOVE = "remove"


class SkillConfig(BaseModel):
    """Describes a single skill to install or remove in the workspace."""

    skill_id: str = Field(
        ...,
        description="Unique skill identifier; used as the folder name under skills/",
    )
    name: str = Field(..., description="Human-readable skill name")
    action: SkillAction = Field(
        SkillAction.ADD,
        description="'add' installs if absent; 'remove' deletes unconditionally",
    )
    presigned_url: Optional[str] = Field(
        None,
        description="Presigned GET URL for the skill content (.zip or single file)",
    )
    version: Optional[str] = Field(None, description="Informational version string")
    description: Optional[str] = Field(
        None, description="Skill description passed through to the agent"
    )


# ---------------------------------------------------------------------------
# User-attached files
# ---------------------------------------------------------------------------


class FileConfig(BaseModel):
    """A user-attached file made available to the agent in workspace/files/.

    The server generates a 1-hour presigned GET URL and ships filename +
    description so the agent can decide whether to download it. The file_id
    is the FileStore record ID; agents use it (or the filename) to detect
    that a file is already present and skip re-downloading.
    """

    file_id: str = Field(..., description="FileStore record ID")
    name: str = Field(
        ...,
        description=(
            "Original filename; used as the on-disk name under workspace/files/."
        ),
    )
    presigned_url: str = Field(
        ..., description="Presigned GET URL for the file (valid 1 hour)"
    )
    description: Optional[str] = Field(
        None,
        description=(
            "Optional human-readable description; surfaced to the agent so it "
            "can decide whether the file is relevant to the task."
        ),
    )


# ---------------------------------------------------------------------------
# Deep Agent payload — extends autobotAI Payload
# ---------------------------------------------------------------------------


class RunMode(str, Enum):
    """How a deep-agent run decides when it is finished.

    - ``interactive`` (default): the run never self-terminates on its own. It
      ends only when the user ends the session or the compute deadline hits.
      This is the classic Optimus behaviour — unchanged.
    - ``goal_driven``: the run pursues a fixed ``goal`` and exits the moment the
      agent calls ``complete_goal`` (or a ``hard_deadline`` backstop fires). The
      compute lease (``session_timeout_hours``) only parks-and-resumes such a
      run; it never finalizes it.
    """

    INTERACTIVE = "interactive"
    GOAL_DRIVEN = "goal_driven"


class GoalResolution(str, Enum):
    """Structured outcome the agent reports via ``complete_goal``.

    Richer than completed/failed so the risk register can distinguish how a
    goal ended (fixed vs. accepted-as-risk vs. blocked vs. no action needed).
    """

    RESOLVED_FIXED = "resolved_fixed"
    ACCEPTED_RISK = "accepted_risk"
    WONT_FIX = "wont_fix"
    NO_ACTION = "no_action"
    BLOCKED_AUTO = "blocked_auto"
    BLOCKED_APPROVED = "blocked_approved"
    # Handed to a human/owner; the run is over but the outcome is undetermined.
    # Must stay in sync with GoalResolutionLiteral in the agent repo
    # (agent_core/agent.py) — the Literal is duplicated there deliberately for
    # PyArmor, so adding a member here alone is not enough.
    ESCALATED = "escalated"
    FAILED = "failed"
    TIMED_OUT = "timed_out"


class AgentKind(str, Enum):
    """Which kind of agent a run drives.

    - ``standard`` (default): the classic Optimus / DeepAgent LLM loop.
    - ``offensive_security``: a dedicated, deterministic offensive-security run
      (penetration testing / red teaming). The runtime does NOT build the LLM
      agent loop for these — a deterministic driver invokes the scan engine
      directly against the resolved, ownership-verified targets.
    """

    STANDARD = "standard"
    OFFENSIVE_SECURITY = "offensive_security"


class ScanMode(str, Enum):
    """Depth or operational mode of an offensive-security scan."""

    QUICK = "quick"
    STANDARD = "standard"
    DEEP = "deep"
    EASM = "easm"
    RETEST = "retest"


class NoiseProfile(str, Enum):
    """Per-host request-pacing profile for HTTP(S) egress through the scan proxy.

    Applies to proxy-aware HTTP(S) traffic routed through the scoped egress
    proxy; raw TCP/UDP tooling that ignores proxy settings is not paced by it.
    """

    QUIET = "quiet"
    BALANCED = "balanced"
    AGGRESSIVE = "aggressive"


#: Deterministic RSI lessons mode for an offensive-security run. A Literal (not an
#: Enum) so consumers that do ``str(osc.lessons_mode)`` keep getting plain values.
LessonsMode = Literal["off", "shadow", "inject"]
LESSONS_MODES: tuple = ("off", "shadow", "inject")


class RetestVerdict(str, Enum):
    """Structured outcome of a dedicated finding retest."""

    STILL_REPRODUCIBLE = "still_reproducible"
    FIXED = "fixed"
    CANNOT_CONFIRM = "cannot_confirm"


class EvidenceRole(str, Enum):
    """Role played by a bound HTTP exchange in a finding's proof-of-exploitation."""

    BASELINE = "baseline"
    PROOF = "proof"
    VERIFICATION = "verification"
    SUPPORTING = "supporting"


class EngagementType(str, Enum):
    """The offensive-security engagement style.

    - ``pentest`` (default): point-in-time vulnerability discovery per target.
    - ``red_team``: multi-stage, ATT&CK-aligned adversary emulation.
    - ``ai_red_team``: adversarial testing of the target's AI/LLM surface
      (prompt injection, jailbreaks, data leakage, tool abuse).
    """

    PENTEST = "pentest"
    RED_TEAM = "red_team"
    AI_RED_TEAM = "ai_red_team"


class OffensiveTargetType(str, Enum):
    """Kind of a single offensive-security scan target."""

    URL = "url"
    REPO = "repo"
    IP = "ip"
    PATH = "path"
    CLOUD_ACCOUNT = "cloud_account"
    K8S_CLUSTER = "k8s_cluster"
    IDENTITY_TENANT = "identity_tenant"
    NETWORK_CIDR = "network_cidr"
    AI_ENDPOINT = "ai_endpoint"
    BINARY_ARTIFACT = "binary_artifact"


class AuthPersona(BaseModel):
    """One authenticated test persona for multi-role authorization testing."""

    role: str = Field(
        ...,
        description="Role identifier, e.g. 'unauth', 'user_a', 'user_b', 'admin'.",
    )
    label: Optional[str] = Field(
        None, description="Human-readable label for this persona."
    )
    headers: Dict[str, str] = Field(
        default_factory=dict,
        description="Static HTTP headers for this persona (e.g. Authorization).",
    )
    cookies: Dict[str, str] = Field(
        default_factory=dict,
        description="Static cookies for this persona.",
    )
    login_instructions: Optional[str] = Field(
        None,
        description="Non-secret workflow notes describing how this persona authenticates.",
    )
    secret_ref: Optional[str] = Field(
        None,
        description="Optional reference to a secrets-broker entry (Vault/Secrets Manager).",
    )


class OffensiveTarget(BaseModel):
    """One resolved, ownership-verified scan target."""

    target: str = Field(..., description="URL, git repo URL, IP, or local path")
    target_type: OffensiveTargetType = Field(
        OffensiveTargetType.URL, description="Type of the target"
    )
    label: Optional[str] = Field(
        None, description="Human-readable label (e.g. domain name or repo slug)"
    )
    branch: Optional[str] = Field(
        None,
        description=(
            "For repo targets only: branch, tag, or commit to check out before "
            "scanning. None scans the repository's default branch."
        ),
    )
    integration_id: Optional[str] = Field(
        None,
        description=(
            "Optional tenant integration accountId backing this target "
            "(e.g. AWS/Azure/GCP/Kubernetes/Okta/Entra/Cloudflare)."
        ),
    )


OSA_INTEGRATION_CATALOG: Dict[str, List[str]] = {
    "cloud": ["aws", "azure", "gcp", "cloudflare"],
    "kubernetes": ["kubernetes"],
    "identity": [
        "azure_entra_id",
        "okta",
        "cyberark_identity",
        "microsoft_office_365",
        "sailpoint",
        "saviynt",
    ],
    "cspm_vuln": [
        "wiz",
        "prisma_cloud",
        "orca_security",
        "nessus",
        "rapid7",
        "snyk",
        "trivy",
        "gitguardian",
        "acunetix",
    ],
    "osint_recon": [
        "shodan",
        "urlscan",
        "virustotal",
        "whois",
        "mxtoolbox",
        "recorded_future",
        "misp",
        "ipinfo",
        "emailrep",
        "abuseipdb",
        "alienvault_otx",
        "crowdsec",
        "ipqs",
        "ipstack",
    ],
    # A cspName may serve several roles: "aws" is both a red-team target
    # ("cloud") and a detection source here (CloudTrail / GuardDuty / Security
    # Hub for AWS purple teaming). Keep "cloud" ordered first: callers that need
    # one label use ``osa_integration_roles(...)[0]``.
    "purple_siem_edr": [
        "aws",
        "crowdstrike",
        "microsoft_defender",
        "sentinelone",
        "splunk",
        "wazuh",
        "aws_security_lake",
        "coralogix",
        "datadog",
        "elasticsearch",
        "opensearch",
        "securonix",
        "trendmicro_vision_one",
        "devo",
        "newrelic",
        "grafana",
        "prometheus",
        "palo_alto_scm",
        "zscaler",
        "netskope",
        "cloudflare",
        "okta",
        "azure_entra_id",
    ],
    "vcs": [
        "github_app",
        "github",
        "gitlab",
        "bitbucket_cloud",
        "azure_devops",
        "git",
    ],
    "secrets": ["aws", "azure", "gcp"],
    "ticketing_hitl": [
        "jira",
        "servicenow",
        "slack_bot",
        "ms_teams_bot",
        "google_chat",
        "google_chat_bot",
        "email",
    ],
}


def osa_integration_roles(csp_name: Optional[str]) -> List[str]:
    """Return all OSA capability roles supported by a tenant integration ``cspName``.

    A cspName can map to several roles (e.g. ``aws`` -> cloud, purple_siem_edr,
    secrets); roles come back in catalog order, so the first is the primary one.
    """
    slug = str(csp_name or "").strip().lower()
    if not slug:
        return []
    return [role for role, names in OSA_INTEGRATION_CATALOG.items() if slug in names]


class RulesOfEngagement(BaseModel):
    """Guardrails stamped into every offensive-security run.

    Present for all engagement types; red-team modes require it to be explicit.
    Keeps the run authorized testing rather than abuse.
    """

    allowed_hosts: List[str] = Field(
        default_factory=list,
        description="Hostnames/IPs the run is permitted to touch (verified scope).",
    )
    deny_hosts: List[str] = Field(
        default_factory=list,
        description=(
            "Explicit hostnames/suffixes blocked even if matched by allowed_hosts. "
            "Applies to HTTP(S) egress through the scan proxy."
        ),
    )
    deny_cidrs: List[str] = Field(
        default_factory=list,
        description=(
            "Explicit IP/CIDR ranges blocked even if matched by allowed_hosts. "
            "Applies to HTTP(S) egress through the scan proxy."
        ),
    )
    allow_private_networks: bool = Field(
        False,
        description=(
            "Allow RFC1918/private IP targets. Must stay False for hosted Fargate runs; "
            "enabled only for authorized customer-hosted VPC/on-prem runners."
        ),
    )
    noise_profile: NoiseProfile = Field(
        NoiseProfile.BALANCED,
        description=(
            "Per-host pacing profile for HTTP(S) egress through the scan proxy: "
            "quiet | balanced | aggressive."
        ),
    )
    max_rps: Optional[float] = Field(
        None,
        gt=0,
        description=(
            "Optional explicit per-host requests-per-second cap overriding the profile "
            "default; applies to HTTP(S) egress through the scan proxy."
        ),
    )
    no_destructive_actions: bool = Field(
        True, description="Forbid destructive/irreversible actions."
    )
    allow_credential_testing: bool = Field(
        False, description="Permit authorized credential/auth-strength checks."
    )
    allow_lateral_movement: bool = Field(
        False, description="Permit non-destructive lateral-movement path validation."
    )
    oast_enabled: bool = Field(
        True, description="Permit out-of-band callback verification via configured OAST domain."
    )
    oast_domain: Optional[str] = Field(
        None, description="Tenant/platform-hosted OAST callback domain (e.g. oast.example.com)."
    )
    purple_team_detection_check: bool = Field(
        False,
        description="When True, correlate stamped ATT&CK/ATLAS telemetry against SIEM/EDR integrations.",
    )
    mitre_objectives: List[str] = Field(
        default_factory=list,
        description="Optional MITRE ATT&CK / ATLAS technique or tactic IDs guiding the engagement.",
    )
    time_window: Optional[str] = Field(
        None, description="Optional human-readable permitted testing window."
    )
    notes: Optional[str] = Field(None, description="Free-form RoE notes.")


class OffensiveSecurityConfig(BaseModel):
    """Typed configuration for an ``offensive_security`` run.

    Built server-side from the OffensiveSecurityNode / sidebar config after
    resolving verified domains and repositories into concrete targets. The
    runtime driver consumes this directly — no LLM decides what/when to scan.
    """

    targets: List[OffensiveTarget] = Field(
        default_factory=list,
        description="Resolved, ownership-verified targets to scan.",
    )
    scan_mode: ScanMode = Field(
        ScanMode.STANDARD, description="Scan depth or operational mode."
    )
    engagement_type: EngagementType = Field(
        EngagementType.PENTEST, description="pentest | red_team | ai_red_team"
    )
    application_id: Optional[str] = Field(
        None,
        description=(
            "Id of the registered application every finding this scan records is "
            "filed under. The authoritative binding: the runtime sends it with "
            "each recorded task so the platform routes findings to that "
            "application's resolver without re-matching an application name."
        ),
    )
    application: Optional[str] = Field(
        None,
        description=(
            "Slug of the same application — carried for display and for the older "
            "record paths that key on it. Derived from application_id, never an "
            "independent value."
        ),
    )
    instructions_file: Optional[str] = Field(
        None,
        description=(
            "Filename (under workspace/files/) of an uploaded instructions.md "
            "whose contents brief the scan."
        ),
    )
    rules_of_engagement: Optional[RulesOfEngagement] = Field(
        None, description="Scope + guardrails for the run."
    )
    auth_header: Optional[str] = Field(
        None, description="Optional Authorization header for authenticated HTTP scans."
    )
    auth_personas: List[AuthPersona] = Field(
        default_factory=list,
        description="Multi-role authenticated personas for differential authorization testing.",
    )
    retest_finding_ids: List[str] = Field(
        default_factory=list,
        description="Guardian task/finding IDs targeted when scan_mode == 'retest'.",
    )
    browser_bridge_device_id: Optional[str] = Field(
        None,
        description="Optional paired Browser Bridge device ID for interactive SSO/MFA session handoff.",
    )
    runner_agent_id: Optional[str] = Field(
        None,
        description="Optional customer-hosted VPC/on-prem AgentModel ID; None runs on hosted Fargate.",
    )
    lessons_mode: LessonsMode = Field(
        "shadow",
        description="Deterministic RSI lessons mode: off | shadow | inject.",
    )

    purple_team_integration_ids: List[str] = Field(
        default_factory=list,
        description="Optional SIEM/EDR/Cloud integration IDs queried for purple-team detection scoring.",
    )
    target_integration_ids: List[str] = Field(
        default_factory=list,
        description=(
            "Optional tenant integration accountIds attached as live Cloud, Kubernetes, "
            "Identity, CSPM, or OSINT red-team targets & recon context."
        ),
    )
    secrets_integration_id: Optional[str] = Field(
        None,
        description=(
            "Optional cloud/secrets integration accountId used at dispatch time to "
            "resolve AuthPersona.secret_ref entries (e.g. AWS Secrets Manager)."
        ),
    )
    worker_llm_config: Optional[LLMConfig] = Field(
        None,
        description="Optional secondary LLM config for high-volume worker sub-agents (TPM/cost split).",
    )
    osa_run_id: Optional[str] = Field(
        None,
        description=(
            "Core's run-ledger (osa_runs) row id for this execution. Set by core so the "
            "agent updates that row instead of creating its own; None for runs core "
            "did not pre-register."
        ),
    )
    osa_trigger: Optional[str] = Field(
        None,
        description=(
            "What started this run, as recorded on core's run-ledger row (e.g. manual, "
            "schedule, asset_drift, pr_merge, cve_burst). Informational; core owns the "
            "set of values."
        ),
    )

    @field_validator("lessons_mode", mode="before")
    @classmethod
    def _normalize_lessons_mode(cls, value: Any) -> Any:
        """Accept stored configs: case-insensitive, and None/"" mean the default."""
        if value is None:
            return "shadow"
        if isinstance(value, Enum):
            value = value.value
        if isinstance(value, str):
            return value.strip().lower() or "shadow"
        return value



class DeepAgentPayload(Payload):
    """
    Extends the standard autobotAI ``Payload`` with deep-agent-specific fields.

    Inherited from ``Payload``:
        job_id, state, tasks, output_url, api_key, api_url, job_size,
        common_params, common_context, extra_details
    """

    # --- LLM ---------------------------------------------------------------
    llm_config: Optional[LLMConfig] = Field(
        None, description="LLM provider and model configuration"
    )
    fallback_llm_configs: List[LLMConfig] = Field(
        default_factory=list,
        description="Ordered fallback LLM configs used for multi-provider failover on 429/5xx.",
    )

    # --- Prompts -----------------------------------------------------------
    system_prompt: Optional[str] = Field(
        None, description="System prompt for the agent"
    )
    user_prompt: str = Field(..., description="Initial user prompt")
    # Note: Conversation history is handled automatically by LangGraph checkpoints.
    # No need for a messages field in the payload.

    # --- MCP servers -------------------------------------------------------
    mcp_servers: List[MCPRemoteServer] = Field(
        default_factory=list, description="Remote MCP servers to connect"
    )

    # --- Platform capabilities -----------------------------------------------
    platform_catalog: List[Dict[str, Any]] = Field(
        default_factory=list,
        description="Discovery catalog of platform capabilities: "
        "[{slug, name, description, enabled}] — capabilities the account "
        "could have, tagged whether each is currently enabled.",
    )

    # --- Workspace S3 URLs -------------------------------------------------
    workspace_url: Optional[str] = Field(
        None, description="Presigned GET URL to download prior workspace archive"
    )
    workspace_upload_url: Optional[Dict[str, Any]] = Field(
        None,
        description="Presigned POST config (url + fields) to upload workspace archive",
    )

    # --- Streaming ---------------------------------------------------------
    appsync_config: Optional[AppSyncConfig] = Field(
        None, description="AppSync Events config for real-time streaming"
    )

    # --- Execution mode ----------------------------------------------------
    autonomous: bool = Field(
        True,
        description="True = autonomous execution, False = human-in-the-loop",
    )
    # Distinct from `autonomous` (which gates approve-before-each-action on
    # execute/write_file). This is the single switch for whether a human is in
    # the loop at all: when True the agent gets the request_approval HITL tool
    # and the chat thread accepts user messages; when False the run is headless
    # — no HITL pause, and core stops the ECS task once the work completes.
    allow_user_interaction: bool = Field(
        True,
        description=(
            "True = runtime injects request_approval, HITL tools + UI chat; "
            "False = headless run (no request_approval, no human pauses). "
        ),
    )
    filesystem_enabled: bool = Field(
        True,
        description="Allow agent to read/write workspace files",
    )
    shell_access_enabled: bool = Field(
        False,
        description="Allow agent to execute shell commands",
    )

    # --- Goal-driven termination -------------------------------------------
    # Orthogonal to `autonomous` / `allow_user_interaction`: those gate HOW the
    # agent acts; these decide WHEN the run ends.
    run_mode: RunMode = Field(
        RunMode.INTERACTIVE,
        description=(
            "interactive (default, classic Optimus) or goal_driven (exits when "
            "the agent calls complete_goal; lease expiry parks-and-resumes)."
        ),
    )
    goal: Optional[str] = Field(
        None,
        description=(
            "The objective the goal_driven run pursues — must state both what to "
            "achieve AND its done-condition (when to call complete_goal). Ignored "
            "when interactive."
        ),
    )
    hard_deadline_hours: Optional[int] = Field(
        None,
        ge=1,
        description=(
            "Absolute backstop, in hours from run start, for a goal_driven run. "
            "If the agent never calls complete_goal by then, core finalizes the "
            "run as timed_out. Distinct from session_timeout_hours (the compute "
            "lease, which only parks-and-resumes). None → a finite default cap."
        ),
    )

    # --- Agent kind (offensive security) -----------------------------------
    agent_kind: AgentKind = Field(
        AgentKind.STANDARD,
        description=(
            "standard (classic LLM agent loop) or offensive_security (a "
            "deterministic pentest/red-team run driven from offensive_security "
            "config; the runtime skips the LLM agent loop entirely)."
        ),
    )
    offensive_security: Optional[OffensiveSecurityConfig] = Field(
        None,
        description=(
            "Typed scan configuration; required when agent_kind is "
            "offensive_security, ignored otherwise."
        ),
    )

    @model_validator(mode="after")
    def _require_goal_when_goal_driven(self) -> "DeepAgentPayload":
        # A goal_driven run is meaningless without a goal — mirror the same
        # invariant enforced on core's OptimusConfigBaseSchema so the contract
        # can't be violated from either side.
        #
        # Offensive-security runs are the exception: they are forced goal_driven
        # for finalization, but the goal is synthesized by the payload builder
        # (operators never write one).
        if self.agent_kind == AgentKind.OFFENSIVE_SECURITY:
            return self
        if self.run_mode == RunMode.GOAL_DRIVEN and not (self.goal and self.goal.strip()):
            raise ValueError("run_mode=goal_driven requires a non-empty goal")
        return self

    @model_validator(mode="after")
    def _require_offensive_config(self) -> "DeepAgentPayload":
        # An offensive_security run needs at least one resolved target; without
        # one the deterministic driver has nothing to scan.
        if self.agent_kind == AgentKind.OFFENSIVE_SECURITY:
            if self.offensive_security is None or not self.offensive_security.targets:
                raise ValueError(
                    "agent_kind=offensive_security requires offensive_security "
                    "config with at least one target"
                )
        return self

    # --- Memory spaces -----------------------------------------------------
    memory_spaces: List[MemorySpaceConfig] = Field(
        default_factory=list,
        description=(
            "Memory spaces available to the agent. When non-empty, their id/name/"
            "description are injected into the system prompt and a"
            " query_memory_space tool is added automatically."
        ),
    )

    # --- Skills ------------------------------------------------------------
    skills: Optional[List[SkillConfig]] = Field(
        None,
        description="Skills to install or remove in workspace/skills/ during setup",
    )

    # --- User-attached files -----------------------------------------------
    files: List[FileConfig] = Field(
        default_factory=list,
        description=(
            "User-attached files to materialise under workspace/files/ before "
            "the agent runs. Each entry carries a 1-hour presigned URL plus "
            "filename and (optional) description; the agent should skip "
            "re-downloading any file already present in the workspace."
        ),
    )

    # --- Timeout -----------------------------------------------------------
    max_timeout: int = Field(
        300,
        description="Maximum execution timeout in seconds",
    )

    # --- Session / Thread IDs -----------------------------------------------
    chat_session_id: Optional[str] = Field(
        None,
        description=(
            "Stable identifier for a user's chat session (conversation group). "
            "Drives the workspace S3 key — same chat_session_id → same workspace "
            "files are downloaded/uploaded, so files persist across threads."
        ),
    )
    chat_thread_id: Optional[str] = Field(
        None,
        description=(
            "Identifier for a specific conversation thread within a session. "
            "Used as the LangGraph thread_id — same chat_thread_id → same SQLite "
            "checkpoint is resumed, so the agent continues the same conversation. "
            "Different chat_thread_id → fresh SQLite thread → new conversation."
        ),
    )

    # --- HITL resume --------------------------------------------------------
    resume_decisions: Optional[List[Dict[str, Any]]] = Field(
        None,
        description=(
            "If set, the agent resumes from its checkpoint using these HITL decisions "
            "instead of starting a new run. Each entry is either "
            '{"type": "approve"} or {"type": "reject", "message": "reason"}.'
        ),
    )

    # --- Cache freshness ---------------------------------------------------
    expires_at: Optional[str] = Field(
        None,
        description=(
            "ISO-8601 UTC timestamp at which the ephemeral credentials in this "
            "payload (AppSync STS, presigned URLs) expire. Set by the payload "
            "builder to built_at + 60min. The agent should refuse to start if "
            "now > expires_at; the broker should rebuild the cached payload "
            "before this point (typically at expires_at - 16min)."
        ),
    )

    # Setting default to None — server-built payloads may omit it
    common_context: Optional[PayloadCommonContext] = None


# ---------------------------------------------------------------------------
# Response & streaming models
# ---------------------------------------------------------------------------


class DeepAgentStatus(str, Enum):
    """Agent execution status."""

    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    AWAITING_INPUT = "awaiting_input"


class StreamEvent(BaseModel):
    """A single event published to AppSync."""

    job_id: str
    event_type: str  # message, tool_call, tool_result, status, error, awaiting_input
    data: Dict[str, Any] = Field(default_factory=dict)
    timestamp: Optional[str] = None


class DeepAgentResponse(BaseModel):
    """Response returned by the orchestrator after agent execution."""

    job_id: str
    status: DeepAgentStatus
    messages: List[Dict[str, Any]] = Field(
        default_factory=list,
        description=(
            "Conversation history extracted from final state (for display/logging only). "
            "DO NOT send these back in the next payload - checkpoints handle history."
        ),
    )
    tool_calls: List[Dict[str, Any]] = Field(default_factory=list)
    workspace_uploaded: bool = False
    errors: List[str] = Field(default_factory=list)
    execution_metadata: Dict[str, Any] = Field(default_factory=dict)
    interrupt_data: Optional[Dict[str, Any]] = Field(
        None,
        description=(
            "Present only when status=AWAITING_INPUT. Contains the raw HITLRequest "
            "from the agent interrupt: {action_requests: [...], review_configs: [...]}"
        ),
    )
    goal_complete: bool = Field(
        False,
        description="True when a goal_driven run called complete_goal this turn.",
    )
    resolution: Optional[GoalResolution] = Field(
        None,
        description="The structured outcome from complete_goal (goal_driven runs only).",
    )
