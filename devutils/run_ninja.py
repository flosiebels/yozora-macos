#!/usr/bin/env python3
"""Run the macOS browser build with enough memory left for other apps."""

import os
import sys


def build_jobs() -> int:
    override = os.environ.get("YOZORA_BUILD_JOBS")
    if override is not None:
        # Ninja treats -j 0 as unlimited.
        jobs = int(override) if override.isascii() and override.isdecimal() else 0
        if jobs < 1:
            sys.exit("YOZORA_BUILD_JOBS must be a positive integer.")
        return jobs

    # Allow one job per 8 GiB of physical memory. Several large C++ files
    # can compile at the same time as a link or a resource generator.
    try:
        memory = os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE")
    except (OSError, ValueError):
        return 1
    return max(1, min(os.cpu_count() or 1, memory // (8 * 1024**3)))


if __name__ == "__main__":
    jobs = build_jobs()
    # GRIT can fork once per core. The Go runtimes in esbuild and the native
    # TypeScript compiler also default to using all cores for each action.
    os.environ["GRIT_DISABLE_MULTIPROCESSING"] = "1"
    os.environ.setdefault("GOMAXPROCS", str(min(2, jobs)))
    print(f"Ninja job limit: {jobs} (YOZORA_BUILD_JOBS)", flush=True)
    os.execvp("ninja", ["ninja", "-j", str(jobs), *sys.argv[1:]])
