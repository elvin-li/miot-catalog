# Contributing to `elvin-li/miot-catalog`

If your local UniHome, ESPHome-Xiaomi-Mesh, or XiaomiHub installation does not recognize a device model or needs parameter adjustments for **Apple HomeKit**, **Google Home / Gemini for Home**, **Home Assistant / Matter**, or **XiaoAI Voice**:

1. Create `overrides/<vendor>/<model>.json` (see `schemas/device_override.schema.json`).
2. Validate locally:
   ```sh
   python3 -m catalog_builder.validate --skip-dist
   python3 -m catalog_builder.compile_index
   pytest -q
   ```
3. Open a Pull Request! CI automatically validates overrides, compiles `dist/v1/miot_catalog.uhcb` and the 256 O(1) shards (`dist/v1/shards/00.json`..`ff.json`), and makes the update immediately fetchable by consumers.
