# Meraki Companion for Home Assistant

See your Meraki espresso machine live on a tablet, keep every shot, and look
after the machine, all inside Home Assistant on your own network.

This is independent community software. It is not made by, approved by or
connected with the machine's manufacturer.

![Live view while a shot pours](docs/live-view.png)

## What you get

- **Live view.** Watch the dose fill while grinding and the cup fill while
  brewing, with a ring that closes on your target. Cup weight and flow beside it.
- **Shots.** Every shot is saved with its curve, weighed dose, recipe and beans.
  Add notes, a rating or a favourite, compare two shots, or share a picture.
- **Recipes.** Your bag photo next to the recipe and bean details.
- **Care.** Warm-up graph, backflush and descale logs, water, steam, hot water,
  flushes and totals.
- **Import and export.** Bring in a full backup from Companion on your phone.
  Backups made here open on the phone too.
- **Automations.** The optional integration adds sensors and a "shot saved" event.

It only reads the machine. It never changes settings, starts a brew or grinds.

| Recipes | Care |
| --- | --- |
| ![Recipes](docs/recipes.png) | ![Care](docs/care.png) |

Pictures show made-up data.

## Before you start

- Home Assistant OS on a 64-bit ARM or Intel/AMD system.
- [Meraki Companion](https://github.com/RotaryPumpers/Meraki-Companion) already
  set up on your machine, with display version 1.1.1-69 or 1.1.1-70. Its Mac setup
  shows the pairing code you need. This project installs nothing on the machine.
- Home Assistant and the machine on the same home network.

**One connection at a time.** The machine talks to one listener, so your phone and
Home Assistant take turns. Start recording listens for one shot and lets go again.
Stay connected keeps listening until you turn it off, and your phone can't connect
during that time.

## Install the App

1. In Home Assistant open Settings, Apps, Install app. In the menu, choose
   Repositories and add `https://github.com/RotaryPumpers/Meraki-Companion-Home-Assistant`
2. Install **Meraki Companion**. The first install builds on your system and can take
   several minutes.
3. In Configuration set your time zone, for example `America/New_York`. Save and start.
4. Choose Open Web UI. In Settings, pick a screenshot of the code your Mac setup shows
   for **Pair phone**. Delete the screenshot afterwards. That code is a key to your
   machine, so never share it.

To bring in your phone's data: in Companion tap the gear, Backup & restore, Back up
everything. Then choose that file in the App's Settings.

## Add the sensors (optional)

1. In HACS add this same address as a custom repository of type Integration.
2. Download **Meraki Espresso** and restart Home Assistant.
3. In Settings, Devices & services, add Meraki Espresso. Copy the App URL and token
   from the App's Settings page.

You get cup weight, cup flow, brewing, recorder status, shot count, last shot time,
yield and recipe, buttons to start and stop listening, and a Shot saved event.
Live values are unavailable while nothing is listening. Boiler readings are diagnostic
sensors and are off until you turn them on.

## Good to know

- Care fills in steam, hot water, flushes, backflushes and the warm-up graph only while
  this App is listening. Turn on Stay connected before you switch the machine on to
  catch a warm-up.
- Choosing a recipe labels your next shot. It does not set the machine.
- Brew-boiler and group-head temperatures are what the machine reports. They are not
  the temperature of the water in the puck.
- Your data stays in the App and in your Home Assistant backups.

## Help

Questions and reports are welcome on the
[Meraki Companion forum](https://rotarypumpers.com/forums/meraki-companion/) or in
Issues here. Please read [SECURITY.md](SECURITY.md) first: never post a pairing code,
token, serial number, IP or MAC address.

## For developers

    pip install -r tests/app/requirements.txt && pytest tests/app
    pip install -r tests/integration/requirements.txt && pytest tests/integration -o asyncio_mode=auto

`meraki_companion` is the App. `custom_components` is the integration, which talks only
to the App. Tests use a pretend machine (`tests/app/machine.py`) and never a real one.

Licensed under MPL-2.0. See [NOTICE](NOTICE) for where the code comes from.
