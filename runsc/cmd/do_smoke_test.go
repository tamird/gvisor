// Copyright 2026 The gVisor Authors.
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

package cmd

import (
	"os"
	"os/exec"
	"testing"

	"gvisor.dev/gvisor/pkg/test/testutil"
)

func TestDoSmoke(t *testing.T) {
	release, ok := os.LookupEnv("GVISOR_SMOKE_RELEASE")
	if !ok {
		t.Fatal("GVISOR_SMOKE_RELEASE is missing")
	}
	runsc, err := testutil.FindFile(release + "/runsc")
	if err != nil {
		t.Fatal(err)
	}
	app, err := testutil.FindFile("test/cmd/test_app/test_app")
	if err != nil {
		t.Fatal(err)
	}
	args := []string{"--root=" + t.TempDir(), "--alsologtostderr", "--debug", "--gvisor-marker-file"}
	switch mode := os.Getenv("GVISOR_SMOKE_MODE"); mode {
	case "rootless", "rootless-no-network":
		if mode == "rootless" && os.Geteuid() == 0 {
			t.Skip("default-network rootless startup requires an unprivileged test user")
		}
		args = append(args, "--TESTONLY-unsafe-nonroot=true", "--rootless")
		if mode == "rootless-no-network" {
			args = append(args, "--network=none")
		}
	case "root":
		if os.Geteuid() != 0 {
			t.Skip("root startup requires a root test user")
		}
	default:
		t.Fatalf("unknown GVISOR_SMOKE_MODE %q", mode)
	}
	args = append(args, "do", "--cwd=/", app, "gvisor-detect")
	cmd := exec.CommandContext(t.Context(), runsc, args...)
	if output, err := cmd.CombinedOutput(); err != nil {
		t.Fatalf("runsc do failed: %v\n%s", err, output)
	}
}
