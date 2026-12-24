"""Shared helpers for listing tested vs live LLM models.

``tested_models`` is the catalog autobotAI already lists in
``get_integration_specific_details()["models"]``. ``available_models`` is the
live text-to-text inventory from the connected provider, when that provider
can be asked with the credentials this integration stores.
"""

from __future__ import annotations

from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence


# Tokens that mark a model as not text-to-text. Matching is substring, case
# insensitive, on the model id.
_NON_TEXT_ID_TOKENS = (
    "embed",
    "embedding",
    "whisper",
    "tts",
    "dall-e",
    "dalle",
    "moderation",
    "transcribe",
    "realtime",
    "audio",
    "sora",
    "image",
    "imagen",
    "similarity",
    "search-preview",
    "babbage",
    "davinci",
    "tts-",
    "gpt-image",
)

LIVE_LIST_FAILED = "Live model listing failed."
AVAILABLE_MODEL_LIMIT = 100

_BEDROCK_GEO_PREFIXES = ("global.", "us-gov.", "us.", "eu.", "apac.")


# Bedrock ids that are not chat / text-to-text. Kept in one place so extras
# filtering and live listing stay aligned.
BEDROCK_NON_TEXT_TOKENS = (
    "fable",
    "claude-3",
    "claude-v2",
    "claude-instant",
    "nova-pro",
    "nova-micro",
    "embed",
    "upscale",
    "inpaint",
    "outpaint",
    "canvas",
    "reel",
    "style",
    "erase",
    "search-replace",
    "sonic",
    "pegasus",
    "marengo",
    "video",
    "titan-image",
    "titan-embed",
    "stable-diffusion",
    "stability.",
)


def unique_ids(values: Optional[Iterable[Any]]) -> List[str]:
    seen = set()
    out: List[str] = []
    for value in values or []:
        if isinstance(value, dict):
            value = value.get("id") or value.get("name") or value.get("model")
        if not isinstance(value, str):
            continue
        model_id = value.strip()
        if not model_id:
            continue
        key = model_id.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(model_id)
    return out


def id_looks_non_text(model_id: str, tokens: Sequence[str] = _NON_TEXT_ID_TOKENS) -> bool:
    lowered = (model_id or "").lower()
    return any(token in lowered for token in tokens)


def is_text_to_text_id(model_id: str) -> bool:
    return bool(model_id) and not id_looks_non_text(model_id)


def filter_text_to_text(model_ids: Iterable[Any]) -> List[str]:
    return [model_id for model_id in unique_ids(model_ids) if is_text_to_text_id(model_id)]


def tested_models_from_details(details: Optional[Dict[str, Any]]) -> List[str]:
    if not isinstance(details, dict) or details.get("error"):
        return []
    return unique_ids(details.get("models") or [])


def bedrock_model_key(model_id: str) -> str:
    """Same Bedrock model under global, regional, and foundation ids."""
    lowered = (model_id or "").strip().lower()
    for prefix in _BEDROCK_GEO_PREFIXES:
        if lowered.startswith(prefix):
            return lowered[len(prefix):]
    return lowered


def dedupe_bedrock_models(model_ids: Iterable[Any]) -> List[str]:
    """Keep the first id for each Bedrock model. Callers list profiles first."""
    seen = set()
    out: List[str] = []
    for model_id in unique_ids(model_ids):
        key = bedrock_model_key(model_id)
        if not key or key in seen:
            continue
        seen.add(key)
        out.append(model_id)
    return out


def perplexity_model_key(model_id: str) -> str:
    """Chat ids are bare (`sonar`); the Agent API list uses `perplexity/sonar`."""
    lowered = (model_id or "").strip().lower()
    if lowered.startswith("perplexity/"):
        return lowered.split("/", 1)[1]
    return lowered


def bedrock_profile_is_text(profile_id: str) -> bool:
    return bool(profile_id) and not id_looks_non_text(profile_id, BEDROCK_NON_TEXT_TOKENS)


def bedrock_foundation_is_text(summary: Dict[str, Any]) -> bool:
    model_id = str(summary.get("modelId") or "")
    if not bedrock_profile_is_text(model_id):
        return False
    inputs = [str(item).upper() for item in (summary.get("inputModalities") or [])]
    outputs = [str(item).upper() for item in (summary.get("outputModalities") or [])]
    if outputs and "TEXT" not in outputs:
        return False
    if inputs and "TEXT" not in inputs:
        return False
    return True


def openrouter_model_is_text(item: Dict[str, Any]) -> bool:
    model_id = str(item.get("id") or "")
    if not is_text_to_text_id(model_id):
        return False
    architecture = item.get("architecture") if isinstance(item.get("architecture"), dict) else {}
    outputs = [
        str(value).lower()
        for value in (architecture.get("output_modalities") or architecture.get("modality") or [])
        if not isinstance(architecture.get("modality"), str)
    ]
    modality = architecture.get("modality")
    if isinstance(modality, str) and modality:
        # OpenRouter uses values like "text->text" or "text+image->text".
        if "->" in modality:
            outputs = [part.strip() for part in modality.split("->", 1)[-1].replace("+", " ").split()]
        else:
            outputs = [modality.lower()]
    if outputs and "text" not in outputs:
        return False
    return True


def build_llm_model_report(
    *,
    integration_id: Optional[str],
    integration_type: str,
    tested_models: Sequence[str],
    available_models: Optional[Sequence[str]] = None,
    live_supported: bool,
    live_source: Optional[str] = None,
    live_reason: Optional[str] = None,
    live_error: Optional[str] = None,
    extra: Optional[Dict[str, Any]] = None,
    match_key: Optional[Callable[[str], str]] = None,
) -> Dict[str, Any]:
    tested = unique_ids(tested_models)
    available = unique_ids(available_models or [])
    key_for = match_key or (lambda model_id: model_id.lower())
    report: Dict[str, Any] = {
        "integration_id": integration_id,
        "integration_type": integration_type,
        "tested_models": tested,
        "available_models": available,
        "live_listing": {
            "supported": live_supported,
        },
    }
    if live_source:
        report["live_listing"]["source"] = live_source
    if live_reason:
        report["live_listing"]["reason"] = live_reason
    if live_error:
        # Provider exception text can include hosts, account ids, or URLs.
        report["live_listing"]["error"] = LIVE_LIST_FAILED
    if live_supported and not live_error:
        tested_keys = {key_for(item) for item in tested}
        available_keys = {key_for(item) for item in available}
        available_not_tested = [
            item for item in available if key_for(item) not in tested_keys
        ]
        tested_not_available = [
            item for item in tested if key_for(item) not in available_keys
        ]
        if len(available) > AVAILABLE_MODEL_LIMIT:
            report["available_models_total"] = len(available)
            available = available[:AVAILABLE_MODEL_LIMIT]
            report["available_models"] = available
        if len(available_not_tested) > AVAILABLE_MODEL_LIMIT:
            report["available_not_tested_total"] = len(available_not_tested)
            available_not_tested = available_not_tested[:AVAILABLE_MODEL_LIMIT]
        report["available_not_tested"] = available_not_tested
        report["tested_not_available"] = tested_not_available
        report["note"] = (
            "tested_models is the catalog autobotAI lists and tests. "
            "available_models is the live text-to-text inventory for this account."
        )
    elif not live_supported:
        report["note"] = live_reason or (
            "This integration cannot list live models from the provider. "
            "tested_models is the catalog autobotAI lists."
        )
    else:
        report["note"] = (
            "Live model listing failed. tested_models is the catalog autobotAI lists."
        )
    if extra:
        report.update(extra)
    return report
