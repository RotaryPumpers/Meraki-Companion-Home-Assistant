# Private 0.6.3 — approved Build 145 parity

Baseline: HA b47a4dd (0.6.2). Reference: phone Beta 6.0 Build 145.
No Build 146 source or assets are used. The owner explicitly approved the
supplied Build 145 source's 85–135 V window for this port.

## Bundled files

`rootfs/app/phone-setup/SHA256.json` lists the exact three approved assets.
App startup checks every pinned SHA-256 and the package signature. Setup
always serves the pinned Build 145 package and installer, even if another
signed update package is selected. No internet is needed for first install.

## Setup and update checks

- PhoneSetupNetwork: bounded 254-host local subnet discovery, 24 workers.
- LocalSetupShell: no login; fixed command templates, bounded complete-response
  deadlines, telnet options declined, incomplete sessions closed.
- PhoneSetupEngine: discover the single display process root by executable and
  process ancestry; verify display 1.1.1-70 and stock startup hashes. Compatibility
  checks ten sequential idle readings, controller V5.1.4, factory 120 V, 60 Hz,
  and every observed voltage inside 85–135 V. Recheck before installation.
- Save and verify stock backup before installation changes. Transfers have
  exact size and hash checks, at most four pre-stage attempts, no write retry.
- Require the installer's fresh/retained preflight, stage, read pairing, activate,
  launch, verify/save HA pairing, confirm startup. A lost confirmation may use
  only a fully verified status readback; otherwise keep pairing and say unconfirmed.
- No guarded rollback after service launch. A failure before launch uses the
  same abort-prepared/abort-first-install paths as the phone.
- InstallWarning title, text and checkbox label copied exactly. Install is
  disabled until checked; the backend also requires acknowledgement.
- MachineMaintenance: one update send only, 90 status-only reconnect attempts,
  accept only a new result with the matching operation, target and health state.

## Removal checks

RemovalWorkflow, RemovalMachine, RemovalToolStager and RemovalBackupReceiver
are ported into removal.py and recovery.py. SHA-pinned service-return is staged
using an owner-only temporary directory, reviewed existing hashes, no symlink
following, executable checks, self-test and guarded same-filesystem rename.
The App verifies root and memory headroom first. The backup is authenticated,
RSA-OAEP/AES-GCM encrypted in transit, manifest checked and synced before the
first removal change. Ephemeral transfer keys never go into the repository.

Removal progress and receipt stay in private App data. Hardware must match;
a different boot is required after prepare and again after finish. A timeout
retains progress for resume. No automatic reboot or serial command is sent.
Final verify must succeed; local cleanup must finish before progress is cleared.
Keep-recovery and full machine cleanup are separate, persisted choices.

## Record recipe

A successful verified apply persists an applied-recipe marker. Record replaces
Put on machine with On the machine for that recipe. Another apply, a recipe
edit to its sent settings, or a newer conflicting telemetry reading invalidates
it. Temperature, yield, dose and explicit pre-infusion state are compared.

## Validation

App tests include synthetic equivalents of the phone's setup, warning, staging,
backup and two-boot removal cases, plus full local transport wiring. Simulator
output belongs outside this repository. Record and Setup are checked at
1194 x 760 and 924 x 640. Live installation/removal is reserved for the owner;
no real machine is used in these tests.
