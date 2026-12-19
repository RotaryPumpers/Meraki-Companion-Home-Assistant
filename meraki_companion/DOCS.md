# Meraki Companion

See your Meraki live on a tablet, save every shot, keep recipes and look after the machine
in Care. Independent community software, not made by or connected with the manufacturer.
iPhone and iPad owners use it through Home Assistant; Android owners can also use Companion.

## Browser requirement

Viewing the dashboard needs iOS or iPadOS 15.4 or newer (Safari 15.4+), or a current Chrome, Edge or Firefox. Tested on an iPhone 6s with iOS 15.8.

## Install and first start

Home Assistant OS is required. First machine setup supports a stock **US 120 V Meraki**
with **display 1.1.1-70** and **controller 5.1.4**, on the same home network.

1. In Home Assistant's App store → menu → Repositories, add
   `https://github.com/RotaryPumpers/Meraki-Companion-Home-Assistant`.
2. Install **Meraki Companion**. The first build can take several minutes.
3. In Configuration set your time zone. Keep network ports **8096 and 8097** enabled
   for Set up and Remove. Save, start the App and choose **Open Web UI**.
4. Open **Settings**. For a stock machine choose **Set up your Meraki**. Read and accept
   **Before you install**. The App checks the machine, saves a backup, installs Companion
   on the machine and pairs Home Assistant automatically. No phone or computer is needed
   for machine setup once Home Assistant is running.
5. If Companion is already installed on the machine, choose **Find it for me**, then
   **Pair with this machine**. Disconnect recording on the phone first. Your phone stays paired.

[Watch Set up from Home Assistant](https://github.com/RotaryPumpers/Meraki-Companion-Home-Assistant/blob/main/docs/media/HA-Set-up-from-Home-Assistant.mp4)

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
Never share private pairing files, tokens, machine identity or recovery backups.

## Putting a recipe on the machine

Leave the machine idle on its Home screen and press **Put on machine**. Temperature, yield, dose
and, if the recipe says so, pre-infusion are set one at a time. Each is checked before the next.
It takes whole °C from 85 to 96, whole grams of yield from 10 to 99, and 1.0 to 30.9 g of dose.
The grind is set by hand. After verification the Record card says **On the machine**.
A changed machine setting or another applied recipe brings back **Put on machine**.

If it stops halfway, the App says what was set. **Ask the machine** only asks what happened.
Look at the machine, then press **I checked the machine** before you try again.

## Machine software and removal

**Check for updates** shows the installed version. An update that does not pass the machine's
own checks is undone by the machine. In the same Settings page, **Remove Companion from the machine**
returns the machine to stock. [Watch removal](https://github.com/RotaryPumpers/Meraki-Companion-Home-Assistant/blob/main/docs/media/HA-Remove-from-Home-Assistant.mp4).

Removal saves and verifies a private recovery backup first, restores stock startup, waits
for your first manual machine restart, removes verified inactive files, waits for your
second manual restart and checks stock. Your shots, recipes and Care stay in the App.
Leave recovery on the machine for an easier reinstall, or choose complete machine cleanup.
Progress is kept privately; reopen Remove Companion to resume after an interrupted connection.
No power or serial commands are used. Keep ports **8096 and 8097** enabled in Configuration.

The verified startup backup is `/data/shots/stock-startup-backup.sh`. Full removal backups
are in `/data/shots/machine-recovery/`, with progress in `/data/shots/removal-progress.json`.
App updates and restarts keep these files. Include the App in Home Assistant backups and
keep those backups private. Do not uninstall the App or delete its data while you need them.

## Recording

The machine talks to one listener at a time, so disconnect Companion on your phone first.

- **Start recording** listens for one shot, then lets the phone connect again. Start it
  before you grind or brew. It gives up after 10 minutes without a brew.
- **Stay connected** keeps listening, also after a restart. It records every shot, the
  warm-up, flushes, steam and hot water. Turn it off before you use your phone.

"Machine busy" means something else is connected, or the pairing is no longer valid.

## Your data

Shots, recipes, photos, Care and pairing stay in this App's own storage and are part of
Home Assistant backups. Keep those backups private. The exported backup leaves out the
pairing and the machine's identity.

A recording that was cut off is kept in `incomplete/` and is not counted as a shot.
If a saved file is damaged, the App stops instead of replacing it with an empty one.
Restore a backup in that case.

## Advanced

`machine_address` and `pairing_json` in Configuration can be filled in by hand instead.
Filled-in values win, and pairing from the dashboard is then turned off.

## When removal stops

The dashboard shows the stop reason or the receiver's transfer failure and byte counts.
The App log includes redacted tool answers for failed setup, update and removal. Never share
unreviewed private logs or backups. A new attempt keeps older recovery backups; verified
progress resumes, while an invalid receipt stops safely.
