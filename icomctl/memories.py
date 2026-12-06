# SPDX-License-Identifier: GPL-3.0-or-later
# IC7760 Control - Copyright (C) 2026 the IC7760 Control contributors
"""Memory channels kept by the app (not the radio's own memory bank): name, frequency,
mode, DATA, filter and a note. Saved as JSON in the user's app-data folder; CSV
import/export for spreadsheets and other programs."""
from __future__ import annotations

import csv
import json
import logging
from dataclasses import asdict, dataclass, fields
from pathlib import Path

log = logging.getLogger("icomctl.memories")

CSV_FIELDS = ["name", "freq_hz", "mode", "data", "filter", "note"]


@dataclass
class Memory:
    name: str
    freq_hz: int
    mode: str = "USB"
    data: bool = False
    filter: int = 1
    note: str = ""

    @property
    def mode_label(self) -> str:
        return f"{self.mode}-D" if self.data else self.mode


class MemoryStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.items: list[Memory] = []
        self.load()

    def load(self) -> None:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            names = {f.name for f in fields(Memory)}
            self.items = [Memory(**{k: v for k, v in m.items() if k in names}) for m in raw]
        except FileNotFoundError:
            self.items = []
        except (OSError, ValueError, TypeError) as e:
            log.error("could not read memories %s: %s", self.path, e)
            self.items = []

    def save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps([asdict(m) for m in self.items], indent=1), encoding="utf-8")
            tmp.replace(self.path)          # atomic: never leaves a half-written file
        except OSError as e:
            log.error("could not save memories: %s", e)

    def add(self, m: Memory) -> None:
        self.items.append(m)
        self.save()

    def remove(self, index: int) -> None:
        del self.items[index]
        self.save()

    def export_csv(self, path: str) -> None:
        with open(path, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=CSV_FIELDS)
            w.writeheader()
            for m in self.items:
                w.writerow(asdict(m))

    def import_csv(self, path: str) -> int:
        """Append rows from a CSV with at least name + freq_hz (or freq_mhz). Returns count."""
        added = 0
        with open(path, newline="", encoding="utf-8-sig") as f:
            for row in csv.DictReader(f):
                try:
                    if row.get("freq_hz"):
                        hz = int(float(row["freq_hz"]))
                    else:
                        hz = int(round(float(row["freq_mhz"]) * 1_000_000))
                    self.items.append(Memory(
                        name=(row.get("name") or "").strip() or f"{hz / 1e6:.3f}",
                        freq_hz=hz, mode=(row.get("mode") or "USB").strip().upper(),
                        data=str(row.get("data", "")).strip().lower() in ("1", "true", "yes"),
                        filter=int(row.get("filter") or 1), note=(row.get("note") or "").strip()))
                    added += 1
                except (KeyError, ValueError, TypeError):
                    continue
        self.save()
        return added
