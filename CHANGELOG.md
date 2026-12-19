# Changelog

## 0.6.6

- Viewing the dashboard needs iOS or iPadOS 15.4 or newer (Safari 15.4+), or a current Chrome, Edge or Firefox. Tested on an iPhone 6s with iOS 15.8.
- Show one plain update message before loading the dashboard on unsupported browsers.
- Owner verified dashboard, live readings and Care in Safari on iPhone 6s / iOS 15.8.8.

- Restore dashboard loading, Connect, recording and Care on iOS 15 Safari by using AbortController request deadlines instead of AbortSignal.timeout.
- Keep request deadlines active until response parsing finishes and clear timers on success or failure.

## 0.6.5

- Use a dedicated, selected-peer-only encrypted backup listener at exactly /backup, matching Build 145 and the real removal tool.
- Keep the session-scoped setup-file server separate; map backup port 8096 independently.
- Validate the bundled ARM tools with QEMU user mode and an isolated fake machine filesystem.

## 0.6.4

- Read service-return JSON with trailing output and retain the phone’s backup action checks.
- Show receiver failure reasons and exact transfer byte counts; log failures with credentials and addresses removed.
- Match Build 145 backup headers, timeouts, encryption framing and literal tar/manifest rules.
- Retain verified progress for resume and leave orphan backups safely separate.

## 0.6.3

- Match approved phone Beta 6.0 (Build 145) setup, electrical checks, install warning and bundled offline tools.
- Keep verified backups and resumable, boot-gated service-return removal in App data.
- Match update result checks and show the applied recipe as On the machine on Record until settings change.

## 0.6.2

- Keep the copper ring filled when grinding or brewing finishes.
- Freeze the brew clock at pump stop, including final drips and the saved shot.
- Detect first drip from a sustained rise above a stable tare; show a dash and omit the value when unavailable.

## 0.6.1

- Record fills the whole tablet screen in every step.
- The weight and flow graphs are always on Record. Between shots they show your last one.

## 0.6.0

- New look, matching the Companion phone redesign: Record, Shots, Recipes and Care.
- Two rings while brewing. Copper is weight toward your yield, green is time. The pale part of
  the green ring is your recipe's time window.
- After a shot: whether it hit the target, a suggestion for the grind, and one-tap taste.
- Tap a saved shot's ring to watch the pour again at its real speed.
- Dialing in: the last shots of a recipe against its time window.
- Your favourite shot of a recipe is drawn as a dashed line to compare with.

## 0.5.0

- Pair with this machine: one button, no code to scan. Your phone stays paired.
- Put on machine: sends a recipe's temperature, yield, dose and pre-infusion to the machine,
  one at a time, and checks each one. A lost answer is never sent again.
- Machine software: see the installed version, update it, or remove Companion and go back to stock.
- Set up your Meraki: the first installation, straight from Home Assistant (US 110 V, display 1.1.1-70).
- A matching theme for Home Assistant itself, in `themes`.
- Recording steps aside for these and picks up again afterwards.

## 0.4.5

- The warm-up graph has one centered count in seconds, running live while the machine heats.
- Saving a shot no longer pushes the live view down.

## 0.4.4

- Live view fits on one tablet screen, with the chosen recipe, its beans and its notes.
- Graph lines are stronger and easier to tell apart.
- "Last done" counts calendar days, so last night reads as yesterday.
- The status recovers after a short dropout instead of still showing "Connection busy".
- A failed import says what went wrong.

## 0.4.3

- Fix bag photos covering the recipe name on iPad, and line up the recipe tiles.

## 0.4.2

- Fix full phone backups that stopped at "Could not save". Older grinds without a start time no longer stop the import.
- Importing again adds notes and favourites that an earlier import left out. Anything written here stays.
- Fix small shot graphs spilling out of their cards on iPad.
- Thinner graph lines, in copper and grey instead of blue and purple.

## 0.4.1

- Fix importing phone backups with times written as +00:00.
- An entry that cannot be read is left out and named, instead of stopping the import.

## 0.4.0

First version in this repository. The App and the integration now share one version.

- Live view with grinding and brewing animations that follow the real weights.
- Stay connected: record every shot, the warm-up, flushes, steam and hot water.
- Recipes with bag photos, roaster, roast date and opened date.
- Care: warm-up graph, backflush, descale, water, machine history and totals.
- Import a full Companion backup, and export one that opens on the phone.
- Favourites, ratings, tasting notes, comparison and deleting shots.
- Group flushes and cleaning programs are no longer mistaken for shots.
- The cup's weight before the scale zeroes is no longer part of the curve.
- Pair by picking a screenshot of the Mac setup's Pair phone code.
- Accepts display versions 1.1.1-69 and 1.1.1-70.
