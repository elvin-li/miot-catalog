## Device Adaptation / Override PR Checklist

- **Model**: e.g. `yeelink.light.ceiling22`
- **MIoT Spec URN**: e.g. `urn:miot-spec-v2:device:light:...`
- **Override File**: `overrides/<vendor>/<model>.json`

### Verification
- [ ] File matches `schemas/device_override.schema.json`
- [ ] `python3 -m catalog_builder.validate --skip-dist` passes
- [ ] No private tokens, IPs, MACs, or DIDs included
