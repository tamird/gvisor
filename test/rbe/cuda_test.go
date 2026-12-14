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
	"bytes"
	"encoding/json"
	"os"
	"os/exec"
	"path/filepath"
	"testing"

	specs "github.com/opencontainers/runtime-spec/specs-go"
	"golang.org/x/sys/unix"
	"gvisor.dev/gvisor/pkg/test/testutil"
)

func TestCUDAVectorAdd(t *testing.T) {
	runsc, err := testutil.FindRunsc()
	if err != nil {
		t.Fatal(err)
	}
	vectorAdd, err := testutil.FindFile("test/rbe/vectorAdd")
	if err != nil {
		t.Fatal(err)
	}
	vectorAdd, err = filepath.Abs(vectorAdd)
	if err != nil {
		t.Fatal(err)
	}

	bundle := t.TempDir()
	spec := specs.Spec{
		Version: specs.Version,
		Root:    &specs.Root{Path: "/", Readonly: true},
		Process: &specs.Process{
			Args: []string{vectorAdd},
			Cwd:  "/",
			Env: []string{
				"PATH=/usr/sbin:/usr/bin:/bin",
				"LD_LIBRARY_PATH=/usr/local/nvidia/lib64:/usr/local/cuda/lib64",
			},
		},
		Mounts: []specs.Mount{
			{Destination: "/proc", Type: "proc", Source: "proc"},
			{Destination: "/dev", Type: "tmpfs", Source: "tmpfs"},
		},
		Linux: &specs.Linux{
			Namespaces: []specs.LinuxNamespace{
				{Type: specs.MountNamespace},
				{Type: specs.PIDNamespace},
				{Type: specs.NetworkNamespace},
			},
		},
	}
	for _, path := range []string{"/dev/nvidia0", "/dev/nvidiactl", "/dev/nvidia-uvm"} {
		var device unix.Stat_t
		if err := unix.Stat(path, &device); err != nil {
			t.Fatalf("stat %s: %v", path, err)
		}
		if device.Mode&unix.S_IFMT != unix.S_IFCHR {
			t.Fatalf("%s is not a character device", path)
		}
		spec.Linux.Devices = append(spec.Linux.Devices, specs.LinuxDevice{
			Path: path, Type: "c",
			Major: int64(unix.Major(uint64(device.Rdev))),
			Minor: int64(unix.Minor(uint64(device.Rdev))),
		})
	}
	config, err := json.Marshal(spec)
	if err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(bundle, "config.json"), config, 0600); err != nil {
		t.Fatal(err)
	}

	cmd := exec.CommandContext(t.Context(), runsc, "--debug-log=/dev/stderr", "--panic-log=/dev/stderr",
		"--rootless", "--root="+filepath.Join(bundle, "state"),
		"--platform=systrap", "--network=none", "--ignore-cgroups", "run", "--bundle="+bundle, "vector-add")
	out, err := cmd.CombinedOutput()
	if err != nil {
		t.Fatalf("runsc CUDA vectorAdd: %v\n%s", err, out)
	}
	if !bytes.Contains(out, []byte("Test PASSED\n")) {
		t.Fatalf("vectorAdd did not report a verified result:\n%s", out)
	}
	t.Logf("vectorAdd output:\n%s", out)
}
