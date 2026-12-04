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
import stat
import subprocess
from tempfile import TemporaryDirectory
from urllib.request import Request, urlopen

METADATA = "http://metadata.google.internal/computeMetadata/v1"
EXECUTOR = Path("/usr/local/bin/buildbuddy-executor")
CRUN = Path("/usr/local/bin/crun")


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
        digest = hashlib.sha256()
        with urlopen(url, timeout=30) as response, binary.open("wb") as output:
            while chunk := response.read(1024 * 1024):
                digest.update(chunk)
                output.write(chunk)
        if digest.hexdigest() != sha256:
            raise SystemExit(f"SHA-256 mismatch for {asset}")
        binary.chmod(0o755)
        binary.replace(path)


pool = metadata("instance/attributes/gvisor-rbe-pool")
secret = metadata("instance/attributes/gvisor-rbe-key-version")
if not re.fullmatch(r"projects/[^/]+/secrets/[^/]+/versions/[1-9][0-9]*", secret):
    raise SystemExit("Executor key must name a numbered Secret Manager version")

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

# BuildBuddy initializes host NAT even when actions use loopback only.
subprocess.run(
    ["iptables", "--wait", "-t", "nat", "-S", "POSTROUTING"],
    check=True,
    stdout=subprocess.DEVNULL,
    timeout=10,
)

install_binary(
    EXECUTOR, "buildbuddy-io/buildbuddy", "v2.329.0",
    "executor-enterprise-linux-amd64-static",
    "27c1f9a092693b41a57e4b8ccc941583ff2461f88ffeb64a9b3a6ffc248a9a59",
)
install_binary(
    CRUN, "containers/crun", "1.31", "crun-1.31-linux-amd64",
    "8cacae171bb0e5f9e275adac2eeb2c6ec8c69fdedff7b008eadd8cdd25b0d349",
)
oci.update({"runtime": str(CRUN), "default_network_mode": "off"})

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
