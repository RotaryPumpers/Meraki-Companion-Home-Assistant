# Private 0.6.5 removal repair

The real service-return binary requires an HTTP URL whose entire path is `/backup`.
The 0.6.4 shared session path was rejected before transfer. This release uses a
separate listener and mapped port 8096, with only `POST /backup HTTP/1.1` accepted.
Only the selected machine address is accepted. File downloads remain on the
existing session-scoped setup server on port 8097. No payload, tool download,
dashboard, or other service is exposed on the backup listener.

The existing token HMAC, pinned RSA key and AES-GCM checks are unchanged.
A verified archive and matching tool confirmation are still required before
removal can prepare stock startup. Both listeners close when the removal session
ends, including failure paths. If backup port 8096 is disabled, removal stops
before staging a tool and tells the user to enable it in App Configuration.

## Build 145 URL audit

`HOST` means the selected local private IPv4 address. Phone ports are assigned by
its listeners; HA uses Supervisor's configured external port mappings. All URLs
use plain HTTP, with no user info, query, fragment or hostname resolution. Recovery
contents remain encrypted and authenticated on HTTP, exactly as on the phone.

| Purpose | Build 145 path | HA path | Result |
| --- | --- | --- | --- |
| Removal backup passed to service-return | `/backup` | `/backup` | Exact path match, dedicated port |
| Removal tool fetched by wget | `/service-return` | `/<session>/service-return` | Existing file server retained; full download and pinned SHA checked |
| Installer fetched by wget | `/installer` | `/<session>/installer` | Existing file server retained; full download and pinned SHA checked |
| Payload source passed to installer | `/payload` | `/<session>/payload` | Real installer accepts a private HTTP directory prefix and appends each payload filename |
| Idle helper fetched by wget | `/payload/rp-capture-armv7` | `/<session>/payload/rp-capture-armv7` | Same file download rules and pinned SHA |
| Update | No HTTP URL | No HTTP URL | Both stream the package over the paired maintenance connection |

The session path difference on file downloads is deliberate, per the instruction
to keep the setup-file server unchanged. Unlike backup, the real installer does
not require a fixed payload path. The shipped ARM executable is used to verify
that behavior, not a Python stand-in. No new URL is passed to either tool.

## Real ARM validation

`tests/qemu/run_real_tools.py` runs the unchanged three bundled Build 145 assets.
QEMU system emulation supplies an ephemeral ARM64 Linux guest, and `qemu-arm`
user mode executes the actual ARMv7 installer and service-return inside a chroot.
The App's actual file server and backup receiver run on host loopback only; the
guest can reach them through its private QEMU gateway. All fixtures and generated
pairing/recovery material stay outside the repository. The offline stock display
fixture is read as data, never executed. No display, pump, serial or power command
is sent to hardware. Simulated boots change only a fake boot-id file.

The check downloads and hash-checks both tools, stages the real payload, selects
the installed startup, reproduces rejection of the old backup path, transfers and
verifies the encrypted backup, prepares removal, supplies two fake boot changes,
finishes removal, verifies stock, and checks that the runtime directory is absent.
The original stock startup hash must match. The test does not validate real
controller hardware, service startup, Wi-Fi, or physical restart behavior.

Run the harness with `--qemu-system`, `--kernel`, `--base-initramfs`, `--qemu-arm`,
`--display-fixture`, `--stock-startup`, and `--output` paths. The output directory
must be outside the repository. Supply an ARM64 Alpine initramfs with BusyBox,
its matching kernel, and a static ARM64 Linux qemu-arm executable. No firmware
fixture or generated test log is checked into this private repository.
