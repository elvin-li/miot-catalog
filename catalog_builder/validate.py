"""Validate catalog consistency, community PR overrides, and privacy hygiene."""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

from .compile_index import shard_bucket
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
        if not uhcb_path.exists() or not manifest_path.exists():
            errors.append("missing dist/v1/miot_catalog.uhcb or manifest.json")
            return errors
        reader = CatalogArchiveReader(uhcb_path.read_bytes())
        models = json.loads((repo_root / "catalog" / "models_index.json").read_text(encoding="utf-8"))
        # Spot-check every shard exists & sample UHCB lookup across all buckets
        shards_cache: dict[str, dict] = {}
        for i in range(256):
            sp = dist / "shards" / f"{i:02x}.json"
            if not sp.exists():
                errors.append(f"missing shard {sp.name}")
            else:
                shards_cache[f"{i:02x}"] = json.loads(sp.read_text(encoding="utf-8"))
        for idx, (model, meta) in enumerate(models.items()):
            b = shard_bucket(model)
            sh = shards_cache.get(b) or {}
            if model not in (sh.get("models") or {}):
                errors.append(f"{model} missing from shard {b}")
                break
            if meta["dt"] not in (sh.get("profiles") or {}):
                errors.append(f"{model} dt {meta['dt']} missing from shard {b} profiles")
                break
            if idx % 50 == 0 and reader.get_bytes(f"model:{model}") is None:
                errors.append(f"{model} missing from UHCB archive")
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
