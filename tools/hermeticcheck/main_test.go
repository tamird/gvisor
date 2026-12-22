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
	"bytes"
	"flag"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"testing"

	"google.golang.org/protobuf/encoding/protodelim"
	"google.golang.org/protobuf/encoding/protowire"
	spawnpb "gvisor.dev/gvisor/tools/hermeticcheck/spawn_go_proto"
)

const (
	testImage = "docker://hermetic"
	fullImage = "docker://full"
)

var testChecker = checker{
	image:     testImage,
	isolation: "oci",
	allowed:   []allowance{{mnemonic: "Allowed", labelPrefix: "@@tool+//", image: fullImage}},
}

type spawnOpt func(*spawnpb.ExecLogEntry_Spawn)

func withRunner(r string) spawnOpt {
	return func(s *spawnpb.ExecLogEntry_Spawn) { s.Runner = r }
}

func withImage(img string) spawnOpt {
	return func(s *spawnpb.ExecLogEntry_Spawn) { setProperty(s, "container-image", img) }
}

func withIsolation(iso string) spawnOpt {
	return func(s *spawnpb.ExecLogEntry_Spawn) { setProperty(s, "workload-isolation-type", iso) }
}

func withLabel(l string) spawnOpt {
	return func(s *spawnpb.ExecLogEntry_Spawn) { s.TargetLabel = l }
}

func notRemotable(s *spawnpb.ExecLogEntry_Spawn) { s.Remotable = false }

func setProperty(s *spawnpb.ExecLogEntry_Spawn, name, value string) {
	props := s.Platform.Properties[:0]
	for _, p := range s.Platform.Properties {
		if p.Name != name {
			props = append(props, p)
		}
	}
	if value != "" {
		props = append(props, &spawnpb.Platform_Property{Name: name, Value: value})
	}
	s.Platform.Properties = props
}

// entry returns a length-delimited ExecLogEntry. A spawn that no option
// changes ran remotely on testImage.
func entry(t *testing.T, e *spawnpb.ExecLogEntry) string {
	var b strings.Builder
	if _, err := protodelim.MarshalTo(&b, e); err != nil {
		t.Fatal(err)
	}
	return b.String()
}

func spawnEntry(t *testing.T, mnemonic string, opts ...spawnOpt) string {
	s := &spawnpb.ExecLogEntry_Spawn{
		Args:        []string{"/usr/bin/tool"},
		TargetLabel: "//pkg:target",
		Mnemonic:    mnemonic,
		Runner:      "remote",
		Remotable:   true,
		Platform: &spawnpb.Platform{Properties: []*spawnpb.Platform_Property{
			{Name: "Arch", Value: "amd64"},
			{Name: "container-image", Value: testImage},
			{Name: "workload-isolation-type", Value: "oci"},
		}},
	}
	for _, o := range opts {
		o(s)
	}
	return entry(t, &spawnpb.ExecLogEntry{Id: 42, Type: &spawnpb.ExecLogEntry_Spawn_{Spawn: s}})
}

func fileEntry(t *testing.T) string {
	return entry(t, &spawnpb.ExecLogEntry{Id: 1, Type: &spawnpb.ExecLogEntry_File_{File: &spawnpb.ExecLogEntry_File{Path: "path"}}})
}

// malformedSpawn returns a length-delimited ExecLogEntry whose spawn has a
// platform that is cut short.
func malformedSpawn() string {
	platform := protowire.AppendTag(nil, 3, protowire.BytesType)
	platform = append(platform, 5, 0x0a) // A length of 5, but 1 byte.
	e := protowire.AppendTag(nil, 7, protowire.BytesType)
	e = protowire.AppendBytes(e, platform)
	return string(protowire.AppendBytes(nil, e))
}

func TestCheck(t *testing.T) {
	for _, tc := range []struct {
		name       string
		log        string
		maxReports int
		wantErr    string
		wantOut    string
	}{
		{
			name: "remote and remote cache hits on the image",
			log:  fileEntry(t) + spawnEntry(t, "GoCompilePkg") + spawnEntry(t, "GoLink", withRunner("remote cache hit")),
		},
		{
			name: "allowed spawn",
			log:  spawnEntry(t, "Allowed", withImage(fullImage), withLabel("@@tool+//pkg:tool")),
		},
		{
			name:    "other image",
			log:     spawnEntry(t, "GoCompilePkg") + spawnEntry(t, "Genrule", withImage(fullImage)),
			wantErr: "1 of 2 spawns",
			wantOut: "//pkg:target Genrule: ran on container image \"docker://full\"\n",
		},
		{
			name:    "no image",
			log:     spawnEntry(t, "GoCompilePkg", withImage("")),
			wantErr: "1 of 1 spawns",
			wantOut: "//pkg:target GoCompilePkg: ran on the default container image of the executor\n",
		},
		{
			name:    "allowed mnemonic on no image",
			log:     spawnEntry(t, "Allowed", withImage(""), withLabel("@@tool+//pkg:tool")),
			wantErr: "1 of 1 spawns",
			wantOut: "@@tool+//pkg:tool Allowed: ran on the default container image of the executor\n",
		},
		{
			name:    "allowed mnemonic of another target",
			log:     spawnEntry(t, "Allowed", withImage(fullImage)),
			wantErr: "1 of 1 spawns",
			wantOut: "//pkg:target Allowed: ran on container image \"docker://full\"\n",
		},
		{
			name:    "allowed image and label, other mnemonic",
			log:     spawnEntry(t, "Other", withImage(fullImage), withLabel("@@tool+//pkg:tool")),
			wantErr: "1 of 1 spawns",
			wantOut: "@@tool+//pkg:tool Other: ran on container image \"docker://full\"\n",
		},
		{
			name:    "allowed spawn, other isolation",
			log:     spawnEntry(t, "Allowed", withImage(fullImage), withLabel("@@tool+//pkg:tool"), withIsolation("firecracker")),
			wantErr: "1 of 1 spawns",
			wantOut: "@@tool+//pkg:tool Allowed: ran with workload isolation type \"firecracker\"\n",
		},
		{
			name:    "other isolation",
			log:     spawnEntry(t, "GoCompilePkg", withIsolation("firecracker")),
			wantErr: "1 of 1 spawns",
			wantOut: "//pkg:target GoCompilePkg: ran with workload isolation type \"firecracker\"\n",
		},
		{
			name:    "local spawn",
			log:     spawnEntry(t, "Allowed", withRunner("linux-sandbox")),
			wantErr: "1 of 1 spawns",
			wantOut: "//pkg:target Allowed: did not run remotely (runner \"linux-sandbox\")\n",
		},
		{
			name:    "disk cache hit",
			log:     spawnEntry(t, "GoLink", withRunner("disk cache hit")),
			wantErr: "1 of 1 spawns",
			wantOut: "//pkg:target GoLink: did not run remotely (runner \"disk cache hit\")\n",
		},
		{
			name:    "runner with the remote prefix",
			log:     spawnEntry(t, "GoLink", withRunner("remote-fallback")),
			wantErr: "1 of 1 spawns",
			wantOut: "//pkg:target GoLink: did not run remotely (runner \"remote-fallback\")\n",
		},
		{
			name:    "not remotable",
			log:     spawnEntry(t, "GoLink", withRunner("remote cache hit"), notRemotable),
			wantErr: "1 of 1 spawns",
			wantOut: "//pkg:target GoLink: was not remotable\n",
		},
		{
			name:       "more problems than max reports",
			log:        spawnEntry(t, "A", withImage("")) + spawnEntry(t, "B", withImage("")) + spawnEntry(t, "C", withImage("")),
			maxReports: 2,
			wantErr:    "3 of 3 spawns",
			wantOut: "//pkg:target A: ran on the default container image of the executor\n" +
				"//pkg:target B: ran on the default container image of the executor\n",
		},
		{
			name:    "no spawns",
			log:     fileEntry(t),
			wantErr: "no spawns",
		},
		{
			name:    "truncated",
			log:     spawnEntry(t, "GoLink")[:10],
			wantErr: "reading the execution log",
		},
		{
			name:    "malformed nested message",
			log:     malformedSpawn(),
			wantErr: "reading the execution log",
		},
	} {
		t.Run(tc.name, func(t *testing.T) {
			maxReports := tc.maxReports
			if maxReports == 0 {
				maxReports = 20
			}
			var out strings.Builder
			err := testChecker.check(strings.NewReader(tc.log), &out, maxReports)
			if tc.wantErr == "" && err != nil {
				t.Errorf("check() = %v, want nil", err)
			}
			if tc.wantErr != "" && (err == nil || !strings.Contains(err.Error(), tc.wantErr)) {
				t.Errorf("check() = %v, want an error with %q", err, tc.wantErr)
			}
			if out.String() != tc.wantOut {
				t.Errorf("check() wrote %q, want %q", out.String(), tc.wantOut)
			}
		})
	}
}

func TestParseAllowance(t *testing.T) {
	if got, err := parseAllowance("M,@@repo+//,docker://image"); err != nil || got != (allowance{mnemonic: "M", labelPrefix: "@@repo+//", image: "docker://image"}) {
		t.Errorf("parseAllowance() = %+v, %v", got, err)
	}
	for _, v := range []string{"", "M", "M,L", "M,L,I,X", ",L,I", "M,,I", "M,L,"} {
		if got, err := parseAllowance(v); err == nil {
			t.Errorf("parseAllowance(%q) = %+v, want an error", v, got)
		}
	}
}

var zstdRootpath = flag.String("test_zstd", "", "rootpath of the zstd program")

// zstdPath returns the path of the zstd program in the runfiles of the test.
func zstdPath() string {
	return filepath.Join(os.Getenv("TEST_SRCDIR"), os.Getenv("TEST_WORKSPACE"), *zstdRootpath)
}

// compress returns log compressed with zstd.
func compress(t *testing.T, log string) []byte {
	cmd := exec.Command(zstdPath(), "--compress", "--stdout")
	cmd.Stdin = strings.NewReader(log)
	out, err := cmd.Output()
	if err != nil {
		t.Fatalf("zstd: %v", err)
	}
	return out
}

func TestRun(t *testing.T) {
	dir := t.TempDir()
	write := func(name string, data []byte) string {
		path := filepath.Join(dir, name)
		if err := os.WriteFile(path, data, 0644); err != nil {
			t.Fatal(err)
		}
		return path
	}
	good := compress(t, spawnEntry(t, "GoCompilePkg"))
	bad := compress(t, spawnEntry(t, "Genrule", withImage(fullImage)))
	for _, tc := range []struct {
		name    string
		path    string
		wantErr []string
	}{
		{
			name: "good log",
			path: write("good.zst", good),
		},
		{
			name:    "bad log",
			path:    write("bad.zst", bad),
			wantErr: []string{"1 of 1 spawns"},
		},
		{
			name:    "missing file",
			path:    filepath.Join(dir, "missing.zst"),
			wantErr: []string{"no spawns", "decompressing"},
		},
		{
			name:    "not zstd",
			path:    write("corrupt.zst", []byte("not a zstd stream")),
			wantErr: []string{"no spawns", "decompressing"},
		},
		{
			name:    "truncated zstd",
			path:    write("truncated.zst", good[:len(good)-4]),
			wantErr: []string{"decompressing"},
		},
	} {
		t.Run(tc.name, func(t *testing.T) {
			var out bytes.Buffer
			err := run(&testChecker, zstdPath(), tc.path, &out, 20)
			if len(tc.wantErr) == 0 && err != nil {
				t.Errorf("run() = %v, want nil; output:\n%s", err, out.String())
			}
			if len(tc.wantErr) != 0 && err == nil {
				t.Errorf("run() = nil, want an error with %q", tc.wantErr)
			}
			for _, want := range tc.wantErr {
				if err != nil && !strings.Contains(err.Error(), want) {
					t.Errorf("run() = %v, want an error with %q", err, want)
				}
			}
		})
	}
}
