#!/bin/bash
set -euo pipefail

exec /usr/bin/python3 - <<'PY'
import base64
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import socket
import stat
import subprocess
from tempfile import TemporaryDirectory
import time
from urllib.error import URLError
from urllib.request import Request, urlopen

METADATA = "http://metadata.google.internal/computeMetadata/v1"
EXECUTOR = Path("/usr/local/bin/buildbuddy-executor")
CRUN = Path("/usr/local/bin/crun")
BUILDBUDDY_HOST = "remote.buildbuddy.io"


def read(url, headers):
    with urlopen(Request(url, headers=headers), timeout=15) as response:
        return response.read()


def metadata(path):
    return read(f"{METADATA}/{path}", {"Metadata-Flavor": "Google"}).decode()


def install_binary(path, repository, tag, asset, sha256):
    if path.is_file():
        with path.open("rb") as installed:
            if hashlib.file_digest(installed, "sha256").hexdigest() == sha256:
                path.chmod(0o755)
                return
    url = f"https://github.com/{repository}/releases/download/{tag}/{asset}"
    with TemporaryDirectory(dir=path.parent) as directory:
        binary = Path(directory) / path.name
        for attempt in range(1, 4):
            digest = hashlib.sha256()
            try:
                with urlopen(url, timeout=30) as response, binary.open("wb") as output:
                    while chunk := response.read(1024 * 1024):
                        digest.update(chunk)
                        output.write(chunk)
                break
            except (TimeoutError, URLError) as err:
                if attempt == 3 or (
                    isinstance(err, URLError) and not isinstance(err.reason, TimeoutError)
                ):
                    raise
                print(f"Download timed out for {asset}; retrying", flush=True)
                time.sleep(3)
        if digest.hexdigest() != sha256:
            raise SystemExit(f"SHA-256 mismatch for {asset}")
        binary.chmod(0o755)
        binary.replace(path)


profile = metadata("instance/attributes/gvisor-rbe-profile")
pool = metadata("instance/attributes/gvisor-rbe-pool")
if profile not in ("kvm", "gpu") or not re.fullmatch(f"gvisor-{profile}-[0-9a-f]{{24}}", pool):
    raise SystemExit(f"Invalid executor pool {pool!r} for device profile {profile!r}")
expected_kernel = metadata("instance/attributes/gvisor-rbe-kernel-release")
kernel = os.uname().release
if kernel != expected_kernel:
    raise SystemExit(f"Expected kernel {expected_kernel!r}, found {kernel!r}")

apparmor_profile = "gvisor-rbe-oci"
profile_path = Path("/run/gvisor-rbe-oci.apparmor")
profile_path.write_text(metadata("instance/attributes/gvisor-rbe-aa-policy"))
subprocess.run(
    ["/sbin/apparmor_parser", "--replace", str(profile_path)],
    check=True,
    timeout=30,
)
profiles = Path("/sys/kernel/security/apparmor/profiles").read_text().splitlines()
if f"{apparmor_profile} (enforce)" not in profiles:
    raise SystemExit(f"AppArmor profile {apparmor_profile!r} is not loaded in enforce mode")

executor_sha256 = metadata("instance/attributes/gvisor-rbe-executor-sha256")
if not re.fullmatch(r"[0-9a-f]{64}", executor_sha256):
    raise SystemExit("Executor payload requires a lowercase SHA-256 digest")

secret = metadata("instance/attributes/gvisor-rbe-key-version")
if not re.fullmatch(r"projects/[^/]+/secrets/[^/]+/versions/[1-9][0-9]*", secret):
    raise SystemExit("Executor key must name a numbered Secret Manager version")

if profile == "kvm":
    kvm = Path("/dev/kvm")
    device = kvm.stat()
    if not stat.S_ISCHR(device.st_mode):
        raise SystemExit("/dev/kvm is not a character device")
    with kvm.open("r+b", buffering=0) as handle:
        if fcntl.ioctl(handle, 0xAE00) != 12:  # Linux KVM_GET_API_VERSION.
            raise SystemExit("Unexpected KVM API version")
    oci = {
        "devices": [{
            "path": str(kvm),
            "type": "c",
            "major": os.major(device.st_rdev),
            "minor": os.minor(device.st_rdev),
            "fileMode": 0o600,
            "uid": 0,
            "gid": 0,
        }],
    }
else:
    expected_driver = metadata("instance/attributes/gvisor-rbe-nvidia-driver")
    drivers = subprocess.check_output(
        ["nvidia-smi", "--query-gpu=driver_version", "--format=csv,noheader"],
        text=True,
        timeout=30,
    ).split()
    if not drivers or any(driver != expected_driver for driver in drivers):
        raise SystemExit(f"Expected NVIDIA driver {expected_driver!r}, found {drivers!r}")
    cdi = Path("/run/gvisor-rbe-cdi")
    cdi.mkdir(mode=0o700, exist_ok=True)
    subprocess.run(
        ["nvidia-ctk", "cdi", "generate", f"--output={cdi / 'nvidia.yaml'}"],
        check=True,
        timeout=30,
    )
    oci = {"cdi_devices": ["nvidia.com/gpu=all"], "cdi_spec_dirs": [str(cdi)]}

# BuildBuddy initializes host NAT even when actions use loopback only.
subprocess.run(
    ["iptables", "--wait", "-t", "nat", "-S", "POSTROUTING"],
    check=True,
    stdout=subprocess.DEVNULL,
    timeout=10,
)

with TemporaryDirectory(dir="/run") as mount, TemporaryDirectory(dir=EXECUTOR.parent) as directory:
    subprocess.run(
        ["mount", "-t", "iso9660", "-o", "ro,nodev,nosuid,noexec",
         "/dev/disk/by-id/google-executor-payload", mount],
        check=True,
        timeout=15,
    )
    executable = Path(directory) / EXECUTOR.name
    try:
        shutil.copyfile(Path(mount) / "executor.bin", executable)
    finally:
        subprocess.run(["umount", mount], check=True, timeout=15)
    with executable.open("rb") as binary:
        if hashlib.file_digest(binary, "sha256").hexdigest() != executor_sha256:
            raise SystemExit("Executor payload SHA-256 mismatch")
    executable.chmod(0o755)
    executable.replace(EXECUTOR)

install_binary(
    CRUN, "containers/crun", "1.31", "crun-1.31-linux-amd64",
    "8cacae171bb0e5f9e275adac2eeb2c6ec8c69fdedff7b008eadd8cdd25b0d349",
)
oci.update({
    "runtime": str(CRUN),
    "default_network_mode": "off",
    "apparmor_profile": apparmor_profile,
})

with socket.create_connection((BUILDBUDDY_HOST, 443), timeout=10):
    print(f"{pool}: BuildBuddy TCP reachable", flush=True)

token = json.loads(metadata("instance/service-accounts/default/token"))["access_token"]
payload = json.loads(read(
    f"https://secretmanager.googleapis.com/v1/{secret}:access",
    {"Authorization": f"Bearer {token}"},
))["payload"]
key = base64.b64decode(payload["data"], validate=True).decode().strip()
if not key:
    raise SystemExit("Empty executor key")

# Keep the key off the command line and out of the action filesystem.
work = Path("/var/lib/gvisor-rbe")
work.mkdir(mode=0o700, exist_ok=True)
config = Path("/run/gvisor-rbe-executor.json")
fd = os.open(config, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
with os.fdopen(fd, "w") as output:
    json.dump({
        "executor": {
            "api_key": key,
            "app_target": f"grpcs://{BUILDBUDDY_HOST}",
            "root_directory": str(work / "work"),
            "local_cache_directory": str(work / "cache"),
            "enable_oci": True,
            "default_isolation_type": "oci",
            "oci": oci,
        },
    }, output)
subprocess.run(
    [
        "systemd-run", "--unit=gvisor-rbe-executor", "--property=Type=exec",
        f"--setenv=MY_POOL={pool}", str(EXECUTOR), f"--config_file={config}",
    ],
    check=True,
    timeout=30,
)

# Retain namespace denials through the disposable worker's serial console.
userns_policy = Path("/proc/sys/kernel/apparmor_restrict_unprivileged_userns")
if userns_policy.is_file():
    print(f"{pool}: AppArmor user namespace policy={userns_policy.read_text().strip()}", flush=True)
subprocess.run(
    [
        "systemd-run", "--unit=gvisor-rbe-kernel-audit",
        "--property=StandardOutput=tty", "--property=TTYPath=/dev/ttyS0",
        "journalctl", "--dmesg", "--follow", "--output=cat",
        "--grep", r'(apparmor="DENIED"|SECCOMP).*comm="runsc"',
    ],
    check=True,
    timeout=30,
)

deadline = time.monotonic() + 180
readiness = Request(
    "http://127.0.0.1:8080/readyz",
    headers={"server-type": "prod-buildbuddy-executor"},
)
while time.monotonic() < deadline:
    try:
        with urlopen(readiness, timeout=5):
            print(f"{pool}: executor ready", flush=True)
            break
    except URLError:
        time.sleep(3)
else:
    raise SystemExit(f"{pool}: executor readiness timed out")
PY
