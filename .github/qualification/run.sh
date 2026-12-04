#!/bin/bash
set -euo pipefail
cloud_probe='
import fcntl
import json
import os
import platform

def probe():
    try:
        with open("/dev/kvm", "r+b", buffering=0) as device:
            # Linux KVM_GET_API_VERSION, _IO(KVMIO, 0x00).
            return {"apiVersion": fcntl.ioctl(device, 0xAE00)}
    except OSError as err:
        return {"errno": err.errno, "error": err.strerror}

print(json.dumps({"architecture": platform.machine(), "uid": os.geteuid(), "kvm": probe()}))
'
python3 -c "$cloud_probe" | tee "$RESULT_DIR/kvm-runner.json"
sudo -n python3 -c "$cloud_probe" | tee "$RESULT_DIR/kvm-root.json"
