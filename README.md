# Meraki Companion for Home Assistant

See your Meraki espresso machine live on a tablet, keep every shot, and look
after the machine, all inside Home Assistant on your own network.

This is independent community software. It is not made by, approved by or
connected with the machine's manufacturer.

![Live view while a shot pours](docs/live-view.png)

## What you get

- **Record.** Two rings around the cup: copper is weight toward your yield, green is time, and
  the pale part is your recipe's time window. Warm-up, grinding and brewing all follow the
  machine live.
- **Shots.** Every shot is saved with its curve, weighed dose, recipe and beans. See how it did
  against your window, watch the pour again, note the taste, or compare it with your favourite.
- **Recipes.** Your bag photo next to the recipe and bean details. One button puts the
  temperature, yield, dose and pre-infusion on the machine.
- **Machine software.** Pair with one button, set up Companion on a stock machine, update
  it, or remove it again.
- **Care.** Warm-up graph, backflush and descale logs, water, steam, hot water,
  flushes and totals.
- **Import and export.** Bring in a full backup from Companion on your phone.
  Backups made here open on the phone too.
- **Automations.** The optional integration adds sensors and a "shot saved" event.

Recording only reads the machine. It changes something on the machine only when you press a
button that says so, and it never grinds or starts a brew.

| Recipes | Care |
| --- | --- |
| ![Recipes](docs/recipes.png) | ![Care](docs/care.png) |

Pictures show made-up data.

## Before you start

- Home Assistant OS on a 64-bit ARM or Intel/AMD system.
- A Meraki with [Meraki Companion](https://github.com/RotaryPumpers/Meraki-Companion) on it
  (display version 1.1.1-69 or 1.1.1-70), or a stock US 120 V machine with display 1.1.1-70
  and controller version 5.1.4, which you can set up from here.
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
4. Choose Open Web UI. In Settings, press **Find it for me**, then **Pair with this machine**.
   Your phone stays paired. If the machine is still stock, use **Set up your Meraki** below it.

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

## Match Home Assistant to it (optional)

`themes/meraki_companion.yaml` gives all of Home Assistant the same sage, white and copper look.
Copy it into the `themes` folder of your Home Assistant configuration, run the action
**Home Assistant Frontend: Reload themes**, then pick Meraki Companion in your profile.

## Good to know

- Care fills in steam, hot water, flushes, backflushes and the warm-up graph only while
  this App is listening. Turn on Stay connected before you switch the machine on to
  catch a warm-up.
- **Use for next shot** only labels your next shot. **Put on machine** sets the machine too.
  The machine takes whole °C from 85 to 96, whole grams of yield, and dose in steps of 0.1 g.
  The grind is always set by hand.
- If an answer from the machine gets lost, nothing is sent again. You are asked to check the
  machine first.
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

## Private 0.6.3 setup parity

Setup, update confirmation and resumable removal follow the approved phone Beta 6.0
Build 145 source. Only its three pinned files are bundled; no Build 146 content is used.
See [App instructions](meraki_companion/DOCS.md) and the bundled SHA256.json manifest.
The 85–135 V compatibility window is the approved Build 145 source's check, not a
mains calibration. Setup does not change controller firmware.

Run synthetic parity cases with `pytest -q -s tests/app/test_build145.py`.
All simulator machines and readings are invented. Do not run tests against a real machine.
