"""Sync full MIoT catalog with live ``miot-spec.org`` & partition into Hydrogen audit shards."""

from __future__ import annotations

import argparse
import concurrent.futures
import datetime as dt
import json
import urllib.error
import urllib.parse
import urllib.request
from collections import defaultdict
from pathlib import Path
from typing import Any

from .merge_sources import merge_local_sources, parse_urn_parts

MIOT_INSTANCES_URL = "https://miot-spec.org/miot-spec-v2/instances?status=released"
MIOT_INSTANCE_URL = "https://miot-spec.org/miot-spec-v2/instance"

# 14 cohesive Hydrogen swarm domain buckets covering every MIoT device_type.
SHARD_BUCKETS: dict[str, tuple[str, ...]] = {
    "01_lighting": (
        "light", "night-light", "ceiling-light", "desk-lamp", "strip-light",
        "ambient-light", "magnetic-track-light",
    ),
    "02_switch_outlet": (
        "switch", "outlet", "power-strip", "wall-switch", "wireless-switch",
        "relay", "scene-switch",
    ),
    "03_climate_hvac": (
        "air-conditioner", "thermostat", "heater", "electric-heater",
        "floor-heating", "fresh-air-system", "air-conditioning-outlet",
        "bath-heater", "towel-rack",
    ),
    "04_air_treatment": (
        "air-purifier", "fan", "humidifier", "dehumidifier", "diffuser",
        "sterilizer", "air-monitor", "air-fresh",
    ),
    "05_curtain_closure": (
        "curtain", "window-opener", "clothes-dryer", "airer", "garage-door",
        "door", "window", "roller-shade", "venetian-blind",
    ),
    "06_security_lock": (
        "lock", "door-lock", "safe-box", "alertor", "alarm", "gateway-alarm",
        "cat-eye", "doorbell",
    ),
    "07_camera_vision": (
        "camera", "video-doorbell", "nvr", "monitor",
    ),
    "08_cleaning_robot": (
        "vacuum", "mop", "scrubbing-machine", "window-cleaner",
        "dishwasher", "washer", "dryer", "washer-dryer",
    ),
    "09_sensors_env": (
        "temperature-humidity-sensor", "thermometer", "hygrometer",
        "illumination-sensor", "air-quality-sensor", "pm25-sensor",
        "co2-sensor", "tvoc-sensor", "weather-station",
    ),
    "10_sensors_safety": (
        "motion-sensor", "magnet-sensor", "submersion-sensor", "smoke-sensor",
        "gas-sensor", "vibration-sensor", "presence-sensor", "occupancy-sensor",
        "human-sensor", "water-leak-sensor", "sos-button", "remote-control",
    ),
    "11_kitchen_water": (
        "kettle", "water-heater", "water-purifier", "water-dispenser",
        "rice-cooker", "induction-cooker", "oven", "microwave-oven",
        "coffee-maker", "range-hood", "gas-stove", "refrigerator",
        "pressure-cooker", "steamer", "juicer", "soy-milk-maker",
        "drinking-fountain", "tea-bar-machine", "ice-maker",
    ),
    "12_media_hub": (
        "speaker", "television", "projector", "stb", "remote-controller",
        "gateway", "router", "repeater", "mesh-gateway", "ir-remote",
        "hub", "bridge",
    ),
    "13_health_pet_home": (
        "toothbrush", "shaver", "hair-dryer", "massager", "scale",
        "body-fat-scale", "pillow", "bed", "mattress", "sofa", "desk",
        "chair", "treadmill", "walking-pad", "bike", "feeder",
        "pet-feeder", "pet-water-dispenser", "litter-box", "aquarium",
        "plant-monitor", "flowerpot", "irrigation",
    ),
}


def assign_shard(device_type: str) -> str:
    dt_l = (device_type or "unknown").lower()
    for shard_id, keywords in SHARD_BUCKETS.items():
        if dt_l in keywords:
            return shard_id
    for shard_id, keywords in SHARD_BUCKETS.items():
        if any(k in dt_l for k in keywords):
            return shard_id
    return "14_misc_other"


def _http_get_json(url: str, timeout: float = 20.0) -> Any:
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "elvin-li-miot-catalog/1.0 (+https://github.com/elvin-li/miot-catalog)"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def fetch_live_instances(timeout: float = 25.0) -> tuple[dict[str, dict[str, Any]], str | None]:
    """Fetch released instances from miot-spec.org, picking highest version per model."""
    try:
        doc = _http_get_json(MIOT_INSTANCES_URL, timeout=timeout)
    except Exception as exc:
        return {}, str(exc)
    items = doc.get("instances") if isinstance(doc, dict) else None
    if not isinstance(items, list):
        return {}, "unexpected instances payload"

    best: dict[str, tuple[int, str, str]] = {}
    for it in items:
        if not isinstance(it, dict):
            continue
        model = str(it.get("model") or "").strip()
        urn = str(it.get("type") or "").strip()
        if not model or not urn.startswith("urn:"):
            continue
        ver = int(it.get("version") or 0)
        ts = str(it.get("ts") or "")
        prev = best.get(model)
        if prev is None or ver > prev[0]:
            best[model] = (ver, urn, ts)

    out = {
        m: {"urn": u, "version": v, "ts": ts}
        for m, (v, u, ts) in best.items()
    }
    return out, None


def _summarize_instance_spec(doc: dict[str, Any]) -> dict[str, Any]:
    services_out = []
    for svc in doc.get("services") or []:
        if not isinstance(svc, dict):
            continue
        siid = svc.get("iid")
        stype = str(svc.get("type") or "")
        sname = stype.split(":")[3] if stype.count(":") >= 3 else stype
        props_out = []
        for p in svc.get("properties") or []:
            if not isinstance(p, dict):
                continue
            ptype = str(p.get("type") or "")
            pname = ptype.split(":")[3] if ptype.count(":") >= 3 else ptype
            props_out.append({
                "iid": p.get("iid"),
                "name": pname,
                "format": p.get("format"),
                "access": p.get("access") or [],
                "unit": p.get("unit"),
                "value_range": p.get("value-range"),
                "value_list": p.get("value-list"),
                "desc": p.get("description"),
            })
        actions_out = [
            {
                "iid": a.get("iid"),
                "name": str(a.get("type") or "").split(":")[3] if str(a.get("type") or "").count(":") >= 3 else a.get("type"),
                "in": a.get("in") or [],
                "out": a.get("out") or [],
                "desc": a.get("description"),
            }
            for a in (svc.get("actions") or [])
            if isinstance(a, dict)
        ]
        events_out = [
            {
                "iid": e.get("iid"),
                "name": str(e.get("type") or "").split(":")[3] if str(e.get("type") or "").count(":") >= 3 else e.get("type"),
                "desc": e.get("description"),
            }
            for e in (svc.get("events") or [])
            if isinstance(e, dict)
        ]
        services_out.append({
            "iid": siid,
            "name": sname,
            "desc": svc.get("description"),
            "properties": props_out,
            "actions": actions_out,
            "events": events_out,
        })
    return {
        "type": doc.get("type"),
        "description": doc.get("description"),
        "services": services_out,
    }


def fetch_sample_specs(
    repo_root: Path,
    sample_urns_by_dt: dict[str, list[str]],
    max_fetch: int = 120,
) -> dict[str, dict[str, Any]]:
    cache_dir = repo_root / "catalog" / "sample_specs_cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    results: dict[str, dict[str, Any]] = {}
    to_fetch: list[tuple[str, str, Path]] = []

    for dt_name, urns in sorted(sample_urns_by_dt.items()):
        safe = dt_name.replace("/", "_")
        cache_file = cache_dir / f"{safe}.json"
        if cache_file.exists():
            try:
                results[dt_name] = json.loads(cache_file.read_text(encoding="utf-8"))
                continue
            except Exception:
                pass
        if urns and len(to_fetch) < max_fetch:
            to_fetch.append((dt_name, urns[0], cache_file))

    def _worker(item: tuple[str, str, Path]) -> tuple[str, dict[str, Any] | None, Path]:
        dt_name, urn, cpath = item
        url = f"{MIOT_INSTANCE_URL}?type={urllib.parse.quote(urn, safe=':._-')}"
        try:
            doc = _http_get_json(url, timeout=12.0)
            if isinstance(doc, dict) and doc.get("services"):
                return dt_name, _summarize_instance_spec(doc), cpath
        except Exception:
            pass
        return dt_name, None, cpath

    if to_fetch:
        with concurrent.futures.ThreadPoolExecutor(max_workers=12) as pool:
            for dt_name, summary, cpath in pool.map(_worker, to_fetch):
                if summary is not None:
                    cpath.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                    results[dt_name] = summary
    return results


def sync_all(repo_root: Path, offline: bool = False, max_spec_fetch: int = 120) -> dict[str, Any]:
    merged = merge_local_sources(repo_root)
    models_urn: dict[str, str] = dict(merged["models_urn"])
    ble_set = set(merged["ble_mesh_models"])
    product_names = merged["product_names"]
    miio2miot = merged["miio2miot"]
    spec_patches = merged["spec_patches"]
    vendor_customizes = merged["vendor_customizes"]
    xg3_devices = merged["xg3_devices"]
    community_overrides = merged["community_overrides"]

    live_err: str | None = None
    live_count = 0
    added_from_live = 0
    updated_from_live = 0
    if not offline:
        live_map, live_err = fetch_live_instances()
        live_count = len(live_map)
        for model, info in live_map.items():
            urn = info["urn"]
            if model in community_overrides and community_overrides[model].get("urn"):
                continue
            if model not in models_urn:
                models_urn[model] = urn
                added_from_live += 1
            else:
                _, _, old_ver = parse_urn_parts(models_urn[model])
                _, _, new_ver = parse_urn_parts(urn)
                if new_ver > old_ver and models_urn[model] != urn:
                    models_urn[model] = urn
                    updated_from_live += 1

    # Build unified models_index.json & device_types_summary.json
    models_index: dict[str, dict[str, Any]] = {}
    by_dt: dict[str, list[str]] = defaultdict(list)
    sample_urns_by_dt: dict[str, list[str]] = defaultdict(list)
    vendors_by_dt: dict[str, set[str]] = defaultdict(set)

    cust_models = vendor_customizes.get("models") or {}
    cust_models_lower = {str(k).lower() for k in cust_models}
    miio_lower = {str(k).lower() for k in miio2miot}

    for model in sorted(models_urn):
        urn = models_urn[model]
        dt_name, _slug, ver = parse_urn_parts(urn)
        vendor = model.split(".", 1)[0] if "." in model else "unknown"
        names = product_names.get(model) or {}
        m_low = model.lower()
        entry: dict[str, Any] = {
            "urn": urn,
            "dt": dt_name,
            "v": ver,
            "vendor": vendor,
            "shard": assign_shard(dt_name),
        }
        if names.get("zh"):
            entry["zh"] = names["zh"]
        if names.get("en"):
            entry["en"] = names["en"]
        flags: list[str] = []
        if model in ble_set:
            flags.append("ble_mesh")
        if m_low in miio_lower:
            flags.append("miio2miot")
        if m_low in cust_models_lower:
            flags.append("customizes")
        if urn in spec_patches or ":".join(urn.split(":")[:6]) in spec_patches:
            flags.append("patch")
        if model in xg3_devices:
            flags.append("xg3")
        if model in community_overrides:
            flags.append("override")
        if flags:
            entry["flags"] = flags

        models_index[model] = entry
        by_dt[dt_name].append(model)
        vendors_by_dt[dt_name].add(vendor)
        if len(sample_urns_by_dt[dt_name]) < 3 and urn not in sample_urns_by_dt[dt_name]:
            sample_urns_by_dt[dt_name].append(urn)

    sample_specs = {} if offline else fetch_sample_specs(repo_root, sample_urns_by_dt, max_fetch=max_spec_fetch)

    dt_summary: dict[str, Any] = {}
    shard_dt_groups: dict[str, dict[str, Any]] = defaultdict(dict)
    shard_specs: dict[str, dict[str, Any]] = defaultdict(dict)

    for dt_name in sorted(by_dt):
        m_list = by_dt[dt_name]
        shard_id = assign_shard(dt_name)
        sample_cust = {}
        for sm in m_list[:30]:
            for k, v in cust_models.items():
                if "*" not in k and k.lower() == sm.lower():
                    sample_cust[sm] = v
                    break
            if len(sample_cust) >= 5:
                break
        info = {
            "device_type": dt_name,
            "shard": shard_id,
            "model_count": len(m_list),
            "top_vendors": sorted(vendors_by_dt[dt_name])[:15],
            "sample_models": m_list[:10],
            "sample_urns": sample_urns_by_dt[dt_name],
            "sample_customizes": sample_cust,
        }
        dt_summary[dt_name] = info
        shard_dt_groups[shard_id][dt_name] = info
        if dt_name in sample_specs:
            shard_specs[shard_id][dt_name] = sample_specs[dt_name]

    cat_dir = repo_root / "catalog"
    now_iso = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    sync_meta = {
        "synced_at": now_iso,
        "total_models": len(models_index),
        "total_device_types": len(dt_summary),
        "live_miot_instances": live_count,
        "added_from_live": added_from_live,
        "updated_from_live": updated_from_live,
        "live_sync_error": live_err,
        "ble_mesh_models": len(ble_set),
        "miio2miot_models": len(miio2miot),
        "spec_patches": len(spec_patches),
        "community_overrides": len(community_overrides),
        "sample_specs_cached": len(sample_specs),
    }

    (cat_dir / "models_index.json").write_text(json.dumps(models_index, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8")
    (cat_dir / "device_types_summary.json").write_text(json.dumps(dt_summary, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    (cat_dir / "sync_meta.json").write_text(json.dumps(sync_meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    shards_in_dir = cat_dir / "shards_input"
    specs_dir = cat_dir / "sample_specs"
    shards_in_dir.mkdir(parents=True, exist_ok=True)
    specs_dir.mkdir(parents=True, exist_ok=True)
    for old_f in list(shards_in_dir.glob("*.json")) + list(specs_dir.glob("*.json")):
        old_f.unlink()

    final_shards: list[tuple[str, dict[str, Any], dict[str, Any]]] = []
    for shard_id in sorted(shard_dt_groups):
        dt_map = shard_dt_groups[shard_id]
        sp_map = shard_specs.get(shard_id, {})
        dt_keys = sorted(dt_map)
        if len(dt_keys) <= 20:
            final_shards.append((shard_id, dt_map, sp_map))
        else:
            chunk_size = 18
            for idx in range(0, len(dt_keys), chunk_size):
                sub_keys = dt_keys[idx : idx + chunk_size]
                sub_id = f"{shard_id}_{chr(97 + idx // chunk_size)}"
                final_shards.append((
                    sub_id,
                    {k: dt_map[k] for k in sub_keys},
                    {k: sp_map[k] for k in sub_keys if k in sp_map},
                ))

    for shard_id, dt_map, sp_map in final_shards:
        (shards_in_dir / f"{shard_id}.json").write_text(
            json.dumps(
                {"shard_id": shard_id, "device_types": dt_map},
                ensure_ascii=False,
                indent=2,
            ) + "\n",
            encoding="utf-8",
        )
        (specs_dir / f"{shard_id}.json").write_text(
            json.dumps(sp_map, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    return sync_meta


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo-root", default=str(Path(__file__).resolve().parent.parent))
    ap.add_argument("--offline", action="store_true")
    ap.add_argument("--max-spec-fetch", type=int, default=140)
    args = ap.parse_args()
    meta = sync_all(Path(args.repo_root), offline=args.offline, max_spec_fetch=args.max_spec_fetch)
    print(json.dumps(meta, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
