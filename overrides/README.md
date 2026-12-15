# Community Device Overrides (`overrides/`)

Welcome! If a Xiaomi / MIoT device is missing, has wrong HomeKit/Gemini Home/Home Assistant/XiaoAI parameter mappings, or needs property quirks (e.g. inverted curtain direction, Kelvin vs 1–100 color temp scale, child-lock/indicator demotion), submit a PR adding a single JSON file:

```text
overrides/<vendor>/<model>.json
```

Example: `overrides/yeelink/yeelink.light.ceiling22.json`

Every PR is automatically validated against `schemas/device_override.schema.json` and compiled into the `UHCB` binary & 256 O(1) shards.
