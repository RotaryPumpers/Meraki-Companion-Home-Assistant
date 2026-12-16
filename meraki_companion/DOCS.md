# Meraki Companion

## First start

1. In Configuration set your time zone, for example `America/New_York`.
2. Save, start the App and choose Open Web UI.
3. In Settings press **Find it for me**, then **Pair with this machine**. Disconnect Companion
   on your phone first. The phone stays paired.

You can also use a screenshot of the code the Mac setup shows for Pair phone.

## Putting a recipe on the machine

Leave the machine idle on its Home screen and press **Put on machine**. Temperature, yield, dose
and, if the recipe says so, pre-infusion are set one at a time. Each is checked before the next.
It takes whole °C from 85 to 96, whole grams of yield from 10 to 99, and 1.0 to 30.9 g of dose.
The grind is set by hand.

If it stops halfway, the App says what was set. **Ask the machine** only asks what happened.
Look at the machine, then press **I checked the machine** before you try again.

## Machine software

**Check for updates** shows the installed version. An update that does not pass the machine's own
checks is undone by the machine. **Remove Companion from the machine** puts stock startup back.
Your shots, recipes and Care stay in the App.

## Set up your Meraki

For a stock US 110 V machine with display version 1.1.1-70 and controller version 5.1.4. The App
saves a backup of the stock startup, checks that the machine is idle, then installs. If a step
does not check out before Companion starts, stock startup is put back and nothing is retried.
Port 8097 must be on in the App's Configuration, which it is unless you changed it.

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
