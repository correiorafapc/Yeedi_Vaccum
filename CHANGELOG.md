# Changelog

## [1.2.2]

### Added
- **Account type choice.** Select Yeedi or Ecovacs when adding the integration.
- A log warning when the account has no supported vacuum.
- Automated tests, based on the tests by KennebecRiver66 in pull request #1.
- `loggers` in `manifest.json`, so debug logging can be turned on from the
  integration page.

### Fixed
- **Vacuums linked to an Ecovacs account stopped being found** in 1.2.0 and 1.2.1,
  which could only log in to Yeedi accounts. Setups made with 1.0.0 now stay on
  Ecovacs when they update. If you already updated to 1.2.0 or 1.2.1 and lost the
  vacuum, remove the integration entry and add it again with **Ecovacs**.

## [1.2.1]

### Fixed
- **Empty verification and re-login screens.** `translations/en.json` was missing
  the text for the email verification code, re-authentication and invalid code
  messages.
- **Required libraries are declared again** in `manifest.json`: `py-sucks` and
  `deebot-client` 18.6.0 or newer, below 19. The list was empty, so the
  integration only worked where Home Assistant already had them installed. The
  range accepts the version Home Assistant ships, so it does not force another one.

### Changed
- The minimum Home Assistant version is now **2026.10.0**, the first release with a
  `deebot-client` that supports device verification.
- Checked against `deebot-client` 18.9.0 and Home Assistant 2026.12.4.
- Install steps now cover the Home Assistant Marketplace.
- Removed compiled `__pycache__` files from the repository.

## [1.2.0]

### Added
- **Yeedi account login** (`yeedi_auth.py`). Logs in to Yeedi's own account
  service. The Ecovacs login could succeed but find no vacuums.
- **Email device verification** and **re-authentication**.
- **Reconnect watchdog.** Reconnects when the robot becomes unavailable.
- **Battery charging** binary sensor.

### Changed
- The client device ID is saved in the config entry instead of being generated on
  every start, so the device does not have to be verified again.
- `DeviceInfo` is built once, because item assignment on it is deprecated.
- MQTT disconnects more cleanly when Home Assistant stops, to avoid stale sessions.

### Fixed
- The vacuum no longer gets stuck on *Error* while docked when the robot reports an
  `alert` trigger with an idle state.
- The map image no longer raises an error before the robot has sent map data.
- Less log noise from known Yeedi protocol differences.

## [1.0.0]

- Initial release.
