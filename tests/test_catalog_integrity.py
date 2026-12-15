from pathlib import Path
import json
from catalog_builder.compile_index import shard_bucket
from catalog_builder.ecosystem_auditor import merge_and_validate_profiles
from catalog_builder.uhcb import CatalogArchiveReader
from catalog_builder.validate import validate_all

ROOT = Path(__file__).resolve().parent.parent


def test_full_catalog_integrity_and_uhcb_speed() -> None:
    errs = validate_all(ROOT, check_dist=True)
    assert not errs, errs

    manifest = json.loads((ROOT / "dist/v1/manifest.json").read_text(encoding="utf-8"))
    assert manifest["total_models"] >= 15000
    assert manifest["total_device_types"] >= 170
    assert manifest["shard_count"] == 256

    dts, _, prof_errs = merge_and_validate_profiles(ROOT)
    assert not prof_errs
    assert "light" in dts and "lock" in dts and "air-conditioner" in dts

    reader = CatalogArchiveReader((ROOT / "dist/v1/miot_catalog.uhcb").read_bytes())
    assert reader.get_json("__meta__:manifest")["total_models"] == manifest["total_models"]
    light_prof = reader.get_json("profile:light")
    assert light_prof["homekit"]["primary_service"] == "Lightbulb"
    assert "gemini_home" in light_prof and "ha_matter" in light_prof and "xiaoai_voice" in light_prof

    # Verify O(1) shard resolution
    sample_model = next(iter(json.loads((ROOT / "catalog/models_index.json").read_text(encoding="utf-8"))))
    b = shard_bucket(sample_model)
    shard = json.loads((ROOT / f"dist/v1/shards/{b}.json").read_text(encoding="utf-8"))
    assert sample_model in shard["models"]
