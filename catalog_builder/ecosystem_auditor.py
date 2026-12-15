"""Validation and schema helpers for Hydrogen-audited 4-ecosystem MIoT profiles."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

REQUIRED_ECOSYSTEMS = ("homekit", "gemini_home", "ha_matter", "xiaoai_voice")
VALID_BUDGET_TIERS = {"primary", "subservice", "exclude"}
VALID_CHALLENGE_HINTS = {"none", "ackNeeded", "pinNeeded"}


def validate_profile_entry(dt_name: str, entry: Any) -> list[str]:
    errors: list[str] = []
    if not isinstance(entry, dict):
        return [f"{dt_name}: profile must be a dict"]
    for eco in REQUIRED_ECOSYSTEMS:
        if not isinstance(entry.get(eco), dict):
            errors.append(f"{dt_name}: missing or non-dict '{eco}'")
    if errors:
        return errors

    hk = entry["homekit"]
    if not hk.get("primary_service"):
        errors.append(f"{dt_name}: homekit.primary_service required")
    if hk.get("bridge_budget_tier") not in VALID_BUDGET_TIERS:
        errors.append(f"{dt_name}: homekit.bridge_budget_tier invalid: {hk.get('bridge_budget_tier')}")

    gh = entry["gemini_home"]
    if not gh.get("device_type") or not isinstance(gh.get("traits"), list):
        errors.append(f"{dt_name}: gemini_home.device_type and traits[] required")
    if gh.get("challenge_hint") not in VALID_CHALLENGE_HINTS:
        errors.append(f"{dt_name}: gemini_home.challenge_hint invalid: {gh.get('challenge_hint')}")

    hm = entry["ha_matter"]
    if not hm.get("ha_platform") or not hm.get("matter_device_type_hex"):
        errors.append(f"{dt_name}: ha_matter.ha_platform and matter_device_type_hex required")

    xa = entry["xiaoai_voice"]
    if not isinstance(xa.get("aliases_zh"), list) or not isinstance(xa.get("aliases_en"), list):
        errors.append(f"{dt_name}: xiaoai_voice.aliases_zh[] and aliases_en[] required")
    return errors


def merge_and_validate_profiles(repo_root: Path) -> tuple[dict[str, Any], dict[str, Any], list[str]]:
    """Load all ``catalog/profiles/*.json`` and check 100% coverage of ``device_types_summary.json``."""
    cat_dir = repo_root / "catalog"
    dt_summary = json.loads((cat_dir / "device_types_summary.json").read_text(encoding="utf-8"))
    profiles_dir = cat_dir / "profiles"

    merged_dt_profiles: dict[str, Any] = {}
    merged_model_overrides: dict[str, Any] = {}
    errors: list[str] = []

    if profiles_dir.exists():
        for pfile in sorted(profiles_dir.glob("*.json")):
            try:
                doc = json.loads(pfile.read_text(encoding="utf-8"))
            except Exception as exc:
                errors.append(f"{pfile.name}: invalid JSON: {exc}")
                continue
            dt_map = doc.get("device_types") or {}
            if not isinstance(dt_map, dict):
                errors.append(f"{pfile.name}: missing device_types dict")
                continue
            for dt_name, entry in dt_map.items():
                errs = validate_profile_entry(dt_name, entry)
                errors.extend(errs)
                if not errs:
                    merged_dt_profiles[dt_name] = entry
                    for m_pat, m_ov in (entry.get("model_overrides") or {}).items():
                        if isinstance(m_ov, dict):
                            merged_model_overrides[m_pat] = m_ov

            for m_pat, m_ov in (doc.get("model_overrides") or {}).items():
                if isinstance(m_ov, dict):
                    merged_model_overrides[m_pat] = m_ov

    missing = sorted(set(dt_summary) - set(merged_dt_profiles))
    if missing:
        errors.append(f"Missing {len(missing)} device_type profiles: {missing[:15]}")
    return merged_dt_profiles, merged_model_overrides, errors
