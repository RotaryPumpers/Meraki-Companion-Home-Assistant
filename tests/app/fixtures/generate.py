"""Generate anonymous protocol samples; all unused registers remain zero."""

import json
from pathlib import Path


def samples():
    rows = []
    for index in range(74):
        registers = [0] * 112
        active = 4 <= index < 64
        elapsed = max(0, (index - 4) / 2)
        weight = min(36, elapsed * 1.2)
        if index >= 64:
            weight = 36 + min(0.4, (index - 63) * 0.1)
        registers[11] = 870
        registers[22] = int(active)
        registers[33] = 4096 if active else 0
        registers[39] = round(weight * 10)
        registers[41] = 990
        registers[42] = 700 + min(100, index)
        rows.append(
            dict(
                type="sample",
                seq=index,
                uptime_ns=(100 + index / 2).__round__(3) * 1e9,
                gap_ns=0 if index == 0 else 500_000_000,
                read_duration_ns=1000,
                registers=registers,
                preferences=[0] * 13,
            )
        )
        rows[-1]["uptime_ns"] = int(rows[-1]["uptime_ns"])
    return rows


if __name__ == "__main__":
    Path(__file__).with_name("synthetic-shot.jsonl").write_text(
        "".join(json.dumps(row, separators=(",", ":")) + "\n" for row in samples())
    )
