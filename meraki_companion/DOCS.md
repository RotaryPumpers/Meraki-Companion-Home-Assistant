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
The grind is set by hand. After verification the Record card says **On the machine**.
A changed machine setting or another applied recipe brings back **Put on machine**.

If it stops halfway, the App says what was set. **Ask the machine** only asks what happened.
Look at the machine, then press **I checked the machine** before you try again.

## Machine software

**Check for updates** shows the installed version. An update that does not pass the machine's own
checks is undone by the machine. **Remove Companion from the machine** puts stock startup back.
Your shots, recipes and Care stay in the App.

## Set up your Meraki

For a stock US 120 V machine with display version 1.1.1-70 and controller version 5.1.4. The App
saves a backup of the stock startup, checks that the machine is idle, then installs. If a step
does not check out before Companion starts, stock startup is put back and nothing is retried.
The exact Build 145 installer, machine package and service-return utility are bundled and
SHA-256 pinned. Setup needs no internet. Ten idle samples must agree on controller V5.1.4,
factory 120 V and 60 Hz; all voltage readings must fall in 85–135 V. The warning is the
same as the phone and Install remains off until its risk box is ticked.

The verified startup backup is `/data/shots/stock-startup-backup.sh`. Private full removal
backups are in `/data/shots/machine-recovery/`. These are App data, retained through
updates and restarts; include the App in Home Assistant backups and keep them private.
Do not uninstall the App or delete its data if you need the backups.

Removal uses the same pinned service-return tool as Build 145. It saves and verifies a
private recovery backup, selects stock startup, waits for your first manual restart,
removes only verified inactive files, waits for your second manual restart, then checks
stock. No power or serial commands are used. Leave the keep-recovery option on for an
easy reinstall, or choose complete machine cleanup. Progress is stored privately in
`/data/shots/removal-progress.json`; reopen Remove Companion to resume after a restart
or a lost connection. It will not skip either boot check or repeat an install.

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

## When removal stops (0.6.4)

The dashboard shows the service-return stop reason or the receiver's transfer
failure and byte counts. The App log now includes redacted tool answers and
receiver details for failed setup, update and removal. Never share unreviewed
private logs or backups. No new attempt deletes an older recovery backup;
verified saved progress resumes, while an invalid receipt stops safely.


### Removal backup port in 0.6.5

The private backup receiver now has its own network port, **8096**. Keep setup-file
port **8097** enabled as before. After updating the local App, check Configuration
→ Network if either port is disabled. Removal reports a clear message before
staging if its backup port is unavailable. Keep the existing App data and recovery
files when updating. Do not uninstall the App as part of this repair.
