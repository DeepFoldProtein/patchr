"""pytest configuration.

Two files in this directory are not unit tests and are left out of collection:

- ``test_kernels.py`` is a GPU benchmark of the pairformer kernels. It runs at
  import time and takes over 20 GB of GPU memory; run it with
  ``python tests/test_kernels.py``.
- ``test_regression.py`` is the upstream Boltz-1 regression test. It needs the
  Boltz-1 checkpoint and reference features that PATCHR does not ship.
"""

collect_ignore = ["test_kernels.py", "test_regression.py"]
