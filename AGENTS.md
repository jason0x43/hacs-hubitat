# hacs-hubitat

This is a Home Assistant integration for Hubitat hubs that allows Hubitat devices to be controlled through Home Assistant. The integration uses Hubitat's Maker API to communicate with the hub and includes a local event server to receive real-time device updates.


## Developing

- The app uses `uv`. Use `uv` to run all tools
- Project tasks use `poethepoet`; run with `uv run poe <task>`
- Test integration with local Home Assistant: `./home_assistant start`
- Always run code quality checks (`uv run poe check`) after making updates, and fix any issues

## Home Assistant Version Support

- Support Home Assistant releases from about the last year (12 monthly
  releases back from the current one)
- When code needs a newer Home Assistant API, raise the minimum if the new
  minimum is still within that window; otherwise, use a compatibility
  fallback, such as checking with `hasattr` whether the API exists
- Keep the minimum in sync in `pyproject.toml` (`homeassistant>=`), `uv.lock`,
  and `hacs.json` (`homeassistant`)
- When raising the minimum, remove compatibility fallbacks that only exist for
  versions below it

## Device Capability Mapping

- Devices are mapped to HA platforms based on Hubitat capabilities
- Some devices may appear as multiple entities (e.g., a lock with battery sensor)
- Device type detection uses heuristics for ambiguous devices (e.g., switches vs lights)

## Event Server

- Python HTTP server runs alongside Home Assistant
- Automatically configured in Hubitat's Maker API
- Port selection is automatic but can be manually configured

## Live Testing

- Start a local instance with `./home_assistant start` for the latest stable
  release, or pass an explicit version like `./home_assistant start 2026.3.1`.
- Start a remote tunnel with ssh to forward event server messages:
  `ssh -R 0.0.0.0:12345:localhost:12345 hass`
