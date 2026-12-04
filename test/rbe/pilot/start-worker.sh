#!/bin/bash
set -euo pipefail

exec /usr/bin/python3 - <<'PY'
import base64
import fcntl
import json
import os
from pathlib import Path
import re
import stat
import subprocess
from urllib.request import Request, urlopen

METADATA = "http://metadata.google.internal/computeMetadata/v1"
EXECUTOR = Path("/usr/local/bin/buildbuddy-executor")


def read(url, headers):
    with urlopen(Request(url, headers=headers), timeout=15) as response:
        return response.read()


def metadata(path):
    return read(f"{METADATA}/{path}", {"Metadata-Flavor": "Google"}).decode()


pool = metadata("instance/attributes/gvisor-rbe-pool")
secret = metadata("instance/attributes/gvisor-rbe-key-version")
if not re.fullmatch(r"projects/[^/]+/secrets/[^/]+/versions/[1-9][0-9]*", secret):
    raise SystemExit("Executor key must name a numbered Secret Manager version")
if not EXECUTOR.is_file() or not os.access(EXECUTOR, os.X_OK):
    raise SystemExit("The pinned VM image must provide buildbuddy-executor")

if pool == "gvisor-kvm":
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
elif pool == "gvisor-gpu":
    subprocess.run(["nvidia-smi", "-L"], check=True, timeout=30)
    Path("/var/run/cdi").mkdir(parents=True, exist_ok=True)
    subprocess.run(
        ["nvidia-ctk", "cdi", "generate", "--output=/var/run/cdi/gvisor-nvidia.yaml"],
        check=True,
        timeout=30,
    )
    sample = Path("/opt/gvisor-rbe/vectorAdd")
    if not sample.is_file() or not os.access(sample, os.X_OK):
        raise SystemExit("The pinned GPU VM image must provide vectorAdd")
    oci = {
        "cdi_devices": ["nvidia.com/gpu=all"],
        "mounts": [{
            "type": "bind",
            "source": str(sample),
            "destination": str(sample),
            "options": ["bind", "ro", "nosuid", "nodev"],
        }],
    }
else:
    raise SystemExit(f"Unknown executor pool {pool!r}")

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
            "app_target": "grpcs://remote.buildbuddy.io",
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
PY
