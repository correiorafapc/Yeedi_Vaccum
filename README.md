
# Yeedi Vacuum Integration
![Version](https://img.shields.io/badge/version-1.2.2-blue)
![Marketplace](https://img.shields.io/badge/Marketplace-Custom-orange)
![License](https://img.shields.io/badge/license-MIT-green)

Custom Home Assistant integration for Yeedi robot vacuums for vacuums linked to a
Yeedi or an Ecovacs account.

## Features

- Start / stop cleaning
- Return to dock
- Vacuum state monitoring
- Fan speed, water level, volume and cleaning settings
- Battery, charging, error, cleaning statistics and consumable sensors
- Map image
- Email device verification and re-authentication
- Automatic reconnect when the robot drops offline

## Supported Devices

- Yeedi Vac Station (mnx7f4)

## Installation

### Home Assistant 2026.11 or newer (Marketplace)

HACS is built into Home Assistant as the **Marketplace** since 2026.11.

1. Go to **Settings → Marketplace** and select **Add from link**.
2. Enter `https://github.com/correiorafapc/Yeedi_Vaccum` and select **Add**.
   Connect your GitHub account if asked; custom repositories require it.
3. Open **Yeedi Vacuum** in the list and select **Install**, check the version,
   then select **Install** again.
4. Restart Home Assistant.

### Home Assistant 2026.10 (HACS)

1. In HACS, open the three-dot menu and select **Custom repositories**.
2. Add this repository's URL with the type **Integration**.
3. Download **Yeedi Vacuum**, then restart Home Assistant.

### Manual
Copy the `custom_components/yeedi` folder into your Home Assistant config directory.

## Configuration

1. Go to Settings → Devices & Services
2. Click "Add Integration"
3. Search for "Yeedi Vacuum"
4. Select the account type your vacuum is linked to (**Yeedi** or **Ecovacs**), then
   enter that account's credentials and country
5. If asked, enter the verification code sent to your email

## Requirements

- Home Assistant **2026.10** or newer. Tested with 2026.12.4.
- `deebot-client` 18.6.0 or newer, below 19 (tested with 18.6.0 and 18.9.0).
  Home Assistant provides or installs it automatically.
- A Yeedi or Ecovacs account with the vacuum added to it

## Important Notes

- Choose the account the vacuum is linked to. If it works in the Yeedi app, that is
  **Yeedi**. If you moved it to an Ecovacs account, choose **Ecovacs**.
- Setups made with 1.0.0 keep using Ecovacs, and setups made with 1.2.0 or 1.2.1
  keep using Yeedi. If you updated from 1.0.0 to 1.2.0 or 1.2.1 and the vacuum
  disappeared, remove the integration entry and add it again with **Ecovacs**.
- The Yeedi login relies on internal parts of `deebot-client`. If a future
  version changes them, the integration stops with an error naming the
  incompatibility instead of logging in to the wrong service.

See [CHANGELOG.md](CHANGELOG.md) for version history.

## Attribution

Based on the Home Assistant core
[Ecovacs integration](https://github.com/home-assistant/core/tree/dev/homeassistant/components/ecovacs)
(Apache License 2.0).

## Disclaimer

This integration is based on Ecovacs cloud APIs and is not officially supported by Yeedi.
