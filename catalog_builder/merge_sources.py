"""Merge local UniHome, ESPHome-Xiaomi-Mesh, and community override MIoT data sources."""

from __future__ import annotations

import gzip
import json
from collections import defaultdict
from pathlib import Path
from typing import Any

DEFAULT_UNIHOME_DATA = Path("/Volumes/PhotoVault/ai-offload/unihome/unihome/core/customizes/data")
DEFAULT_UNIHOME_XG3 = Path("/Volumes/PhotoVault/ai-offload/unihome/unihome/transports/gateway_root/converters/data/xg3_devices.json.gz")
DEFAULT_ESPHOME_CATALOG = Path("/Users/a0000/Services/esphome-xiaomi-mesh/rust/assets/miot_mesh_catalog.json.gz")

DEVICE_URN_PREFIX = "urn:miot-spec-v2:device:"


def read_json_auto(path: Path) -> Any:
    raw = path.read_bytes()
    if path.suffix == ".gz":
        raw = gzip.decompress(raw)
    return json.loads(raw)


def parse_urn_parts(urn: str) -> tuple[str, str, int]:
    """Return ``(device_type, vendor_model_slug, version)`` from a MIoT URN."""
    parts = urn.split(":")
    dt = parts[3] if len(parts) > 3 else "unknown"
    slug = parts[4] if len(parts) > 4 else ""
    ver = 1
    if len(parts) > 6 and parts[6].isdigit():
        ver = int(parts[6])
    return dt, slug, ver


def expand_miot_models(doc: dict[str, Any]) -> dict[str, str]:
    out: dict[str, str] = {}
    for model, urn in (doc.get("models") or {}).items():
        if isinstance(urn, str) and urn.startswith("urn:"):
            out[str(model)] = urn
    pfx = str(doc.get("p") or DEVICE_URN_PREFIX)
    for dt, bucket in (doc.get("t") or {}).items():
        if not isinstance(bucket, dict):
            continue
        for model, vstr in bucket.items():
            if not isinstance(vstr, str):
                continue
            if vstr.startswith("@"):
                urn = f"{pfx}{dt}:{vstr[1:]}"
            else:
                parts = str(model).split(".")
                stem = f"{parts[0]}-{parts[-1]}" if len(parts) >= 2 else str(model)
                urn = f"{pfx}{dt}:{stem}:{vstr}"
            out[str(model)] = urn
    for model, urn in (doc.get("o") or {}).items():
        if isinstance(urn, str) and urn.startswith("urn:"):
            out[str(model)] = urn
    return out


def expand_catalog_urn(raw: str, dt_table: list[str], model: str = "") -> str:
    s = raw.strip()
    if not s or s.startswith("urn:") or not dt_table:
        return s
    if ":" not in s:
        return s
    di_s, rest = s.split(":", 1)
    if not di_s.isdigit():
        return s
    di = int(di_s)
    if di >= len(dt_table):
        return s
    parts = rest.split(":")
    if parts and parts[0] == "~" and model:
        mp = model.split(".")
        parts[0] = f"{mp[0]}-{mp[-1]}" if len(mp) >= 2 else model
    return f"{DEVICE_URN_PREFIX}{dt_table[di]}:{':'.join(parts)}"


def extract_product_names(doc: dict[str, Any]) -> dict[str, dict[str, str]]:
    zh_map: dict[str, str] = {}
    en_map: dict[str, str] = {}
    is_v2 = doc.get("v") == 2

    def _collect(src: Any, dst: dict[str, str]) -> None:
        if not isinstance(src, dict):
            return
        if is_v2:
            for prefix, group in src.items():
                if not isinstance(group, dict):
                    continue
                for sub, val in group.items():
                    if isinstance(val, str) and val.strip():
                        m = sub if not prefix else f"{prefix}.{sub}"
                        dst[m] = val.strip()
        else:
            for k, val in src.items():
                if isinstance(val, str) and val.strip():
                    dst[str(k)] = val.strip()

    _collect(doc.get("zh"), zh_map)
    _collect(doc.get("en"), en_map)
    out: dict[str, dict[str, str]] = {}
    for m in sorted(set(zh_map) | set(en_map)):
        entry: dict[str, str] = {}
        if m in zh_map:
            entry["zh"] = zh_map[m]
        if m in en_map:
            entry["en"] = en_map[m]
        out[m] = entry
    return out


def merge_local_sources(
    repo_root: Path,
    unihome_data: Path = DEFAULT_UNIHOME_DATA,
    unihome_xg3: Path = DEFAULT_UNIHOME_XG3,
    esphome_catalog: Path = DEFAULT_ESPHOME_CATALOG,
) -> dict[str, Any]:
    """Merge local curated datasets into normalized intermediate dicts."""
    models_urn: dict[str, str] = {}
    ble_mesh_models: set[str] = set()
    ble_templates: dict[str, Any] = {}
    product_names: dict[str, dict[str, str]] = {}
    miio2miot: dict[str, Any] = {}
    spec_patches: dict[str, Any] = {}
    vendor_customizes: dict[str, Any] = {"models": {}, "entities": {}, "global_converters": []}
    xg3_devices: dict[str, Any] = {}

    if (unihome_data / "miot_models.json.gz").exists():
        doc = read_json_auto(unihome_data / "miot_models.json.gz")
        models_urn.update(expand_miot_models(doc))

    if (unihome_data / "product_names.json.gz").exists():
        product_names.update(extract_product_names(read_json_auto(unihome_data / "product_names.json.gz")))

    if (unihome_data / "miio2miot.json").exists():
        doc = read_json_auto(unihome_data / "miio2miot.json")
        miio2miot = dict(doc.get("models") or {})

    if (unihome_data / "spec_patches.json").exists():
        doc = read_json_auto(unihome_data / "spec_patches.json")
        spec_patches = dict(doc.get("patches") or {})

    if (unihome_data / "miot_customizes.json").exists():
        doc = read_json_auto(unihome_data / "miot_customizes.json")
        vendor_customizes["models"] = dict(doc.get("models") or {})
        vendor_customizes["entities"] = dict(doc.get("entities") or {})
        vendor_customizes["global_converters"] = list(doc.get("global_converters") or [])

    if unihome_xg3.exists():
        doc = read_json_auto(unihome_xg3)
        for dev in doc.get("devices") or []:
            if isinstance(dev, dict) and dev.get("model"):
                xg3_devices[str(dev["model"])] = dev

    if esphome_catalog.exists():
        doc = read_json_auto(esphome_catalog)
        dt_table = [str(x) for x in (doc.get("dt") or [])]
        templates = list(doc.get("templates") or [])
        for model, compact in (doc.get("models") or {}).items():
            full_urn = expand_catalog_urn(str(compact), dt_table, str(model))
            ble_mesh_models.add(str(model))
            models_urn.setdefault(str(model), full_urn)
        for raw_urn, tpl_idx in (doc.get("urn_tpl") or {}).items():
            if isinstance(tpl_idx, int) and 0 <= tpl_idx < len(templates):
                full_urn = expand_catalog_urn(str(raw_urn), dt_table, "")
                ble_templates[full_urn] = templates[tpl_idx]

    # Merge community PR overrides if present
    community_overrides: dict[str, Any] = {}
    overrides_dir = repo_root / "overrides"
    if overrides_dir.exists():
        for ov_path in sorted(overrides_dir.rglob("*.json")):
            try:
                ov = json.loads(ov_path.read_text(encoding="utf-8"))
            except Exception:
                continue
            model = str(ov.get("model") or "").strip()
            if model:
                community_overrides[model] = ov
                if isinstance(ov.get("urn"), str) and ov["urn"].startswith("urn:"):
                    models_urn[model] = ov["urn"]
                if ov.get("zh") or ov.get("en"):
                    p = product_names.setdefault(model, {})
                    if ov.get("zh"):
                        p["zh"] = str(ov["zh"])
                    if ov.get("en"):
                        p["en"] = str(ov["en"])

    # Persist normalized source files
    cat_dir = repo_root / "catalog"
    cat_dir.mkdir(parents=True, exist_ok=True)
    (cat_dir / "miio2miot.json").write_text(json.dumps(miio2miot, ensure_ascii=False, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    (cat_dir / "spec_patches.json").write_text(json.dumps(spec_patches, ensure_ascii=False, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    (cat_dir / "vendor_customizes.json").write_text(json.dumps(vendor_customizes, ensure_ascii=False, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    (cat_dir / "ble_mesh_templates.json").write_text(json.dumps(ble_templates, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8")
    (cat_dir / "product_names.json").write_text(json.dumps(product_names, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8")

    return {
        "models_urn": models_urn,
        "ble_mesh_models": sorted(ble_mesh_models),
        "ble_templates": ble_templates,
        "product_names": product_names,
        "miio2miot": miio2miot,
        "spec_patches": spec_patches,
        "vendor_customizes": vendor_customizes,
        "xg3_devices": xg3_devices,
        "community_overrides": community_overrides,
    }
