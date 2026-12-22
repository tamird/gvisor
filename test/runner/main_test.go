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

package main

import (
	"context"
	"errors"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"gvisor.dev/gvisor/pkg/sentry/limits"
	"gvisor.dev/gvisor/pkg/state"
	"gvisor.dev/gvisor/pkg/state/statefile"
	"gvisor.dev/gvisor/pkg/test/testutil"

	_ "gvisor.dev/gvisor/runsc/cli/sentrycli"
)

func TestPrintCheckpointDir(t *testing.T) {
	if err := testutil.ConfigureExePath(); err != nil {
		t.Fatalf("ConfigureExePath: %v", err)
	}

	for _, tc := range []struct {
		name        string
		graphEngine bool
	}{
		{name: "graph", graphEngine: true},
		{name: "wire", graphEngine: false},
	} {
		t.Run(tc.name, func(t *testing.T) {
			prev := state.GraphEngineEnabled()
			state.EnableGraphEngine(tc.graphEngine)
			defer state.EnableGraphEngine(prev)

			root := t.TempDir()
			validDir := filepath.Join(root, "state.0")
			if err := os.MkdirAll(validDir, 0755); err != nil {
				t.Fatalf("MkdirAll: %v", err)
			}
			f, err := os.Create(filepath.Join(validDir, checkpointFile))
			if err != nil {
				t.Fatalf("os.Create: %v", err)
			}
			w, err := statefile.NewWriter(f, nil, map[string]string{"phase": "autosave"})
			if err != nil {
				f.Close()
				t.Fatalf("statefile.NewWriter: %v", err)
			}
			ls := limits.NewLimitSet()
			ls.SetUnchecked(limits.NumberOfFiles, limits.Limit{Cur: 2048, Max: 8192})
			if _, err := state.Save(context.Background(), w, ls); err != nil {
				w.Close()
				t.Fatalf("state.Save: %v", err)
			}
			if err := w.Close(); err != nil {
				t.Fatalf("writer Close: %v", err)
			}

			emptyDir := filepath.Join(root, "state.1")
			if err := os.MkdirAll(emptyDir, 0755); err != nil {
				t.Fatalf("MkdirAll empty: %v", err)
			}
			ef, err := os.Create(filepath.Join(emptyDir, checkpointFile))
			if err != nil {
				t.Fatalf("os.Create empty: %v", err)
			}
			ef.Close()

			printCheckpointDir(validDir)
			printCheckpointDir(emptyDir)

			txtBytes, err := os.ReadFile(validDir + ".txt")
			if err != nil {
				t.Fatalf("ReadFile(.txt): %v", err)
			}
			txt := string(txtBytes)
			if !strings.Contains(txt, "phase:autosave") || !strings.Contains(txt, "LimitSet") || !strings.Contains(txt, "8192") {
				t.Errorf(".txt output missing expected metadata or state:\n%s", txt)
			}

			htmlBytes, err := os.ReadFile(validDir + ".html")
			if err != nil {
				t.Fatalf("ReadFile(.html): %v", err)
			}
			html := string(htmlBytes)
			if !strings.Contains(html, "LimitSet") || !strings.Contains(html, "8192") {
				t.Errorf(".html output missing expected state:\n%s", html)
			}

			for _, ext := range []string{".txt", ".html"} {
				if _, err := os.Stat(emptyDir + ext); !os.IsNotExist(err) {
					t.Errorf("unexpected %s created for empty checkpoint dir (err=%v)", emptyDir+ext, err)
				}
			}
		})
	}
}

func TestScanRunscLogs(t *testing.T) {
	dir := t.TempDir()
	race := strings.Join([]string{
		"==================",
		"WARNING: DATA RACE",
		"Read at 0x00c000123456 by goroutine 7:",
		"  gvisor.dev/gvisor/pkg/sentry/kernel.(*FDTable).GetLastFd()",
		"==================",
	}, "\n")
	logs := map[string]string{
		"runsc.log.boot.txt": strings.Join([]string{
			"I1221 12:00:00.000000       1 main.go:1] Starting",
			race,
			"W1221 12:00:00.000000       1 main.go:1] Unexpected warning",
			"W1221 12:00:00.000000       1 main.go:1] Pass-through networking enabled",
		}, "\n"),
		"runsc.log.gofer.txt": strings.Join([]string{
			"I1221 12:00:00.000000       1 main.go:1] Starting",
			"==================",
			"WARNING: DATA RACE",
			"Write at 0x00c000123456 by goroutine 8:",
		}, "\n"),
	}
	for name, contents := range logs {
		if err := os.WriteFile(filepath.Join(dir, name), []byte(contents+"\n"), 0644); err != nil {
			t.Fatalf("WriteFile: %v", err)
		}
	}

	warnings, races, err := scanRunscLogs(dir)
	if err != nil {
		t.Fatalf("scanRunscLogs: %v", err)
	}
	if len(warnings) != 1 || !strings.Contains(warnings[0], "Unexpected warning") {
		t.Errorf("got warnings %q, want only the unexpected warning", warnings)
	}
	if len(races) != 2 {
		t.Fatalf("got %d races, want 2: %q", len(races), races)
	}
	if want := filepath.Join(dir, "runsc.log.boot.txt") + ":\n" + race; races[0] != want {
		t.Errorf("got race report %q, want %q", races[0], want)
	}
	if !strings.Contains(races[1], "Write at 0x00c000123456 by goroutine 8:") {
		t.Errorf("got truncated race report %q, want the lines after the warning", races[1])
	}
}

func TestCheckRunscLogs(t *testing.T) {
	testErr := errors.New("test failed")
	for _, tc := range []struct {
		name     string
		logs     string
		noLogDir bool
		testErr  error
		want     []string
		wantKept bool
	}{
		{name: "pass", logs: "I1221 12:00:00.000000       1 main.go:1] Starting\n"},
		{name: "fail", logs: "I1221 12:00:00.000000       1 main.go:1] Starting\n", testErr: testErr, want: []string{"test failed"}, wantKept: true},
		{name: "race", logs: "==================\nWARNING: DATA RACE\n==================\n", want: []string{"1 data race(s) found"}, wantKept: true},
		{name: "fail and race", logs: "==================\nWARNING: DATA RACE\n==================\n", testErr: testErr, want: []string{"test failed", "1 data race(s) found"}, wantKept: true},
		{name: "warning", logs: "W1221 12:00:00.000000       1 main.go:1] Unexpected warning\n", want: []string{"warnings found"}, wantKept: true},
		{name: "fail without logs", noLogDir: true, testErr: testErr, want: []string{"test failed"}, wantKept: true},
		{name: "pass without logs", noLogDir: true, want: []string{"no such file or directory"}, wantKept: true},
	} {
		t.Run(tc.name, func(t *testing.T) {
			testLogDir := filepath.Join(t.TempDir(), "test")
			runscLogDir := filepath.Join(testLogDir, "logs")
			if err := os.MkdirAll(testLogDir, 0755); err != nil {
				t.Fatalf("MkdirAll: %v", err)
			}
			if !tc.noLogDir {
				if err := os.MkdirAll(runscLogDir, 0755); err != nil {
					t.Fatalf("MkdirAll: %v", err)
				}
				if err := os.WriteFile(filepath.Join(runscLogDir, "runsc.log.boot.txt"), []byte(tc.logs), 0644); err != nil {
					t.Fatalf("WriteFile: %v", err)
				}
			}

			err := checkRunscLogs(tc.testErr, testLogDir, runscLogDir)
			if len(tc.want) == 0 && err != nil {
				t.Errorf("checkRunscLogs: got %v, want nil", err)
			}
			for _, want := range tc.want {
				if err == nil || !strings.Contains(err.Error(), want) {
					t.Errorf("checkRunscLogs: got %v, want an error containing %q", err, want)
				}
			}
			if tc.testErr != nil && !errors.Is(err, tc.testErr) {
				t.Errorf("checkRunscLogs: got %v, want it to wrap %v", err, tc.testErr)
			}
			_, statErr := os.Stat(testLogDir)
			if kept := statErr == nil; kept != tc.wantKept {
				t.Errorf("test log directory kept: got %t, want %t", kept, tc.wantKept)
			}
		})
	}
}
