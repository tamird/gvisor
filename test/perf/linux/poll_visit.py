#!/usr/bin/env python3
"""Run the Bazel systrap launcher and emit its Google Benchmark wall times."""

import hashlib
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import tempfile


outputs = Path(os.environ["TEST_UNDECLARED_OUTPUTS_DIR"])
visit = Path(tempfile.mkdtemp(prefix="poll-", dir=outputs))
raw = visit / "benchmark.json"
runtime_dir = Path(sys.argv[1])
launcher = sys.argv[2:]
runtime = (runtime_dir / "runsc").absolute()
products = outputs / f"{runtime_dir.name}-products.sha256"
if not products.exists():
    with products.open("w") as hashes:
        for path in (runtime, Path("test/perf/linux/poll_benchmark"), Path("test/runner/runner_/runner")):
            with path.open("rb") as binary:
                print(hashlib.file_digest(binary, "sha256").hexdigest(), path, file=hashes)
with (visit / "launcher.log").open("w") as log:
    subprocess.run(
        [*launcher, f"--runsc={runtime}"],
        env={
            **os.environ,
            "BENCHMARK_OUT": str(raw),
            "TEST_UNDECLARED_OUTPUTS_DIR": str(visit),
            "GVISOR_SIDECAR_BINARIES_DIR": str(runtime.parent / "gvisor-bin"),
        },
        stdout=log,
        stderr=subprocess.STDOUT,
        check=True,
    )
report = json.loads(raw.read_text())
if report["context"]["library_build_type"] != "release":
    sys.exit("expected an optimized Google Benchmark library")
if (sys.platform, platform.machine()) != ("linux", "x86_64"):
    sys.exit("expected an amd64 Linux worker")
print(f"# raw: {visit.name}/benchmark.json")
print("goos: linux\ngoarch: amd64")
for row in report["benchmarks"]:
    if row["run_type"] != "iteration" or row["time_unit"] != "ns":
        sys.exit(f"unexpected Google Benchmark row: {row}")
    print(f"Benchmark{row['name']} {row['iterations']} {row['real_time']} ns/op")
