"""Shared helpers for listing tested vs live LLM models.

``tested_models`` is the catalog autobotAI already lists in
``get_integration_specific_details()["models"]``. ``available_models`` is the
live text-to-text inventory from the connected provider, when that provider
can be asked with the credentials this integration stores.
"""

from __future__ import annotations

from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence

import requests

from autobotAI_integrations.utils.logging_config import logger


# Tokens that mark a model as not text-to-text. Matching is substring, case
# insensitive, on the model id.
_NON_TEXT_ID_TOKENS = (
    "embed",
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
    "similarity",
    "search-preview",
    "babbage",
    "davinci",
)

LIVE_LIST_FAILED = "Live model listing failed."
AVAILABLE_MODEL_LIMIT = 200

_BEDROCK_GEO_PREFIXES = (
    "global.",
    "us-gov.",
    "us.",
    "eu.",
    "apac.",
    "jp.",
    "au.",
    "in.",
    "ca.",
)

# Bedrock ids that are not chat / text-to-text. Only modality belongs here: a
# text model the catalog leaves out must still show as available.
_BEDROCK_NON_TEXT_TOKENS = (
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
    "stable-",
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


def bedrock_profile_is_text(profile_id: str) -> bool:
    return bool(profile_id) and not id_looks_non_text(profile_id, _BEDROCK_NON_TEXT_TOKENS)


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
    # Without on-demand support the plain id cannot be called; the model is
    # reached through its inference profile ids, which are listed separately.
    inference_types = summary.get("inferenceTypesSupported")
    return not inference_types or "ON_DEMAND" in inference_types


def openrouter_model_is_text(item: Dict[str, Any]) -> bool:
    if not is_text_to_text_id(str(item.get("id") or "")):
        return False
    # OpenRouter describes modality as "text->text" or "text+image->text".
    modality = str((item.get("architecture") or {}).get("modality") or "")
    return not modality or "text" in modality.split("->")[-1]


def fetch_model_rows(url: str, api_key: Optional[str]) -> List[Dict[str, Any]]:
    """Rows of an OpenAI-style ``GET /models`` reply. Raises when the call fails."""
    response = requests.get(
        url,
        headers={"Authorization": f"Bearer {api_key}"},
        timeout=20,
    )
    response.raise_for_status()
    return [row for row in response.json().get("data") or [] if isinstance(row, dict)]


def build_llm_model_report(
    *,
    integration_id: Optional[str],
    integration_type: str,
    tested_models: Sequence[str],
    available_models: Optional[Sequence[str]] = None,
    live_supported: bool,
    live_source: Optional[str] = None,
    live_reason: Optional[str] = None,
    live_failed: bool = False,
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
    if live_failed:
        # Callers log the exception. Its text can include hosts, account ids, or URLs.
        report["live_listing"]["error"] = LIVE_LIST_FAILED
    if live_supported and not live_failed:
        tested_keys = {key_for(item) for item in tested}
        available_keys = {key_for(item) for item in available}
        available_not_tested = [
            item for item in available if key_for(item) not in tested_keys
        ]
        tested_not_available = [
            item for item in tested if key_for(item) not in available_keys
        ]
        # The account has the model, but only under ids other than the tested one.
        exact_ids = {item.lower() for item in available}
        other_ids = {
            item: [other for other in available if key_for(other) == key_for(item)]
            for item in tested
            if item.lower() not in exact_ids and key_for(item) in available_keys
        }
        if other_ids:
            report["tested_available_under_other_ids"] = other_ids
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
            "available_models is the live text-to-text inventory for this account. "
            "A tested id in tested_available_under_other_ids is not callable as "
            "written here; use one of the ids listed for it."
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


def report_from_live_fetch(
    *,
    integration_id: Optional[str],
    integration_type: str,
    tested_models: Sequence[str],
    live_source: str,
    fetch: Callable[[], Sequence[str]],
    match_key: Optional[Callable[[str], str]] = None,
) -> Dict[str, Any]:
    """Report for a provider that can list models; a failed fetch keeps the catalog."""
    available: Sequence[str] = []
    live_failed = False
    try:
        available = fetch()
    except Exception as e:
        logger.warning(f"{integration_type} live model listing failed: {e}")
        live_failed = True
    return build_llm_model_report(
        integration_id=integration_id,
        integration_type=integration_type,
        tested_models=tested_models,
        available_models=available,
        live_supported=True,
        live_source=live_source,
        live_failed=live_failed,
        match_key=match_key,
    )
