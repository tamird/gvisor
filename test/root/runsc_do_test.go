// Copyright 2020 The gVisor Authors.
//
// Licensed under the Apache License, Version 2.0 (the "License");
// you may not use this file except in compliance with the License.
// You may obtain a copy of the License at
//
//     https://www.apache.org/licenses/LICENSE-2.0
//
// Unless required by applicable law or agreed to in writing, software
// distributed under the License is distributed on an "AS IS" BASIS,
// WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
// See the License for the specific language governing permissions and
// limitations under the License.

package root

import (
	"bytes"
	"flag"
	"os"
	"os/exec"
	"path/filepath"
	"syscall"
	"testing"

	"gvisor.dev/gvisor/pkg/test/testutil"
)

var (
	runtimeBin = flag.String("runtime-bin", "", "path to a staged runsc binary")
	releaseDir = flag.String("release-dir", "release", "runfiles directory for the release fileset")
)

func TestRunscDo(t *testing.T) {
	if os.Geteuid() != 0 {
		t.Fatal("runsc do smoke test requires a root test worker")
	}
	runsc := *runtimeBin
	sidecars := os.Getenv("GVISOR_SIDECAR_BINARIES_DIR")
	if runsc == "" {
		var err error
		runsc, err = testutil.FindFile(filepath.Join(*releaseDir, "runsc"))
		if err != nil {
			t.Fatal(err)
		}
		sidecars, err = testutil.FindFile(filepath.Join(*releaseDir, "gvisor-bin"))
		if err != nil {
			t.Fatal(err)
		}
	}
	workload, err := os.Executable()
	if err != nil {
		t.Fatal(err)
	}

	gorace, checkRaces := os.LookupEnv("GORACE")
	for _, tc := range []struct {
		name  string
		flags []string
	}{
		{name: "root"},
		{name: "rootless", flags: []string{"--rootless"}},
		{name: "rootless_no_network", flags: []string{"--rootless", "--network=none"}},
	} {
		t.Run(tc.name, func(t *testing.T) {
			// A rootless child must be able to reach its runtime directory
			// even when the root test worker's TEST_TMPDIR is private.
			dir, err := os.MkdirTemp("/tmp", "runsc-do-")
			if err != nil {
				t.Fatal(err)
			}
			t.Cleanup(func() {
				if err := os.RemoveAll(dir); err != nil {
					t.Error(err)
				}
			})
			args := []string{"--root=" + dir}
			if checkRaces {
				// Keep the Sentry's stderr because it clears its inherited environment.
				args = append(args, "--debug")
			}
			args = append(args, tc.flags...)
			// Run the test binary as a static no-op workload inside the
			// sandbox. The test filter prevents recursive test execution.
			args = append(args, "do", "-cwd", "/", workload, "-test.run=^$")
			cmd := exec.CommandContext(t.Context(), runsc, args...)
			cmd.Env = []string{
				"HOME=" + dir,
				"TMPDIR=" + dir,
				"GVISOR_SIDECAR_BINARIES_DIR=" + sidecars,
			}
			if checkRaces {
				cmd.Env = append(cmd.Env, "GORACE="+gorace)
			}
			if len(tc.flags) != 0 {
				// Under sudo, use the caller that can access the checkout.
				// A remote root worker has no sudo caller.
				const nobody = 65534
				uid := testutil.IntFromEnv("SUDO_UID", nobody)
				gid := testutil.IntFromEnv("SUDO_GID", nobody)
				if uid == 0 {
					uid, gid = nobody, nobody
				}
				if uid < 0 || gid < 0 {
					t.Fatalf("invalid rootless credentials: uid=%d gid=%d", uid, gid)
				}
				if err := os.Chown(dir, uid, gid); err != nil {
					t.Fatal(err)
				}
				cmd.SysProcAttr = &syscall.SysProcAttr{
					Credential: &syscall.Credential{Uid: uint32(uid), Gid: uint32(gid)},
				}
			}
			out, err := cmd.CombinedOutput()
			if err != nil {
				t.Fatalf("runsc %v: %v\n%s", args, err, out)
			}
			if checkRaces && bytes.Contains(out, []byte("WARNING: DATA RACE")) {
				t.Fatalf("race detected in runsc %v:\n%s", args, out)
			}
		})
	}
}
