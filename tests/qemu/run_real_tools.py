"""Run unchanged bundled ARM tools under qemu-arm in a disposable ARM64 Linux guest.

Supply an offline stock display fixture; it is never executed or put in the repository.
All machine state and generated credentials remain under the temporary output directory.
The only guest HTTP destination is QEMU's host gateway and the App's test listeners.
"""

import argparse
import contextlib
import gzip
import hashlib
import json
import pathlib
import shutil
import subprocess
import sys

parser = argparse.ArgumentParser(
    description="Isolated real ARM tool validation; never connects to a real machine"
)
for name in (
    "qemu-system",
    "kernel",
    "base-initramfs",
    "qemu-arm",
    "display-fixture",
    "stock-startup",
    "output",
):
    parser.add_argument("--" + name, type=pathlib.Path, required=True)
args = parser.parse_args()
repo = pathlib.Path(__file__).resolve().parents[2]
work = args.output.resolve()
if work.is_relative_to(repo):
    raise SystemExit(
        "Use a temporary output directory outside the repository; it holds synthetic recovery keys"
    )
sys.path.insert(0, str(repo / "meraki_companion/rootfs/app"))
from meraki_bridge.diagnostics import redact  # noqa: E402
from meraki_bridge.recovery import Receiver, listener  # noqa: E402
from meraki_bridge.setup import files  # noqa: E402

if work.exists() and any(work.iterdir()):
    raise SystemExit("Use a new empty temporary output directory for each run")
work.mkdir(parents=True, exist_ok=True)
overlay = work / "overlay"
overlay.mkdir(exist_ok=True)
fake = overlay / "fake"
for d in ["customer", "tmp", "proc/773", "proc/self", "proc/sys/kernel/random", "dev", "sys/class/net/wlan0"]:
    (fake / d).mkdir(parents=True, exist_ok=True)
shutil.copy2(args.qemu_arm, fake / "qemu-arm")
assets = repo / "meraki_companion/rootfs/app/phone-setup"
for name, expected in json.loads((assets / "SHA256.json").read_text()).items():
    assert hashlib.sha256((assets / name).read_bytes()).hexdigest() == expected["sha256"]
display = args.display_fixture
assert (
    hashlib.sha256(display.read_bytes()).hexdigest()
    == "434068e7deb042ec6d6b98d004ce83f8dc2a1a178c4df927335c662369346281"
)
shutil.copy2(display, fake / "customer/demo_v9")
stock = args.stock_startup
assert (
    hashlib.sha256(stock.read_bytes()).hexdigest()
    == "a73659ce00c36521248fcd73514b3b79e8ba0ec388a04a00f552159ef19e9226"
)
shutil.copy2(stock, fake / "customer/demo.sh")
for name in ["installer-armv7", "service-return-armv7"]:
    shutil.copy2(assets / name, fake / "tmp" / name)
    (fake / "tmp" / name).chmod(0o700)
(fake / "proc/773/exe").unlink(missing_ok=True)
(fake / "proc/773/exe").symlink_to("/customer/demo_v9")
(fake / "proc/773/status").write_text("Tgid:\t773\nPPid:\t1\n")
(fake / "proc/773/cmdline").write_bytes(b"demo_v9\0")
(fake / "proc/773/stat").write_text(
    "773 (video_play) S " + " ".join(["0"] * 18 + ["1234"] + ["0"] * 5) + "\n"
)
with (fake / "proc/773/mem").open("wb") as f:
    for at, b in [(0x1EC8C, bytes.fromhex("00482de904b08de2")), (0xC2548, bytes.fromhex("c777ffeb880301e3"))]:
        f.seek(at)
        f.write(b)
(fake / "proc/mounts").write_text("ubi0:customer /customer ubifs rw 0 0\ntmpfs /tmp tmpfs rw 0 0\n")
(fake / "proc/meminfo").write_text(
    "MemTotal: 100220 kB\nMemAvailable: 65536 kB\nMemFree: 60000 kB\nBuffers: 2000 kB\n"
)
(fake / "proc/sys/kernel/random/boot_id").write_text("00000000-0000-0000-0000-000000000001\n")
(fake / "sys/class/net/wlan0/address").write_text("02:00:00:00:00:01\n")
# Only this ephemeral guest filesystem contains the display fixture and synthetic pairing.
receiver = Receiver(work / "received")
with contextlib.ExitStack() as stack:
    base = stack.enter_context(
        files(
            assets / "RP-Machine-beta-0.3.0.zip",
            assets / "installer-armv7",
            "10.0.2.2",
            0,
            bind="127.0.0.1",
            peer="127.0.0.1",
            removal=assets / "service-return-armv7",
        )
    )
    url = stack.enter_context(listener(receiver, "10.0.2.2", 0, "127.0.0.1", bind="127.0.0.1"))
    script = """#!/bin/busybox sh
export PATH=/bin:/sbin
/bin/busybox --install -s /bin
mount -t proc proc /proc
mount -t sysfs sysfs /sys
mount -t devtmpfs dev /dev
modprobe virtio_pci
modprobe virtio_net
ip link set lo up
ip link set eth0 up
ip addr add 10.0.2.15/24 dev eth0
ip route add default via 10.0.2.2
# The disposable guest, not any real machine.
mkdir -p /save-customer /save-tmp
cp -a /fake/customer/. /save-customer/
cp -a /fake/tmp/. /save-tmp/
mount -t tmpfs -o size=100m tmpfs /fake/customer
mount -t tmpfs -o size=32m tmpfs /fake/tmp
cp -a /save-customer/. /fake/customer/
cp -a /save-tmp/. /fake/tmp/
run() { chroot /fake /qemu-arm "$@"; rc=$?; [ "$rc" = 0 ] || { echo "QEMU_STEP_FAILED=$rc"; poweroff -f; }; }
echo QEMU_REAL_ARM_BEGIN
wget -q -T 30 -O /fake/tmp/installer-armv7 BASE/installer || { echo QEMU_FETCH_FAILED; poweroff -f; }
wget -q -T 30 -O /fake/tmp/service-return-armv7 BASE/service-return || { echo QEMU_FETCH_FAILED; poweroff -f; }
chmod 700 /fake/tmp/installer-armv7 /fake/tmp/service-return-armv7
echo '01f225fb176dd595e35438122050a01dde547cc9aa7631c4c9038a9d422cf1c4  /fake/tmp/installer-armv7' | sha256sum -c || { echo QEMU_TOOL_HASH_FAILED; poweroff -f; }
echo '76392298f62ccc7024f95bd62d62e75938b5afeedc3ac0ab33d498c4c99ff168  /fake/tmp/service-return-armv7' | sha256sum -c || { echo QEMU_TOOL_HASH_FAILED; poweroff -f; }
chroot /fake /qemu-arm --version | head -1
run /tmp/installer-armv7 --self-test
run /tmp/service-return-armv7 --self-test
run /tmp/installer-armv7 --plan
run /tmp/installer-armv7 --stage --source BASE/payload --machine-profile us-110 --mcu-version 5.1.4
run /tmp/installer-armv7 --activate
run /tmp/service-return-armv7 --keep-recovery --action plan
# Confirm the old prefixed backup URL is refused by the actual bundled binary.
chroot /fake /qemu-arm /tmp/service-return-armv7 --keep-recovery --action backup --backup-url BASE/backup --backup-pin PIN --backup-token TOKEN --backup-key KEY
[ "$?" != 0 ] || { echo QEMU_OLD_URL_UNEXPECTEDLY_ACCEPTED; poweroff -f; }
run /tmp/service-return-armv7 --keep-recovery --action backup --backup-url BACKUP --backup-pin PIN --backup-token TOKEN --backup-key KEY
run /tmp/service-return-armv7 --keep-recovery --action prepare
echo 00000000-0000-0000-0000-000000000002 > /fake/proc/sys/kernel/random/boot_id
run /tmp/service-return-armv7 --keep-recovery --action finish
echo 00000000-0000-0000-0000-000000000003 > /fake/proc/sys/kernel/random/boot_id
run /tmp/service-return-armv7 --keep-recovery --action verify
[ ! -d /fake/customer/rotarypumpers-beta ] || { echo QEMU_RUNTIME_LEFT; poweroff -f; }
echo 'a73659ce00c36521248fcd73514b3b79e8ba0ec388a04a00f552159ef19e9226  /fake/customer/demo.sh' | sha256sum -c || { echo QEMU_STOCK_HASH_FAILED; poweroff -f; }
echo QEMU_REAL_ARM_FULL_REMOVAL_PASS
poweroff -f
"""
    for k, v in [
        ("BASE", base),
        ("BACKUP", url),
        ("PIN", receiver.pin),
        ("TOKEN", receiver.token),
        ("KEY", receiver.public),
    ]:
        script = script.replace(k, v)
    (overlay / "init").write_text(script)
    (overlay / "init").chmod(0o755)
    cp = subprocess.run(
        ["sh", "-c", "find . -print | cpio -o -H newc"],
        cwd=overlay,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=True,
    )
    initrd = work / "initrd.gz"
    initrd.write_bytes(args.base_initramfs.read_bytes() + gzip.compress(cp.stdout))
    cmd = [
        str(args.qemu_system),
        "-M",
        "virt",
        "-cpu",
        "cortex-a72",
        "-m",
        "384",
        "-nographic",
        "-no-reboot",
        "-kernel",
        str(args.kernel),
        "-initrd",
        str(initrd),
        "-append",
        "console=ttyAMA0 rdinit=/init",
        "-netdev",
        "user,id=n0",
        "-device",
        "virtio-net-pci,netdev=n0,romfile=",
    ]
    with (work / "console-raw.txt").open("wb") as console:
        p = subprocess.run(cmd, stdout=console, stderr=subprocess.STDOUT, timeout=600)
    output = (work / "console-raw.txt").read_text(errors="replace")
    clean = redact(output, secrets=(receiver.pin, receiver.token, receiver.public))
    (work / "qemu-log.txt").write_text(clean)
    print(clean[clean.find("QEMU_REAL_ARM_BEGIN") :])
    print(
        "HOST_RECEIVER_VERIFIED:",
        receiver.success,
        "received",
        receiver.received,
        "of",
        receiver.expected,
        "bytes",
    )
    assert (
        "QEMU_REAL_ARM_FULL_REMOVAL_PASS" in output
        and "QEMU_STEP_FAILED" not in output
        and "QEMU_FETCH_FAILED" not in output
        and "QEMU_TOOL_HASH_FAILED" not in output
        and "QEMU_STOCK_HASH_FAILED" not in output
        and receiver.success
    )
    receipt = receiver.verified(output)
    assert receipt["sha256"] == hashlib.sha256(receiver.path.read_bytes()).hexdigest()
    print(
        "PASS: unchanged shipped ARM binaries under qemu-arm; actual HA payload server, AES-GCM backup receiver, and full removal to stock"
    )
