# `elvin-li/miot-catalog`

Full-scale, community-extensible **MIoT Device Catalog** with ultra-fast binary & static O(1) lookup indexes and audited multi-ecosystem adaptation profiles.

## Features

- **Full MIoT Coverage**: Synchronized daily with `miot-spec.org` (`15,288+` released models across `178` device types), merged with BLE/Mesh `0xFE95`/`0x038F` templates (`4,498+` models), `miio2miot` rules, `spec_patches`, and community overrides.
- **4-Ecosystem Audited Adaptation Profiles** (Hydrogen Swarm audited across all 178 categories):
  - **Apple HomeKit**: HAP primary services & characteristics, 150-accessory bridge budget tiers, auxiliary switch demotion (`child-lock`, `indicator-light`, `buzzer`), Mired (`140..500`) & step scaling, Siri short aliases.
  - **Google Home / Gemini for Home**: `action.devices.types.*` + `traits.*`, 2FA `challenge_hint` (`pinNeeded` / `ackNeeded` / `none`), multi-gang & room disambiguation, bilingual mode synonyms.
  - **Home Assistant `2026.9+` & Matter**: Native platforms, `device_class`, `state_class`, `entity_category`, `translation_key`, Matter device type hex IDs, polling & unreadable-property hints.
  - **XiaoAI / UniHome AI Voice**: Spoken ZH/EN aliases, quick intents, and high-risk confirmation flags.
- **Dual Ultra-Fast Lookup Indexes**:
  1. **`dist/v1/miot_catalog.uhcb`**: Sorted, Block-64 front-coded raw-deflate `UHCB` v2 binary archive (`smarthome-core::catalog-engine` compatible, ~444 KB) with 257-bucket 1st-byte index and microsecond lookup.
  2. **`dist/v1/profiles.json` + `dist/v1/shards/{00..ff}.json` (`.gz` included)**: Centralized adaptation profiles (~68 KB gzipped) + 256 deterministic SHA-256 prefix compact v2 shards (`sha256(model.lower()).hexdigest()[:2]`). Any Home Assistant / UniHome / ESPHome-Mesh client resolves an unknown model in **1 static O(1) HTTP GET** (~4.9 KB median JSON / ~1.6 KB gzipped):
     `https://raw.githubusercontent.com/elvin-li/miot-catalog/main/dist/v1/shards/<bucket>.json`
     (or `https://cdn.jsdelivr.net/gh/elvin-li/miot-catalog@main/dist/v1/shards/<bucket>.json`).
- **Community PRs Welcome**: Add or tune any device via `overrides/<vendor>/<model>.json` — see [CONTRIBUTING.md](CONTRIBUTING.md).
