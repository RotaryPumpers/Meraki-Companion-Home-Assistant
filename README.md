# Meraki Companion for Home Assistant

[![A real shot in Meraki Companion for Home Assistant](docs/media/live-shot-0.6.2.gif)](docs/media/live-shot-0.6.2-60fps.mp4)

Your Meraki live on a tablet, every shot saved, recipes and Care—all inside Home Assistant.

[Watch the live-shot video](docs/media/live-shot-0.6.2-60fps.mp4) · [Download information for 0.6.6 (beta)](https://github.com/RotaryPumpers/Meraki-Companion-Home-Assistant/releases/tag/v0.6.6)

Independent community software. It is not made by, approved by or connected with the manufacturer.
Works for iPhone and iPad owners through Home Assistant. Android owners can also use the
[Companion app](https://github.com/RotaryPumpers/Meraki-Companion).

The hero clip is Jeff's real shot, published with permission. Slow sections are sped up;
the on-screen label shows the playback speed. Setup and removal videos also show the owner-tested workflow.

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

## Requirements

Viewing the dashboard needs iOS or iPadOS 15.4 or newer (Safari 15.4+), or a current Chrome, Edge or Firefox. Tested on an iPhone 6s with iOS 15.8.

- **Home Assistant OS**, on a 64-bit ARM or Intel/AMD system.
- A **stock US 120 V Meraki**, with **display 1.1.1-70** and **controller 5.1.4** for first setup.
- Home Assistant, your tablet or phone, and the Meraki on the same trusted home network.

Read [Before you install](#before-you-install). A failed installation can leave the machine
unusable until it is repaired. Recovery is not guaranteed.

## Install

1. In Home Assistant's **App store**, open the menu → **Repositories** and add:

   `https://github.com/RotaryPumpers/Meraki-Companion-Home-Assistant`

   [Open Add repository in Home Assistant](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2FRotaryPumpers%2FMeraki-Companion-Home-Assistant)
2. Install **Meraki Companion**. The first build can take several minutes.
3. In the App's **Configuration**, set your time zone. Keep network ports **8096 and 8097**
   enabled for **Set up** and **Remove**. Save, start the App and choose **Open Web UI**.
4. Open **Settings**. For a stock machine, choose **Set up your Meraki**. The App checks
   compatibility, shows **Before you install**, saves the startup backup, installs Companion
   on the machine and pairs Home Assistant automatically. **No phone or computer is needed
   for machine setup once Home Assistant is running.**
5. If Companion is already on the machine, choose **Find it for me**, then **Pair with this machine**.
   The Android phone stays paired too.

[Watch Set up from Home Assistant](https://github.com/RotaryPumpers/Meraki-Companion-Home-Assistant/blob/main/docs/media/HA-Set-up-from-Home-Assistant.mp4)

### Remove Companion from the machine

In the same **Settings** page, choose **Remove Companion from the machine**.
It saves a verified private recovery backup, restores stock startup, asks for two manual
machine restarts and checks that the machine is back to stock. Your Home Assistant shots,
recipes and backups stay in the App. [Watch removal](https://github.com/RotaryPumpers/Meraki-Companion-Home-Assistant/blob/main/docs/media/HA-Remove-from-Home-Assistant.mp4).

### One device records at a time

**Start recording** listens for one shot and then lets go. **Stay connected** keeps listening
and records each shot. Turn off **Stay connected** in Home Assistant before using Companion
on the phone; disconnect the phone before recording in Home Assistant.

To bring in the phone's data: in Companion open **gear → Backup & restore → Back up everything**,
then choose that file in the Home Assistant App's **Settings**.

## Before you install

Companion is independent community software. It is not made, approved or supported by MerakiTech.

Installing changes how your machine's display starts. It does not change the controller firmware.

• Something can go wrong. The display may not start, and in the worst case the machine may not work until it is repaired ("bricked").
• It may affect your warranty or service from the seller or manufacturer.
• It is only for a US 120 V machine with display 1.1.1-70 and controller 5.1.4. Setup checks this and stops on any other machine.
• Keep the machine on and idle, and keep Companion open, until setup finishes.

A backup of the original startup is saved before anything changes, and Remove Companion puts it back. Recovery is not guaranteed.

You install at your own risk.

**Your pairing code is a key to your machine. Never post it or a screenshot of it.**
Keep pairing files, tokens, private backups and machine identity out of issues and shared media.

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


Setup and removal match the tested Companion phone Beta 6.0, Build 145. See the
[setup parity notes](docs/build145-parity.md) and [0.6.5 removal validation](docs/removal-0.6.5.md).
The voltage compatibility window is a controller boot-check range, not a mains calibration.
All simulator machines and readings are invented. Never run tests against a real machine.
