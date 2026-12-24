"""Writes fl2_noise/noise_table.u16 from FlashProve 2's own generator: python make_table.py FLASHPROVE_CHECKOUT"""

import hashlib
import runpy
import sys
from pathlib import Path

import numpy as np

sys.dont_write_bytecode = True
table = np.array(runpy.run_path(str(Path(sys.argv[1], "functions/ends/gumbel.py")))["table"](), "<u2").tobytes()
Path(__file__).with_name("fl2_noise").joinpath("noise_table.u16").write_bytes(table)
print(len(table), hashlib.sha256(table).hexdigest())
