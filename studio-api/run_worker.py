"""
Local worker launcher for OpenMontage Studio.

Use this to run the ARQ worker in a local Python environment (no Docker):

    python run_worker.py                # render worker
    python run_worker.py download       # download worker

Why this script exists:
- `arq app.worker.WorkerSettings` is the canonical entry, but it relies on
  the worker's cwd being on PYTHONPATH. When the worker is launched from
  a different directory (e.g. supervisor, systemd, or a parent shell) the
  import of `app.worker` fails with `ModuleNotFoundError`.
- This launcher adds the directory containing `app/` to `sys.path` and
  sets `STUDIO_ROOT` to the repo root if it is not already set, so the
  worker's `PipelineRunner` resolves the correct project paths.
"""

import os
import sys
from pathlib import Path


_HERE = Path(__file__).resolve().parent           # studio-api/
_STUDIO_ROOT = _HERE.parent                         # repo root (studio-api/..)
_APP_PARENT = _HERE                                 # the dir that contains the `app/` package


def _bootstrap_env() -> None:
    # Make `app.*` importable regardless of the worker's cwd.
    app_parent = str(_APP_PARENT)
    if app_parent not in sys.path:
        sys.path.insert(0, app_parent)
    # STUDIO_ROOT defaults to the repo root. The worker process uses this to
    # locate `pipeline_defs/`, `projects/`, and output directories.
    if not os.environ.get("STUDIO_ROOT"):
        os.environ["STUDIO_ROOT"] = str(_STUDIO_ROOT)


def main() -> int:
    _bootstrap_env()

    from arq.worker import run_worker  # imported after sys.path bootstrap

    if len(sys.argv) > 1 and sys.argv[1] == "download":
        from app.worker import DownloadWorkerSettings
        cls = DownloadWorkerSettings
    else:
        from app.worker import WorkerSettings
        cls = WorkerSettings

    # arq.run_worker is a sync function that blocks until the worker exits.
    run_worker(cls)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
