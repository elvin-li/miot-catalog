"""Compile dual fast indexes: UHCB v2 binary archive + 256 SHA-256 O(1) compact v2 shards."""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import statistics
import time
from pathlib import Path
from typing import Any

from .ecosystem_auditor import merge_and_validate_profiles
from .uhcb import CatalogArchiveReader, CatalogBuilder

URN_DEVICE_PREFIX = "urn:miot-spec-v2:device:"


def shard_bucket(model: str) -> str:
    return hashlib.sha256(model.strip().lower().encode("utf-8")).hexdigest()[:2]


def encode_compact_urn(model: str, urn: str, dt_name: str, prefix: str = URN_DEVICE_PREFIX) -> dict[str, Any]:
    """Encode a model URN + dt compactly for v2 shards, lossless on round-trip."""
    if urn.startswith(prefix):
        segs = urn[len(prefix) :].split(":")
        if len(segs) >= 4:
            parts = model.split(".")
            if len(parts) >= 2 and segs[2] == f"{parts[0]}-{parts[-1]}":
                segs[2] = "~"
            out: dict[str, Any] = {"u": ":".join(segs)}
            if dt_name != segs[0]:
                out["dt"] = dt_name
            return out
    return {"urn": urn, "dt": dt_name}


def expand_shard_model(model: str, entry: dict[str, Any], prefix: str = URN_DEVICE_PREFIX) -> tuple[str, str]:
    """Expand (urn, dt) from a v1 or v2 compact shard model entry."""
    if "u" in entry:
        segs = entry["u"].split(":")
        dt_name = entry.get("dt") or segs[0]
        if len(segs) >= 4 and segs[2] == "~":
            parts = model.split(".")
            if len(parts) >= 2:
                segs[2] = f"{parts[0]}-{parts[-1]}"
        return prefix + ":".join(segs), dt_name
    return entry["urn"], entry["dt"]


def compile_indexes(repo_root: Path) -> dict[str, Any]:
    t0 = time.perf_counter()
    cat_dir = repo_root / "catalog"
    dist_dir = repo_root / "dist" / "v1"
    shards_out_dir = dist_dir / "shards"
    shards_out_dir.mkdir(parents=True, exist_ok=True)

    models_index: dict[str, Any] = json.loads((cat_dir / "models_index.json").read_text(encoding="utf-8"))
    miio2miot: dict[str, Any] = json.loads((cat_dir / "miio2miot.json").read_text(encoding="utf-8"))
    spec_patches: dict[str, Any] = json.loads((cat_dir / "spec_patches.json").read_text(encoding="utf-8"))
    ble_templates: dict[str, Any] = json.loads((cat_dir / "ble_mesh_templates.json").read_text(encoding="utf-8"))
    sync_meta: dict[str, Any] = json.loads((cat_dir / "sync_meta.json").read_text(encoding="utf-8"))

    dt_profiles, model_overrides, errs = merge_and_validate_profiles(repo_root)
    if errs:
        raise RuntimeError(f"Profile validation failed ({len(errs)} errors): {errs[:5]}")

    # Also read community overrides from overrides/**/*.json
    community_overrides: dict[str, Any] = {}
    ov_dir = repo_root / "overrides"
    if ov_dir.exists():
        for ov_file in sorted(ov_dir.rglob("*.json")):
            ov = json.loads(ov_file.read_text(encoding="utf-8"))
            m = str(ov.get("model") or "").strip()
            if m:
                community_overrides[m] = ov

    miio_low_map = {str(k).lower(): v for k, v in miio2miot.items()}

    # 1. Build UHCB v2 binary archive (deduplicated: canonical model:<model>, no redundant urn:/pname:)
    builder = CatalogBuilder()
    buckets: dict[str, dict[str, Any]] = {f"{i:02x}": {} for i in range(256)}

    for model, meta in models_index.items():
        urn = meta["urn"]
        dt_name = meta["dt"]
        compact: dict[str, Any] = {
            "urn": urn,
            "dt": dt_name,
            "v": meta.get("v", 1),
        }
        if meta.get("zh"):
            compact["zh"] = meta["zh"]
        if meta.get("en"):
            compact["en"] = meta["en"]
        if meta.get("flags"):
            compact["flags"] = meta["flags"]
        builder.insert_json(f"model:{model}", compact)

        b = shard_bucket(model)
        shard_entry = encode_compact_urn(model, urn, dt_name, URN_DEVICE_PREFIX)
        shard_entry["v"] = meta.get("v", 1)
        if meta.get("zh"):
            shard_entry["zh"] = meta["zh"]
        if meta.get("en"):
            shard_entry["en"] = meta["en"]
        if meta.get("flags"):
            shard_entry["flags"] = meta["flags"]

        m_low = model.lower()
        miio_entry = miio_low_map.get(m_low)
        if miio_entry:
            shard_entry["miio2miot"] = miio_entry
        patch_entry = spec_patches.get(urn)
        if patch_entry:
            shard_entry["patch"] = patch_entry
        ov = community_overrides.get(model) or model_overrides.get(model)
        if ov:
            shard_entry["override"] = ov
            builder.insert_json(f"override:{model}", ov)
        buckets[b][model] = shard_entry

    clean_dt_profiles: dict[str, Any] = {}
    for dt_name, prof in sorted(dt_profiles.items()):
        # Store clean profile (strip redundant model_overrides map so profile:<dt> stays compact)
        clean_prof = {k: v for k, v in prof.items() if k != "model_overrides"}
        clean_dt_profiles[dt_name] = clean_prof
        builder.insert_json(f"profile:{dt_name}", clean_prof)

    for lk, mval in miio_low_map.items():
        builder.insert_json(f"miio:{lk}", mval)

    for urn, pval in spec_patches.items():
        builder.insert_json(f"patch:{urn}", pval)

    for urn, tval in ble_templates.items():
        builder.insert_json(f"ble_tpl:{urn}", tval)

    manifest_meta = {
        "schema_version": 1,
        "uhcb_version": 2,
        "shard_schema_version": 2,
        "synced_at": sync_meta.get("synced_at"),
        "total_models": len(models_index),
        "total_device_types": len(dt_profiles),
        "shard_count": 256,
        "miio2miot_count": len(miio_low_map),
        "spec_patches_count": len(spec_patches),
        "ble_templates_count": len(ble_templates),
        "community_overrides_count": len(community_overrides),
    }
    builder.insert_json("__meta__:manifest", manifest_meta)

    uhcb_bytes = builder.build_bytes()
    uhcb_path = dist_dir / "miot_catalog.uhcb"
    uhcb_path.write_bytes(uhcb_bytes)
    uhcb_sha = hashlib.sha256(uhcb_bytes).hexdigest()

    # 2. Write centralized profiles.json + profiles.json.gz
    profiles_payload = {
        "schema_version": 1,
        "profiles": clean_dt_profiles,
    }
    profiles_raw = (json.dumps(profiles_payload, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
    profiles_gz = gzip.compress(profiles_raw, compresslevel=9, mtime=0)
    (dist_dir / "profiles.json").write_bytes(profiles_raw)
    (dist_dir / "profiles.json.gz").write_bytes(profiles_gz)
    profiles_sha = hashlib.sha256(profiles_raw).hexdigest()

    # 3. Write 256 O(1) compact v2 static shards (.json + .json.gz)
    shard_hashes: dict[str, str] = {}
    shard_sizes: list[int] = []
    shard_gz_sizes: list[int] = []
    for b in sorted(buckets):
        payload = {
            "schema_version": 2,
            "bucket": b,
            "profiles_url": "dist/v1/profiles.json",
            "p": URN_DEVICE_PREFIX,
            "models": buckets[b],
        }
        raw = (json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
        gz = gzip.compress(raw, compresslevel=9, mtime=0)
        (shards_out_dir / f"{b}.json").write_bytes(raw)
        (shards_out_dir / f"{b}.json.gz").write_bytes(gz)
        shard_hashes[b] = hashlib.sha256(raw).hexdigest()
        shard_sizes.append(len(raw))
        shard_gz_sizes.append(len(gz))

    # 4. Quick read benchmark on compiled UHCB
    reader = CatalogArchiveReader(uhcb_bytes)
    sample_keys = [f"model:{m}" for m in list(models_index)[:500]]
    tb0 = time.perf_counter()
    for k in sample_keys:
        assert reader.get_bytes(k) is not None
    tb1 = time.perf_counter()
    us_per_lookup = ((tb1 - tb0) * 1e6) / max(1, len(sample_keys))

    manifest_out = {
        **manifest_meta,
        "uhcb_bytes": len(uhcb_bytes),
        "uhcb_sha256": uhcb_sha,
        "uhcb_entries": len(reader),
        "uhcb_us_per_lookup": round(us_per_lookup, 2),
        "profiles_sha256": profiles_sha,
        "profiles_bytes": len(profiles_raw),
        "profiles_gz_bytes": len(profiles_gz),
        "shard_median_bytes": round(statistics.median(shard_sizes)),
        "shard_median_gz_bytes": round(statistics.median(shard_gz_sizes)),
        "compile_seconds": round(time.perf_counter() - t0, 2),
        "shard_hashes": shard_hashes,
    }
    (dist_dir / "manifest.json").write_text(
        json.dumps(manifest_out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return manifest_out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo-root", default=str(Path(__file__).resolve().parent.parent))
    args = ap.parse_args()
    res = compile_indexes(Path(args.repo_root))
    summary = {k: v for k, v in res.items() if k != "shard_hashes"}
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
