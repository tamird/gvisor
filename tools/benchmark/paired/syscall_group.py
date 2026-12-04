#!/usr/bin/env python3
# Private qualification caller recovered from run 45714898966.
import csv
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys

validate = sys.argv[1:2] == ["-validate"]
arguments = sys.argv[2:] if validate else sys.argv[1:]
match arguments:
    case [recorder, products, benchstat, binary, mode] if mode in ("preflight", "matched"):
        pass
    case _:
        raise SystemExit("expected recorder products benchstat binary preflight|matched")
for executable in (recorder, benchstat, binary):
    assert os.access(executable, os.X_OK), executable
expected = json.loads(Path(products).read_text())
assert set(expected) == {"benchmark-baseline", "benchmark-candidate"}, expected.keys()
binary_hash = hashlib.sha256(Path(binary).read_bytes()).hexdigest()
if validate:
    raise SystemExit(0)

output = Path(os.environ["TEST_UNDECLARED_OUTPUTS_DIR"])
for runtime, manifest in expected.items():
    info = json.loads(subprocess.check_output(["docker", "info", "--format", "{{json .Runtimes}} "]))
    root = Path(info[runtime]["path"]).parent
    actual = {str(f.relative_to(root)): hashlib.sha256(f.read_bytes()).hexdigest() for f in root.rglob("*") if f.is_file()}
    assert actual == manifest, (runtime, actual)
print("MATCHED_PRODUCTS_BINARY_VERIFIED_BEFORE_TIMING", binary_hash, flush=True)

counts = {
    "Syscallbench/syscall.getpid": 282717,
    "Syscallbench/syscall.getpidopt": 1878572,
    "SyscallUnderSeccomp/cacheable.false": 1765923,
    "SyscallUnderSeccomp/cacheable.true": 1846006,
    "ForkUnderSeccomp/seccomp.none": 1326,
    "ForkUnderSeccomp/seccomp.cacheable": 1298,
    "ForkUnderSeccomp/seccomp.uncacheable": 1312,
}
config = None


def reports(directory: Path, case: str) -> list[dict[str, object]]:
    comparisons = [("A-B", [("A", i, "A") for i in range(24)] + [("B", i, "B") for i in range(24)])]
    for arm in "AB":
        comparisons.append((arm + "-early-late", [(arm + "-early", i, arm) for i in range(12)] + [(arm + "-late", i, arm) for i in range(12, 24)]))
    for arm in "AB":
        first = 0 if arm == "A" else 1
        comparisons.append((arm + "-first-second", [(arm + "-first", i, arm) for i in range(first, 24, 2)] + [(arm + "-second", i, arm) for i in range(1 - first, 24, 2)]))
    flagged = []
    for name, files in comparisons:
        args = [benchstat, "-table=.config", "-row=.fullname", "-col=.file", "-ignore=pair,pid,arm", "-alpha=0.0002857142857142857", "-confidence=0.95"]
        inputs = [label + "=" + str(directory / ("pair-%d-%s.bench" % (i, arm))) for label, i, arm in files]
        for fmt in ("text", "csv"):
            result = subprocess.run(args + ["-format=" + fmt] + inputs, check=True, capture_output=True, text=True)
            (directory / (name + "." + fmt)).write_text(result.stdout)
            (directory / (name + "." + fmt + ".stderr")).write_text(result.stderr)
        rows = list(csv.reader((directory / (name + ".csv")).read_text().splitlines()))
        timing = [r for r in rows if len(r) == 7 and re.sub(r"-\d+$", "", r[0]) == case]
        assert len(timing) == 1, (name, rows)
        for row in timing:
            if row[5] != "~":
                flagged.append({"contrast": name, "row": row})
    return flagged


summary = {
    "baseline": "70cfb66098574623bbc005a5aa56a185baa9c897",
    "candidate": "c5b54c5e0d46ecf879185128300d2374e3bef675",
    "binarySha256": binary_hash,
    "products": expected,
    "counts": counts,
    "alphaEach": 0.01 / 35,
    "confidence": 0.95,
    "AAAdmission": "All seven primary A-B same-source contrasts pass; ancillary flags retained, not automatic vetoes. No equivalence/fine-precision claim.",
    "phases": {},
}
phases = ("preflight",) if mode == "preflight" else ("aa", "ab")
for phase in phases:
    primary_flags = []
    all_flags = []
    for index, (case, count) in enumerate(counts.items()):
        directory = output / phase / str(index)
        directory.mkdir(parents=True)
        env = os.environ.copy()
        env["TEST_UNDECLARED_OUTPUTS_DIR"] = str(directory)
        selection = "/".join("^" + re.escape(("Benchmark" if i == 0 else "") + part) + "$" for i, part in enumerate(case.split("/")))
        iterations = 1 if mode == "preflight" else count
        common = [binary, "-test.run=^$", "-test.count=1", "-test.v", "--config_path=/etc/docker/daemon.json", "--pgo-benchmarks=false", "-test.bench=" + selection, "-test.benchtime=" + str(iterations) + "x"]
        left = "benchmark-candidate" if phase == "aa" else "benchmark-baseline"
        command = [recorder, "-visit-timeout=3m", "-iterations=" + str(iterations), "-metric-units=sec/op", "-cases=" + json.dumps({os.environ["TEST_TARGET"]: [case]}), "-a=" + json.dumps(common + ["--runtime=" + left]), "-b=" + json.dumps(common + ["--runtime=benchmark-candidate"])]
        if mode == "preflight":
            command.append("-preflight")
        subprocess.run(command, env=env, check=True)
        paired = json.loads((directory / "paired.json").read_text())
        children = 6 if mode == "preflight" else 50
        assert len(paired["visits"]) == children and len({v["pid"] for v in paired["visits"]}) == children, paired
        assert all(v["exit_code"] == 0 for v in paired["visits"]), paired
        assert paired["preflight"] == (mode == "preflight") and paired["pin_cpu"] == -1 and paired["visit_timeout_ns"] == 180000000000, paired
        assert all(c["sha256"] == binary_hash for c in paired["commands"].values()), paired
        if phase == "aa":
            assert paired["commands"]["A"] == paired["commands"]["B"], paired
        current = (directory / "pair-0-A.bench").read_text().splitlines()[:3]
        if config is None:
            config = current
        else:
            assert current == config, (config, current)
        flags = [] if mode == "preflight" else reports(directory, case)
        all_flags.extend({"case": case, **flag} for flag in flags)
        primary_flags.extend({"case": case, **flag} for flag in flags if flag["contrast"] == "A-B")
        (directory / "native-flags.json").write_text(json.dumps(flags, indent=2) + "\n")
    summary["phases"][phase] = {"all35ContrastFlags": all_flags, "primaryAAFlags": primary_flags, "cases": list(counts), "children": children * 7, "gateAllowsNextPhase": not primary_flags}
    (output / "matched-syscall-summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    if phase == "aa" and primary_flags:
        print("MATCHED_SYSCALL_AA_HOLD_AB_NOT_RUN", json.dumps(primary_flags), flush=True)
        break
    print("MATCHED_SYSCALL_" + phase.upper() + "_COMPLETE", flush=True)
