"""Validate catalog consistency, community PR overrides, and privacy hygiene."""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import re
from pathlib import Path

from .compile_index import URN_DEVICE_PREFIX, expand_shard_model, shard_bucket
from .ecosystem_auditor import merge_and_validate_profiles
from .uhcb import CatalogArchiveReader

_PRIVATE_PATTERNS = (
    re.compile(r"\b192\.168\.\d{1,3}\.\d{1,3}\b"),
    re.compile(r"\b10\.\d{1,3}\.\d{1,3}\.\d{1,3}\b"),
    re.compile(r"(?:passToken|serviceToken|ssecurity)\s*[:=]\s*['\"][A-Za-z0-9+/=]{16,}"),
)


def validate_overrides(repo_root: Path) -> list[str]:
    errors: list[str] = []
    ov_dir = repo_root / "overrides"
    if not ov_dir.exists():
        return errors
    for p in sorted(ov_dir.rglob("*.json")):
        try:
            doc = json.loads(p.read_text(encoding="utf-8"))
        except Exception as exc:
            errors.append(f"{p}: invalid JSON ({exc})")
            continue
        if not isinstance(doc, dict) or not isinstance(doc.get("model"), str):
            errors.append(f"{p}: missing string 'model'")
            continue
        if not re.match(r"^[a-z0-9_-]+(\.[a-z0-9_-]+)+$", doc["model"]):
            errors.append(f"{p}: invalid model slug {doc['model']!r}")
        if "urn" in doc and not str(doc["urn"]).startswith("urn:miot-spec-v2:device:"):
            errors.append(f"{p}: invalid URN {doc['urn']!r}")
    return errors


def validate_all(repo_root: Path, check_dist: bool = True) -> list[str]:
    errors = validate_overrides(repo_root)
    _, _, prof_errs = merge_and_validate_profiles(repo_root)
    errors.extend(prof_errs)

    if check_dist:
        dist = repo_root / "dist" / "v1"
        uhcb_path = dist / "miot_catalog.uhcb"
        manifest_path = dist / "manifest.json"
        profiles_path = dist / "profiles.json"
        profiles_gz_path = dist / "profiles.json.gz"
        if not uhcb_path.exists() or not manifest_path.exists():
            errors.append("missing dist/v1/miot_catalog.uhcb or manifest.json")
            return errors
        if not profiles_path.exists() or not profiles_gz_path.exists():
            errors.append("missing dist/v1/profiles.json or profiles.json.gz")
            return errors

        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if manifest.get("uhcb_version") != 2 or manifest.get("shard_schema_version") != 2:
            errors.append("manifest.json missing uhcb_version=2 or shard_schema_version=2")

        profiles_raw = profiles_path.read_bytes()
        profiles_gz_raw = profiles_gz_path.read_bytes()
        if gzip.decompress(profiles_gz_raw) != profiles_raw:
            errors.append("profiles.json.gz does not decompress to profiles.json")
        if hashlib.sha256(profiles_raw).hexdigest() != manifest.get("profiles_sha256"):
            errors.append("profiles.json sha256 mismatch against manifest")
        profiles_doc = json.loads(profiles_raw.decode("utf-8"))
        profiles_map = profiles_doc.get("profiles") or {}
        if profiles_doc.get("schema_version") != 1 or not isinstance(profiles_map, dict) or not profiles_map:
            errors.append("profiles.json invalid schema_version or empty profiles")

        reader = CatalogArchiveReader(uhcb_path.read_bytes())
        if reader.version != 2:
            errors.append(f"expected UHCB v2 archive, got v{reader.version}")
        models = json.loads((repo_root / "catalog" / "models_index.json").read_text(encoding="utf-8"))

        # Check all 256 .json + .json.gz shards and verify lossless expansion for every model
        shards_cache: dict[str, dict] = {}
        for i in range(256):
            b = f"{i:02x}"
            sp = dist / "shards" / f"{b}.json"
            sp_gz = dist / "shards" / f"{b}.json.gz"
            if not sp.exists() or not sp_gz.exists():
                errors.append(f"missing shard {b}.json or {b}.json.gz")
                continue
            raw = sp.read_bytes()
            gz_raw = sp_gz.read_bytes()
            if gzip.decompress(gz_raw) != raw:
                errors.append(f"shard {b}.json.gz does not decompress to {b}.json")
                continue
            sh = json.loads(raw.decode("utf-8"))
            if sh.get("schema_version") != 2 or sh.get("bucket") != b:
                errors.append(f"shard {b}.json invalid v2 header")
            if sh.get("profiles_url") != "dist/v1/profiles.json" or sh.get("p") != URN_DEVICE_PREFIX:
                errors.append(f"shard {b}.json invalid profiles_url or prefix 'p'")
            shards_cache[b] = sh

        for idx, (model, meta) in enumerate(models.items()):
            b = shard_bucket(model)
            sh = shards_cache.get(b) or {}
            sh_models = sh.get("models") or {}
            if model not in sh_models:
                errors.append(f"{model} missing from shard {b}")
                break
            expanded_urn, expanded_dt = expand_shard_model(
                model, sh_models[model], sh.get("p", URN_DEVICE_PREFIX)
            )
            if expanded_urn != meta["urn"]:
                errors.append(f"{model} expanded URN mismatch: {expanded_urn!r} != {meta['urn']!r}")
                break
            if expanded_dt != meta["dt"]:
                errors.append(f"{model} expanded dt mismatch: {expanded_dt!r} != {meta['dt']!r}")
                break
            if expanded_dt not in profiles_map:
                errors.append(f"{model} dt {expanded_dt} missing from profiles.json")
                break
            if idx % 50 == 0:
                m_doc = reader.get_json(f"model:{model}")
                if not m_doc or m_doc.get("urn") != meta["urn"] or m_doc.get("dt") != meta["dt"]:
                    errors.append(f"{model} missing or invalid in UHCB archive")
                    break
                if reader.contains_raw_key(f"urn:{model}") or reader.contains_raw_key(f"pname:{model}"):
                    errors.append(f"{model} still has redundant urn:/pname: key in UHCB archive")
                    break

    # Privacy scan on catalog/ and overrides/
    for folder in (repo_root / "catalog", repo_root / "overrides"):
        if not folder.exists():
            continue
        for f in folder.rglob("*.json"):
            txt = f.read_text(encoding="utf-8", errors="ignore")
            for pat in _PRIVATE_PATTERNS:
                if pat.search(txt):
                    errors.append(f"privacy pattern matched in {f}: {pat.pattern}")
                    break
    return errors


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo-root", default=str(Path(__file__).resolve().parent.parent))
    ap.add_argument("--skip-dist", action="store_true")
    args = ap.parse_args()
    errs = validate_all(Path(args.repo_root), check_dist=not args.skip_dist)
    if errs:
        for e in errs[:20]:
            print("ERROR:", e)
        return 1
    print("ALL CATALOG VALIDATION CHECKS PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
