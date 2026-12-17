// Copyright 2020 The gVisor Authors.
//
// Licensed under the Apache License, Version 2.0 (the "License");
// you may not use this file except in compliance with the License.
// You may obtain a copy of the License at
//
//     http://www.apache.org/licenses/LICENSE-2.0
//
// Unless required by applicable law or agreed to in writing, software
// distributed under the License is distributed on an "AS IS" BASIS,
// WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
// See the License for the specific language governing permissions and
// limitations under the License.

//go:build !false
// +build !false

// Binary runsc implements the OCI runtime interface.
package rbe

import (
	"os"
	"os/exec"
	"testing"

	"gvisor.dev/gvisor/pkg/test/testutil"
)

func TestKVMBoot(t *testing.T) {
	device, err := os.Stat("/dev/kvm")
	if err != nil {
		t.Fatalf("stat /dev/kvm: %v", err)
	}
	if device.Mode()&os.ModeCharDevice == 0 {
		t.Fatalf("/dev/kvm is not a character device (mode %v)", device.Mode())
	}
	t.Log("KVM character device is present")

	runsc, err := testutil.FindRunsc()
	if err != nil {
		t.Fatal(err)
	}
	cmd := exec.CommandContext(t.Context(), runsc, "--debug-log=/dev/stderr", "--rootless", "--platform=kvm", "--network=none",
		"--ignore-cgroups", "do", "/bin/true")
	if out, err := cmd.CombinedOutput(); err != nil {
		t.Fatalf("runsc KVM boot: %v\n%s", err, out)
	}
}
