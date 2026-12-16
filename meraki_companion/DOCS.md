# Meraki Companion

Set up [Meraki Companion](https://github.com/RotaryPumpers/Meraki-Companion) on your
machine first. This App installs nothing on the machine and only reads from it.

## First start

1. In Configuration set your time zone, for example `America/New_York`.
2. Save, start the App and choose Open Web UI.
3. In Settings, pick a screenshot of the code your Mac setup shows for Pair phone. It
   holds the pairing and the machine's address. It is read in your browser and the
   picture is not kept. Delete the screenshot afterwards.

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
