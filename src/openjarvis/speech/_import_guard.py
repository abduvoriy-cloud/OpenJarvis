"""Serialize expensive optional ML imports shared by startup warm-up threads.

CPython's per-module import locks do not make the *bodies* of third-party
packages safe to run concurrently. Two concrete cases collide here:

* openWakeWord imports scikit-learn, whose SciPy import inspects whether a
  ``torch`` module is present;
* Kokoro imports PyTorch.

If those two imports run at the same time, SciPy can observe a partially
initialized ``torch`` (no ``Tensor`` attribute) and abort the openWakeWord
import with a misleading circular-import error. A single process-wide lock
around only the third-party imports keeps the model loads parallel without
changing import order semantics or caching.
"""

from __future__ import annotations

import threading

#: Re-entrant so a package that imports another guarded package on the same
#: thread cannot deadlock itself.
HEAVY_IMPORT_LOCK = threading.RLock()

__all__ = ["HEAVY_IMPORT_LOCK"]
