#!/usr/bin/env python3
"""Run the original and patched VM monitor test in the pinned Java21 image."""

import hashlib
import json
import os
from pathlib import Path
import re
import subprocess

WORK = Path(os.environ["TEST_UNDECLARED_OUTPUTS_DIR"])
IMAGE = "us-central1-docker.pkg.dev/gvisor-presubmit/gvisor-presubmit-images/runtimes/java21_x86_64@sha256:c5a1419701eea132bc82193018a09a91296a8d9e96492495a72dd84040e0bb47"
CASE = Path("sun/jvmstat/monitor/MonitoredVm/MonitorVmStartTerminate.java")
INSTALLED = Path("/root/jdk/test/jdk") / CASE
RELEASES = {
    "21.0.3": "7e08b4e9dbc1d092f3adb91429f634fe532b95f8076aedb5b2f1685d39f2efab",
}


def docker(*args):
    return subprocess.check_output(["docker", *args], text=True).strip()


def inspect_stall(container):
    # Read only the state and size of performance-data files for this test's child JVMs.
    script = r"""
    for p in /proc/[0-9]*; do
        case "$(tr '\000' ' ' < "$p/cmdline" 2>/dev/null)" in
            *MonitorVmStartTerminate*) ;;
            *) continue;;
        esac
        [ "$(cat "$p/comm" 2>/dev/null)" = java ] || continue
        awk '/^Pid:|^State:/{print}' "$p/status"
        found=0
        for f in /tmp/hsperfdata_*/"${p##*/}"; do
            [ -f "$f" ] || continue
            stat -c 'perfdata inode=%i size=%s mode=%a' "$f"
            found=1
        done
        [ "$found" -ne 0 ] || echo 'perfdata missing'
    done
    """
    result = subprocess.run(["docker", "exec", container, "sh", "-c", script],
                            capture_output=True, text=True)
    return {"exit": result.returncode, "state": result.stdout.splitlines()[:100]}


def run(runtime, release, iteration):
    name = f"{runtime}-{release}-{iteration}"
    jtwork = WORK / name
    jtwork.mkdir()
    args = ["create", "--runtime", runtime, "--network", "none",
            "--volume", f"{jtwork}:/jtwork"]
    if release == "patched":
        args.extend(["--volume", f"{WORK / CASE.name}:{INSTALLED}:ro"])
    args.extend([IMAGE, "jtreg", "-agentvm", "-dir:/root/jdk/test/jdk", "-w:/jtwork",
                 "-noreport", "-timeoutFactor:5", "-verbose:all", "-tl:200", str(CASE)])
    container = docker(*args)
    assert re.fullmatch(r"[0-9a-f]{64}", container)
    receipt = {"runtime": runtime, "source": release, "sha256": RELEASES[release],
               "iteration": iteration, "case": str(CASE)}
    try:
        assert docker("inspect", "--format={{.HostConfig.Runtime}}", container) == runtime
        docker("start", container)
        with subprocess.Popen(["docker", "wait", container], stdout=subprocess.PIPE, text=True) as wait:
            try:
                status, _ = wait.communicate(timeout=55)
            except subprocess.TimeoutExpired:
                receipt["55sObservation"] = inspect_stall(container)
                status, _ = wait.communicate(timeout=1100)
            receipt["exit"] = int(status)
        record = jtwork / CASE.with_suffix(".jtr")
        if record.exists():
            text = record.read_text(errors="replace")
        else:
            text = docker("logs", container)
        receipt["passed"] = "execStatus=Passed." in text
        receipt["starts"] = text.count("RELEASED started (id=")
        receipt["terminations"] = text.count("RELEASED terminated (id=")
        receipt["testEvents"] = [
            line[:400] for line in text.splitlines()
            if any(word in line for word in ("releaseStarted", "releaseTerminated", "RELEASED ",
                                             "Could not attach", "TEST RESULT", "Test results:",
                                             "Exception", "Error", "Compilation failed", "Timed out"))
        ][:360]
    finally:
        subprocess.run(["docker", "rm", "-f", container], stdout=subprocess.DEVNULL, check=False)
        (WORK / "receipt" / f"{name}.json").write_text(json.dumps(receipt, indent=2) + "\n")
    summary = {k: v for k, v in receipt.items() if k not in ("testEvents", "55sObservation")}
    print(json.dumps(summary), flush=True)
    return receipt["exit"] == 0 and receipt["passed"] and receipt["starts"] == receipt["terminations"] == 10


def main():
    assert docker("run", "--rm", "--runtime=runc", IMAGE, "sha256sum", str(INSTALLED)).split()[0] == RELEASES["21.0.3"]
    (WORK / "receipt").mkdir()
    source = WORK / CASE.name
    source.write_bytes(subprocess.check_output(
        ["docker", "run", "--rm", "--network", "none", IMAGE, "cat", str(INSTALLED)]
    ))
    assert hashlib.sha256(source.read_bytes()).hexdigest() == RELEASES["21.0.3"]
    patch = Path("images/runtimes/java21/monitor-attach-cause.patch")
    with patch.open("rb") as stream:
        subprocess.run(["patch", "--fuzz=0", "--no-backup-if-mismatch", source],
                       stdin=stream, check=True)
    RELEASES["patched"] = hashlib.sha256(source.read_bytes()).hexdigest()
    version = subprocess.run(["docker", "run", "--rm", "--runtime=runc", IMAGE, "java", "-version"],
                             capture_output=True, text=True, check=True)
    (WORK / "receipt" / "runtime.txt").write_text(version.stdout + version.stderr)
    outcomes = [run("runc", release, 1) for release in ("21.0.3", "patched")]
    if not all(outcomes):
        raise SystemExit("The monitor tests did not both observe ten starts and ten terminations")


if __name__ == "__main__":
    main()
