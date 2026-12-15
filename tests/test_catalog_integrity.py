import gzip
import json
from pathlib import Path

from catalog_builder.compile_index import (
    URN_DEVICE_PREFIX,
    encode_compact_urn,
    expand_shard_model,
    shard_bucket,
)
from catalog_builder.ecosystem_auditor import merge_and_validate_profiles
from catalog_builder.uhcb import CatalogArchiveReader, CatalogBuilder
from catalog_builder.validate import validate_all

ROOT = Path(__file__).resolve().parent.parent


def test_uhcb_v2_and_v1_roundtrip_and_edge_cases() -> None:
    b = CatalogBuilder()
    for i in range(260):
        k = f"__meta__:k{i:03d}" if i < 70 else f"model:brand.dev.m{i:03d}"
        b.insert_json(k, {"i": i, "zh": f"设备{i}"})
    # Tiny incompressible payload triggers V2_RAW_BLOCK_FLAG path in single-entry/short block
    b.insert_bytes("a_boundary_in_meta_block", b"123")
    b.insert_bytes("zzz_last", b"999")

    blob_v2 = b.build_bytes()
    blob_v1 = b.build_v1_bytes()

    for expected_ver, blob in ((2, blob_v2), (1, blob_v1)):
        reader = CatalogArchiveReader(blob)
        assert reader.version == expected_ver
        assert len(reader) == 262
        assert reader.get_bytes("a_boundary_in_meta_block") == b"123"
        assert reader.get_bytes("zzz_last") == b"999"
        assert reader.get_json("__meta__:k069") == {"i": 69, "zh": "设备69"}
        assert reader.get_json("model:brand.dev.m150") == {"i": 150, "zh": "设备150"}
        assert reader.get_bytes("0_before_all") is None
        assert reader.get_bytes("model:missing") is None
        assert reader.get_bytes("zzzz_after_all") is None
        # Convenience fallback for pname:<model>
        assert reader.get_json("pname:brand.dev.m150") == {"zh": "设备150"}


def test_compact_v2_urn_roundtrip() -> None:
    cases = [
        (
            "090615.airc.a07s",
            "urn:miot-spec-v2:device:air-conditioner:0000A004:090615-a07s:1:0000C81A",
            "air-conditioner",
            True,
        ),
        (
            "hhcc.bleflowerpot.v2",
            "urn:miot-spec-v2:device:plant-monitor:0000A030:hhcc-pot-v2:1",
            "plant-monitor",
            False,
        ),
        (
            "custom.dev.v1",
            "urn:custom:device:light:custom-v1:1",
            "light",
            False,
        ),
    ]
    for model, urn, dt, expect_tilde in cases:
        enc = encode_compact_urn(model, urn, dt)
        if expect_tilde:
            assert ":~:" in enc["u"]
            assert "dt" not in enc
        exp_urn, exp_dt = expand_shard_model(model, enc, URN_DEVICE_PREFIX)
        assert exp_urn == urn
        assert exp_dt == dt


def test_full_catalog_integrity_and_uhcb_speed() -> None:
    errs = validate_all(ROOT, check_dist=True)
    assert not errs, errs

    manifest = json.loads((ROOT / "dist/v1/manifest.json").read_text(encoding="utf-8"))
    assert manifest["uhcb_version"] == 2
    assert manifest["shard_schema_version"] == 2
    assert manifest["total_models"] >= 15000
    assert manifest["total_device_types"] >= 170
    assert manifest["shard_count"] == 256
    assert manifest["profiles_bytes"] > 0
    assert manifest["profiles_gz_bytes"] > 0
    assert manifest["shard_median_bytes"] > 0
    assert manifest["shard_median_gz_bytes"] > 0

    dts, _, prof_errs = merge_and_validate_profiles(ROOT)
    assert not prof_errs
    assert "light" in dts and "lock" in dts and "air-conditioner" in dts

    # Verify centralized profiles.json + .gz
    profiles_raw = (ROOT / "dist/v1/profiles.json").read_bytes()
    profiles_gz = (ROOT / "dist/v1/profiles.json.gz").read_bytes()
    assert gzip.decompress(profiles_gz) == profiles_raw
    profiles_doc = json.loads(profiles_raw.decode("utf-8"))
    assert profiles_doc["schema_version"] == 1
    assert set(profiles_doc["profiles"]) == set(dts)

    reader = CatalogArchiveReader((ROOT / "dist/v1/miot_catalog.uhcb").read_bytes())
    assert reader.version == 2
    meta = reader.get_json("__meta__:manifest")
    assert meta["total_models"] == manifest["total_models"]
    assert meta["uhcb_version"] == 2
    light_prof = reader.get_json("profile:light")
    assert light_prof["homekit"]["primary_service"] == "Lightbulb"
    assert "gemini_home" in light_prof and "ha_matter" in light_prof and "xiaoai_voice" in light_prof

    # Verify deduplicated UHCB + O(1) compact v2 shard resolution
    models_idx = json.loads((ROOT / "catalog/models_index.json").read_text(encoding="utf-8"))
    sample_model, sample_meta = next(iter(models_idx.items()))
    assert not reader.contains_raw_key(f"urn:{sample_model}")
    assert not reader.contains_raw_key(f"pname:{sample_model}")
    assert reader.get_json(f"model:{sample_model}")["urn"] == sample_meta["urn"]
    assert reader.get_json(f"urn:{sample_model}") == sample_meta["urn"]

    b = shard_bucket(sample_model)
    shard_raw = (ROOT / f"dist/v1/shards/{b}.json").read_bytes()
    shard_gz = (ROOT / f"dist/v1/shards/{b}.json.gz").read_bytes()
    assert gzip.decompress(shard_gz) == shard_raw
    shard = json.loads(shard_raw.decode("utf-8"))
    assert shard["schema_version"] == 2
    assert shard["profiles_url"] == "dist/v1/profiles.json"
    assert sample_model in shard["models"]
    exp_urn, exp_dt = expand_shard_model(sample_model, shard["models"][sample_model], shard["p"])
    assert exp_urn == sample_meta["urn"]
    assert exp_dt == sample_meta["dt"]
    assert exp_dt in profiles_doc["profiles"]
