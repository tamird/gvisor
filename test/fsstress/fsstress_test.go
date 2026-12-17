// Copyright 2021 The gVisor Authors.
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

package fsstress

import (
	"archive/tar"
	"context"
	"encoding/json"
	"flag"
	"io"
	"math/rand"
	"os"
	"strconv"
	"strings"
	"testing"

	"github.com/containerd/containerd/v2/pkg/archive"
	"github.com/containerd/containerd/v2/pkg/archive/compression"
	"gvisor.dev/gvisor/pkg/test/testutil"
	"gvisor.dev/gvisor/sandboxexec/sandbox"
)

var imagePath = flag.String("image", "", "fsstress image archive runfile")

// unpackRootfs applies the layers in manifest order. Their order in the
// Docker save archive is independent of their order in the image.
func unpackRootfs(t *testing.T, path string) string {
	t.Helper()
	f, err := os.Open(path)
	if err != nil {
		t.Fatal(err)
	}
	defer f.Close()

	root := t.TempDir()
	entries := make(map[string]*io.SectionReader)
	reader := tar.NewReader(f)
	for {
		header, err := reader.Next()
		if err == io.EOF {
			break
		}
		if err != nil {
			t.Fatal(err)
		}
		offset, err := f.Seek(0, io.SeekCurrent)
		if err != nil {
			t.Fatal(err)
		}
		entries[header.Name] = io.NewSectionReader(f, offset, header.Size)
	}

	var manifest []struct {
		Layers []string
	}
	if entries["manifest.json"] == nil {
		t.Fatal("image archive is missing manifest.json")
	}
	if err := json.NewDecoder(entries["manifest.json"]).Decode(&manifest); err != nil {
		t.Fatal(err)
	}
	if len(manifest) != 1 {
		t.Fatalf("image archive has %d manifests, want 1", len(manifest))
	}
	for _, name := range manifest[0].Layers {
		layer := entries[name]
		if layer == nil {
			t.Fatalf("image archive is missing layer %q", name)
		}
		stream, err := compression.DecompressStream(layer)
		if err != nil {
			t.Fatalf("decompress layer %q: %v", name, err)
		}
		_, err = archive.Apply(t.Context(), root, stream)
		closeErr := stream.Close()
		if err != nil {
			t.Fatalf("apply layer %q: %v", name, err)
		}
		if closeErr != nil {
			t.Fatalf("close layer %q: %v", name, closeErr)
		}
	}
	return root
}

func checkGuestMount(t *testing.T, sb *sandbox.Sandbox, target, wantMount, wantFS string) {
	t.Helper()
	result, err := sb.Exec(t.Context(), []string{"/bin/cat", "/proc/self/mountinfo"})
	if err != nil {
		t.Fatal(err)
	}
	if result.ExitCode != 0 {
		t.Fatalf("read guest mountinfo: exit %d: %s", result.ExitCode, result.Stderr)
	}
	var mountpoint, filesystem string
	for line := range strings.SplitSeq(result.Stdout, "\n") {
		mount, fs, found := strings.Cut(line, " - ")
		fields := strings.Fields(mount)
		if !found || len(fields) < 5 {
			continue
		}
		point := fields[4]
		if point != "/" && point != target && !strings.HasPrefix(target, point+"/") {
			continue
		}
		if len(point) >= len(mountpoint) {
			mountpoint = point
			filesystem, _, _ = strings.Cut(fs, " ")
		}
	}
	if mountpoint != wantMount || filesystem != wantFS {
		t.Fatalf("guest path %q uses %q at %q, want %q at %q", target, filesystem, mountpoint, wantFS, wantMount)
	}
}

func TestFsstress(t *testing.T) {
	if *imagePath == "" {
		t.Fatal("the -image flag must name the fsstress image archive")
	}
	if os.Getenv(sandbox.RunscPathEnvVar) == "" {
		runsc, err := testutil.FindRunsc()
		if err != nil {
			t.Fatal(err)
		}
		t.Setenv(sandbox.RunscPathEnvVar, runsc)
	}
	image, err := testutil.FindFile(*imagePath)
	if err != nil {
		t.Fatal(err)
	}

	for _, name := range []string{"Gofer", "GoferShared", "Tmpfs"} {
		t.Run(name, func(t *testing.T) {
			target, operations := "/test", "500"
			mountpoint, filesystem := "/", "overlay"
			var mounts []sandbox.Mount
			switch name {
			case "GoferShared":
				mountpoint, filesystem = target, "9p"
				mounts = append(mounts, sandbox.Mount{
					Type: sandbox.MountTypeBind, Source: t.TempDir(), Destination: target,
				})
			case "Tmpfs":
				target, operations = "/tmp", "5000"
				mountpoint, filesystem = target, "tmpfs"
				mounts = append(mounts, sandbox.Mount{
					Type: sandbox.MountTypeTmpfs, Source: "tmpfs", Destination: target,
				})
			}
			sb, err := sandbox.New(t.Context(),
				sandbox.WithRootfs(unpackRootfs(t, image), false),
				sandbox.WithoutHostBinaryMounts(),
				sandbox.WithMount(mounts...),
			)
			if err != nil {
				t.Fatal(err)
			}
			t.Cleanup(func() {
				if err := sb.Close(context.Background()); err != nil {
					t.Error(err)
				}
			})
			checkGuestMount(t, sb, target, mountpoint, filesystem)
			seed := strconv.FormatUint(uint64(rand.Uint32()), 10)
			args := []string{"/run.sh", "-d", target, "-n", operations, "-p", "20", "-s", seed, "-X"}
			t.Log(args)
			result, err := sb.Exec(t.Context(), args)
			if err != nil {
				t.Fatal(err)
			}
			// fsstress can print cleanup errors without returning an error.
			if result.ExitCode != 0 || result.Stdout != "" || result.Stderr != "" {
				t.Fatalf("fsstress exited %d\nstdout: %s\nstderr: %s", result.ExitCode, result.Stdout, result.Stderr)
			}
		})
	}
}
