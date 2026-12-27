"""Counters that all workers share: one row of doubles for each process, summed when they are read."""

import mmap

NAMES = (
    "requests", "passthrough_requests", "refused", "upstream_errors", "cancelled", "active", "hands",
    "upstream_reads", "chunks", "tokens_prompt_public", "tokens_hidden_system", "tokens_hidden_reasoning", "tokens_visible",
    "tokens_cached", "receipts", "receipt_seconds", "receipts_over_1ms", "store_seconds", "render_seconds", "audits", "audits_refused",
    "bundles",
)  # fmt: skip


class Metrics:
    def __init__(self, path=None, rows=1, row=0):
        size = 8 * len(NAMES) * rows
        if path is None:
            self.all = memoryview(bytearray(size)).cast("d")
        else:
            with open(path, "a+b") as file:
                file.truncate(size)
                self.all = memoryview(mmap.mmap(file.fileno(), size)).cast("d")
        self.index = {name: row * len(NAMES) + i for i, name in enumerate(NAMES)}

    def add(self, name, value=1):
        self.all[self.index[name]] += value

    def total(self, name):
        return sum(self.all[NAMES.index(name) :: len(NAMES)])

    def text(self):
        return "".join(f"fl2serve_{name} {self.total(name):.9g}\n" for name in NAMES)
