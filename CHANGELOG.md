# Changelog

Versions use calendar versioning `YEAR.MONTH.PATCH` (for example `2026.12.0`,
then `2026.12.1` for later fixes in the same month).

## [2026.12.1] - 2026-12-19

### Changed

- The consumption statistic is named in the Home Assistant language (Spanish:
  "Consumo de agua …", Catalan and English also supported). Existing statistics
  are renamed on the next update; history is kept.

### Security

- Test environment: Pillow forced to 13.0.0+ (advisories in the version pinned by
  the Home Assistant test package). Nothing shipped to users changes.

## [2026.12.0] - 2026-12-19

### Added

- First version of the rewritten integration, based on `aguasgo-py`.
- Config flow with e-mailed verification code, reauthentication and reconfiguration.
- Hourly water consumption imported as long-term statistics for the Energy
  dashboard, including the full available history on first setup.
- Meter reading, latest published reading and continuous night consumption entities.
- Diagnostics without personal data, English and Spanish translations, brand icons.
- README: session lifetime, shutdowns longer than ~10 minutes and reauthentication.
