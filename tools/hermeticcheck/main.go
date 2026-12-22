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

// Binary hermeticcheck checks where the spawns of a Bazel build ran.
//
// It reads an execution log that Bazel wrote with
// --execution_log_compact_file. It fails if the log has no spawns, or if a
// spawn:
//
//   - did not run on a remote executor, and did not come from the remote
//     cache;
//   - was not remotable;
//   - ran without the -isolation workload isolation type;
//   - ran on a container image other than -image, unless an -allow flag
//     matches it.
package main

import (
	"bufio"
	"errors"
	"flag"
	"fmt"
	"io"
	"os"
	"os/exec"
	"path/filepath"
	"strings"

	"google.golang.org/protobuf/encoding/protodelim"
	spawnpb "gvisor.dev/gvisor/tools/hermeticcheck/spawn_go_proto"
)

var (
	logPath    = flag.String("log", "", "path to the compact execution log, relative to the directory of \"bazel run\"")
	zstd       = flag.String("zstd", "", "path to the zstd program")
	image      = flag.String("image", "", "the container image that each spawn must run on")
	isolation  = flag.String("isolation", "", "the workload isolation type that each spawn must run with")
	maxReports = flag.Int("max_reports", 20, "number of spawns to report")
	allowed    []allowance
)

func init() {
	flag.Func("allow", "MNEMONIC,LABEL_PREFIX,IMAGE: spawns with this mnemonic, of targets whose labels start with LABEL_PREFIX, may run on IMAGE (repeated)", func(v string) error {
		a, err := parseAllowance(v)
		if err != nil {
			return err
		}
		allowed = append(allowed, a)
		return nil
	})
}

// parseAllowance parses the value of an -allow flag.
func parseAllowance(v string) (allowance, error) {
	f := strings.Split(v, ",")
	if len(f) != 3 || f[0] == "" || f[1] == "" || f[2] == "" {
		return allowance{}, fmt.Errorf("want MNEMONIC,LABEL_PREFIX,IMAGE, got %q", v)
	}
	return allowance{mnemonic: f[0], labelPrefix: f[1], image: f[2]}, nil
}

// allowance lets some spawns run on another container image.
type allowance struct {
	mnemonic    string
	labelPrefix string
	image       string
}

// checker holds what each spawn must satisfy.
type checker struct {
	image     string
	isolation string
	allowed   []allowance
}

// Bazel names the runner of a spawn that ran on a remote executor "remote",
// and that of a spawn whose result came from the remote cache "remote cache
// hit".
var remoteRunners = map[string]bool{
	"remote":           true,
	"remote cache hit": true,
}

// problem returns why s did not run where it should have, or "" if it did.
func (c *checker) problem(s *spawnpb.ExecLogEntry_Spawn) string {
	if !remoteRunners[s.GetRunner()] {
		return fmt.Sprintf("did not run remotely (runner %q)", s.GetRunner())
	}
	if !s.GetRemotable() {
		return "was not remotable"
	}
	var img, iso string
	for _, p := range s.GetPlatform().GetProperties() {
		switch p.GetName() {
		case "container-image":
			img = p.GetValue()
		case "workload-isolation-type":
			iso = p.GetValue()
		}
	}
	if iso != c.isolation {
		return fmt.Sprintf("ran with workload isolation type %q", iso)
	}
	if img == c.image {
		return ""
	}
	for _, a := range c.allowed {
		if s.GetMnemonic() == a.mnemonic && strings.HasPrefix(s.GetTargetLabel(), a.labelPrefix) && img == a.image {
			return ""
		}
	}
	if img == "" {
		return "ran on the default container image of the executor"
	}
	return fmt.Sprintf("ran on container image %q", img)
}

// check reads the decompressed execution log from r and writes a line to w
// for each of the first maxReports spawns that did not run where they
// should have.
func (c *checker) check(r io.Reader, w io.Writer, maxReports int) error {
	br := bufio.NewReader(r)
	opts := protodelim.UnmarshalOptions{MaxSize: -1}
	spawns, bad := 0, 0
	for {
		var e spawnpb.ExecLogEntry
		if err := opts.UnmarshalFrom(br, &e); err == io.EOF {
			break
		} else if err != nil {
			return fmt.Errorf("reading the execution log: %w", err)
		}
		s := e.GetSpawn()
		if s == nil {
			continue
		}
		spawns++
		if p := c.problem(s); p != "" {
			if bad < maxReports {
				fmt.Fprintf(w, "%s %s: %s\n", s.GetTargetLabel(), s.GetMnemonic(), p)
			}
			bad++
		}
	}
	if spawns == 0 {
		return errors.New("the execution log has no spawns")
	}
	if bad > 0 {
		return fmt.Errorf("%d of %d spawns did not run on %s", bad, spawns, c.image)
	}
	return nil
}

// run decompresses the execution log at path with the zstd program, checks
// it with c, and writes the problems to w.
func run(c *checker, zstd, path string, w io.Writer, maxReports int) error {
	cmd := exec.Command(zstd, "--decompress", "--stdout", path)
	cmd.Stderr = w
	out, err := cmd.StdoutPipe()
	if err != nil {
		return err
	}
	if err := cmd.Start(); err != nil {
		return err
	}
	checkErr := c.check(out, w, maxReports)
	// Read the rest, so that zstd does not fail to write it.
	io.Copy(io.Discard, out)
	if err := cmd.Wait(); err != nil {
		return errors.Join(checkErr, fmt.Errorf("decompressing %s: %w", path, err))
	}
	return checkErr
}

func main() {
	flag.Parse()
	if *image == "" || *isolation == "" {
		fmt.Fprintln(os.Stderr, "hermeticcheck: -image and -isolation are required")
		os.Exit(2)
	}
	path := *logPath
	if dir := os.Getenv("BUILD_WORKING_DIRECTORY"); dir != "" && !filepath.IsAbs(path) {
		path = filepath.Join(dir, path)
	}
	c := checker{image: *image, isolation: *isolation, allowed: allowed}
	if err := run(&c, *zstd, path, os.Stderr, *maxReports); err != nil {
		fmt.Fprintf(os.Stderr, "hermeticcheck: %v\n", err)
		os.Exit(1)
	}
}
