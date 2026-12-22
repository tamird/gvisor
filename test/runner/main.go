// Copyright 2018 The gVisor Authors.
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

// Binary syscall_test_runner runs the syscall test suites in gVisor
// containers and on the host platform.
package main

import (
	"bufio"
	"bytes"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"net/url"
	"os"
	"os/exec"
	"os/signal"
	"path/filepath"
	"regexp"
	"slices"
	"strings"
	"sync/atomic"
	"syscall"
	"testing"
	"time"

	"github.com/creack/pty"
	"github.com/moby/sys/capability"
	specs "github.com/opencontainers/runtime-spec/specs-go"
	"golang.org/x/sys/unix"
	"gvisor.dev/gvisor/pkg/hostos"
	"gvisor.dev/gvisor/pkg/log"
	"gvisor.dev/gvisor/pkg/sentry/seccheck"
	"gvisor.dev/gvisor/pkg/state/statefile"
	"gvisor.dev/gvisor/pkg/test/testutil"
	"gvisor.dev/gvisor/runsc/specutils"
	"gvisor.dev/gvisor/test/runner/gtest"
	"gvisor.dev/gvisor/test/trace/config"
	"gvisor.dev/gvisor/test/uds"
)

var (
	debug              = flag.Bool("debug", false, "enable debug logs")
	hostNofile         = flag.Uint64("host-nofile", 0, "minimum host descriptor limit required by the test (zero preserves the inherited limit)")
	oneSandbox         = flag.Bool("one-sandbox", false, "run all test cases in one sandbox")
	strace             = flag.Bool("strace", false, "enable strace logs")
	platform           = flag.String("platform", "ptrace", "platform to run on")
	platformSupport    = flag.String("platform-support", "", "String passed to the test as GVISOR_PLATFORM_SUPPORT environment variable. Used to determine which syscall tests are expected to work with the current platform.")
	network            = flag.String("network", "none", "network stack to run on (sandbox, host, none)")
	limitPorts         = flag.Bool("limit-ephemeral-ports", false, "constrain the private network namespace's ephemeral port range for exhaustion tests")
	useTmpfs           = flag.Bool("use-tmpfs", false, "mounts tmpfs for /tmp")
	fusefs             = flag.Bool("fusefs", false, "mounts a fusefs for /tmp")
	fileAccess         = flag.String("file-access", "exclusive", "mounts root in exclusive or shared mode")
	overlay            = flag.Bool("overlay", false, "wrap filesystem mounts with writable tmpfs overlay")
	container          = flag.Bool("container", false, "run tests in their own namespaces (user ns, network ns, etc), pretending to be root. Implicitly enabled if network=host, or if using network namespaces")
	setupContainerPath = flag.String("setup-container", "", "path to setup_container binary (for use with --container)")
	trace              = flag.Bool("trace", false, "enables all trace points")
	directfs           = flag.Bool("directfs", false, "enables directfs (for all gofer mounts)")

	addHostUDS       = flag.Bool("add-host-uds", false, "expose a tree of UDS to test communication with the host")
	addHostConnector = flag.Bool("add-host-connector", false, "create goroutines that connect to bound UDS that will be created by sandbox")
	addHostFIFO      = flag.Bool("add-host-fifo", false, "expose a tree of FIFO to test communication with the host")
	addHostRandom    = flag.Bool("add-host-random", false, "bind the host /dev/random at its usual path")
	addHostTTY       = flag.Bool("add-host-tty", false, "expose the host's TTY at /dev/tty")
	addHostVFIO      = flag.Bool("add-host-vfio", false, "expose the VFIO group named by TEST_VFIO_GROUP")
	ioUring          = flag.Bool("iouring", false, "Enables IO_URING API for asynchronous I/O")
	leakCheck        = flag.Bool("leak-check", false, "check for reference leaks")
	waitForPid       = flag.Duration("delay-for-debugger", 0, "Print out the sandbox PID and wait for the specified duration to start the test. This is useful for attaching a debugger to the runsc-sandbox process.")
	save             = flag.Bool("save", false, "enables save restore")
	saveResume       = flag.Bool("save-resume", false, "enables save resume")
	nftables         = flag.Bool("nftables", false, "enables nftables")
	kvmUseCPUNums    = flag.Bool("kvm-use-cpu-nums", false, "use cpu numbers in kvm platform")
	inSandboxCgroup  = flag.String("in-sandbox-cgroup", "v1", "cgroup setup to use inside the sandbox (v1 or v2)")
	release          = flag.String("release", "", "runfiles path of a release layout whose runsc and sidecars to use; overrides --runsc and the RUNTIME and GVISOR_SIDECAR_BINARIES_DIR environment variables")
)

const (
	// Environment variable used by platform_util.cc to determine platform capabilities.
	platformSupportEnvVar = "GVISOR_PLATFORM_SUPPORT"

	// checkpointFile is the name of the checkpoint/save state file.
	checkpointFile = "checkpoint.img"

	// hostPTYGuestFD is the FD number used for the host PTY in tests.
	hostPTYGuestFD = 100

	// hostPTYHostFD is the FD number on the host that is passed to the sandbox.
	// FDs passed via ExtraFiles start at 3.
	hostPTYHostFD = 3
)

// getSetupContainerPath returns the path to the setup_container binary.
func getSetupContainerPath() string {
	if *setupContainerPath != "" {
		return *setupContainerPath
	}
	setupContainer, err := testutil.FindFile("test/runner/setup_container/setup_container")
	if err != nil {
		fatalf("cannot find setup_container: %v", err)
	}
	return setupContainer
}

func runscCommand(args ...string) *exec.Cmd {
	cmd := exec.Command(specutils.ExePath, args...)
	cmd.Env = append(os.Environ(), "GOMAXPROCS=2")
	return cmd
}

// wrapInSetupContainer configures the already-owned namespaces before exec.
func wrapInSetupContainer(cmd *exec.Cmd) {
	cmd.Path = getSetupContainerPath()
	args := []string{cmd.Path}
	if *limitPorts {
		args = append(args, "--limit-ephemeral-ports")
	}
	cmd.Args = append(args, cmd.Args...)
}

func removeShardAndXMLEnvVars(env []string, tc *gtest.TestCase) []string {
	// Remove shard env variables so that the gunit binary does not try to
	// interpret them.
	excludeVars := []string{"TEST_SHARD_INDEX", "TEST_TOTAL_SHARDS", "GTEST_SHARD_INDEX", "GTEST_TOTAL_SHARDS"}
	if !*oneSandbox {
		// When running multiple sandboxes/sub-processes, strip any existing XML output variables to
		// ensure the sub-processes do not repeatedly overwrite the shared location.
		excludeVars = append(excludeVars, "XML_OUTPUT_FILE", "GUNIT_OUTPUT", "GTEST_OUTPUT")
	}
	env = filterEnv(env, excludeVars)
	if !*oneSandbox {
		// Provide a dynamically generated, unique output file path for each test case execution
		// so their individual C++ metadata and results are preserved. They will be collated later.
		if origXML, ok := unix.Getenv("XML_OUTPUT_FILE"); ok && len(origXML) > 0 {
			safeName := url.PathEscape(tc.FullName())
			env = append(env, fmt.Sprintf("XML_OUTPUT_FILE=%s.%s%s", origXML, safeName, uniqueXMLSuffix))
		}
	}
	return env
}

// addHostKernelVersionEnv adds the GVISOR_HOST_KERNEL_VERSION environment variable to env.
func addHostKernelVersionEnv(env []string) []string {
	if hostVer, err := hostos.KernelVersion(); err == nil {
		env = append(env, "GVISOR_HOST_KERNEL_VERSION="+hostVer.String())
	} else {
		log.Warningf("Failed to get host kernel version: %v", err)
	}
	return env
}

// runTestCaseNative runs the test case directly on the host machine.
func runTestCaseNative(testBin string, tc *gtest.TestCase, args []string, t *testing.T) {
	// These tests might be running in parallel, so make sure they have a
	// unique test temp dir.
	tmpDir, err := os.MkdirTemp(testutil.TmpDir(), "")
	if err != nil {
		t.Fatalf("could not create temp dir: %v", err)
	}
	defer os.RemoveAll(tmpDir)

	// Replace TEST_TMPDIR in the current environment with something
	// unique.
	env := os.Environ()
	newEnvVar := "TEST_TMPDIR=" + tmpDir
	var found bool
	for i, kv := range env {
		if strings.HasPrefix(kv, "TEST_TMPDIR=") {
			env[i] = newEnvVar
			found = true
			break
		}
	}
	if !found {
		env = append(env, newEnvVar)
	}
	env = removeShardAndXMLEnvVars(env, tc)
	env = addHostKernelVersionEnv(env)

	if *addHostUDS {
		socketDir, cleanup, err := uds.CreateBoundUDSTree("/tmp")
		if err != nil {
			t.Fatalf("failed to create socket tree: %v", err)
		}
		defer cleanup()

		env = append(env, "TEST_UDS_TREE="+socketDir)
		// On Linux, the concept of "attach" location doesn't exist.
		// Just pass the same path to make these tests identical.
		env = append(env, "TEST_UDS_ATTACH_TREE="+socketDir)
	}

	if *addHostConnector {
		connectorDir, cleanup, err := uds.CreateSocketConnectors("/tmp")
		if err != nil {
			t.Fatalf("failed to create socket connectors: %v", err)
		}
		defer cleanup()

		env = append(env, "TEST_CONNECTOR_TREE="+connectorDir)
	}

	if *addHostFIFO {
		pipeDir, cleanup, err := uds.CreateFifoTree("/tmp")
		if err != nil {
			t.Fatalf("failed to create pipe tree: %v", err)
		}
		defer cleanup()

		env = append(env, "TEST_FIFO_TREE="+pipeDir)
		// On Linux, the concept of "attach" location doesn't exist.
		// Just pass the same path to make these tests identical.
		env = append(env, "TEST_FIFO_ATTACH_TREE="+pipeDir)
	}

	if *platformSupport != "" {
		env = append(env, fmt.Sprintf("%s=%s", platformSupportEnvVar, *platformSupport))
	}

	var hostTTYFile *os.File
	if *addHostTTY {
		ptmx, pts, err := pty.Open()
		if err != nil {
			t.Fatalf("failed to open pty: %v", err)
		}
		defer ptmx.Close()
		defer pts.Close()
		hostTTYFile = pts
		// Passed as first extra file, so it will be FD hostPTYHostFD.
		env = append(env, fmt.Sprintf("TEST_HOST_PTY_FD=%d", hostPTYHostFD))
	}

	args = append(args, gtest.TestFlags...)
	log.Infof("Executing: %v", append([]string{testBin}, args...))
	cmd := exec.Command(testBin, args...)
	if hostTTYFile != nil {
		cmd.ExtraFiles = append(cmd.ExtraFiles, hostTTYFile)
	}
	cmd.Env = env
	cmd.Stdout = os.Stdout
	cmd.Stderr = os.Stderr
	cmd.SysProcAttr = &unix.SysProcAttr{}

	if specutils.HasCapabilities(capability.CAP_SYS_ADMIN) {
		cmd.SysProcAttr.Cloneflags |= unix.CLONE_NEWUTS
	}

	if specutils.HasCapabilities(capability.CAP_NET_ADMIN) {
		cmd.SysProcAttr.Cloneflags |= unix.CLONE_NEWNET
	}

	if *container || (cmd.SysProcAttr.Cloneflags&unix.CLONE_NEWNET != 0) {
		wrapInSetupContainer(cmd)
		cmd.SysProcAttr.Cloneflags |= unix.CLONE_NEWUSER | unix.CLONE_NEWNET | unix.CLONE_NEWIPC | unix.CLONE_NEWUTS | unix.CLONE_NEWNS
		// Set current user/group as root inside the namespace.
		cmd.SysProcAttr.UidMappings = []syscall.SysProcIDMap{
			{ContainerID: 0, HostID: os.Getuid(), Size: 1},
		}
		cmd.SysProcAttr.GidMappings = []syscall.SysProcIDMap{
			{ContainerID: 0, HostID: os.Getgid(), Size: 1},
		}
		cmd.SysProcAttr.GidMappingsEnableSetgroups = false
		cmd.SysProcAttr.Credential = &syscall.Credential{
			Uid: 0,
			Gid: 0,
		}
	}

	if err := cmd.Run(); err != nil {
		t.Errorf("test %q failed: %v", tc.FullName(), err)
	}
}

func deleteIfEmptyCheckpointDir(dir string) (bool, error) {
	fName := filepath.Join(dir, checkpointFile)
	fi, err := os.Stat(fName)
	if err != nil {
		return false, fmt.Errorf("stat error: %v", err)
	}
	if fi.Size() > 0 {
		return false, nil
	}
	os.RemoveAll(dir)
	return true, nil
}

func printCheckpointDir(dir string) {
	f := filepath.Join(dir, checkpointFile)
	printOne(dir, f, false, ".txt")
	printOne(dir, f, true, ".html")
}

func printOne(dir string, file string, html bool, postfix string) {
	f, err := os.Open(file)
	if err != nil {
		return
	}
	m, err := statefile.MetadataUnsafe(f)
	f.Close()
	if err != nil {
		return
	}
	outPath := dir + postfix
	w, err := os.Create(outPath)
	if err != nil {
		return
	}
	if !html {
		// Print the metadata first.
		if _, err := fmt.Fprintf(w, "%v\n", m); err != nil {
			w.Close()
			os.Remove(outPath)
			return
		}
	}
	args := []string{"statefile"}
	if html {
		args = append(args, "-html")
	}
	args = append(args, "--", file)
	var stderr bytes.Buffer
	cmd := runscCommand(args...)
	cmd.Stdout = w
	cmd.Stderr = &stderr
	err = cmd.Run()
	closeErr := w.Close()
	if err != nil || closeErr != nil {
		if err != nil {
			log.Warningf("Failed to print statefile %s: %v (%s)", file, err, bytes.TrimSpace(stderr.Bytes()))
		}
		os.Remove(outPath)
	}
}

// runRunsc runs spec in runsc in a standard test configuration.
//
// runsc logs will be saved to a path in TEST_UNDECLARED_OUTPUTS_DIR.
//
// Returns an error if the sandboxed application exits non-zero.
func runRunsc(tc *gtest.TestCase, spec *specs.Spec) (err error) {
	var extraFiles []*os.File
	var passFDArgs []string

	if *addHostTTY {
		ptmx, pts, err := pty.Open()
		if err != nil {
			return fmt.Errorf("failed to open pty: %v", err)
		}
		defer ptmx.Close()
		defer pts.Close()
		extraFiles = append(extraFiles, pts)
		passFDArgs = append(passFDArgs, fmt.Sprintf("--pass-fd=%d:%d", hostPTYHostFD, hostPTYGuestFD))
		spec.Process.Env = append(spec.Process.Env, fmt.Sprintf("TEST_HOST_PTY_FD=%d", hostPTYGuestFD))
	}

	if *overlay {
		for _, kv := range spec.Process.Env {
			xmlPath, ok := strings.CutPrefix(kv, "XML_OUTPUT_FILE=")
			if !ok || xmlPath == "" {
				continue
			}
			// Opening the report on the host keeps its writes out of the
			// overlay. Keep it open across every checkpoint/restore, and let
			// GTest reopen it through procfs when writing its final report.
			xmlFile, err := os.Create(xmlPath)
			if err != nil {
				return fmt.Errorf("creating XML report: %w", err)
			}
			defer xmlFile.Close()
			// Use the first guest descriptor after stdio, before tests allocate
			// their own descriptors (including close_range test ranges).
			const xmlGuestFD = 3
			passFDArgs = append(passFDArgs, fmt.Sprintf("--pass-fd=%d:%d", 3+len(extraFiles), xmlGuestFD))
			extraFiles = append(extraFiles, xmlFile)
			spec.Process.Env = filterEnv(spec.Process.Env, []string{"XML_OUTPUT_FILE", "GTEST_OUTPUT", "GUNIT_OUTPUT"})
			spec.Process.Env = append(spec.Process.Env,
				fmt.Sprintf("XML_OUTPUT_FILE=/proc/self/fd/%d", xmlGuestFD),
				fmt.Sprintf("GTEST_OUTPUT=xml:/proc/self/fd/%d", xmlGuestFD))
			break
		}
	}

	bundleDir, cleanup, err := testutil.SetupBundleDir(spec)
	if err != nil {
		return fmt.Errorf("SetupBundleDir failed: %v", err)
	}
	defer cleanup()

	rootDir, cleanup, err := testutil.SetupRootDir()
	if err != nil {
		return fmt.Errorf("SetupRootDir failed: %v", err)
	}
	defer cleanup()

	name := tc.FullName()
	id := testutil.RandomContainerID()
	log.Infof("Running test %q in container %q", name, id)
	specutils.LogSpecDebug(spec, false)

	args := []string{
		"-root", rootDir,
		"-network", *network,
		"-log-format=text",
		"-TESTONLY-unsafe-nonroot=true",
		"-allow-packet-socket-write=true",
		fmt.Sprintf("-panic-signal=%d", unix.SIGTERM),
		fmt.Sprintf("-iouring=%t", *ioUring),
		"-landlock=enabled",
		"-watchdog-action=panic",
		"-platform", *platform,
		"-file-access", *fileAccess,
		"-gvisor-gro",
		"-host-settings=check_mandatory",
		"-allow-suid",
	}

	if *network == "host" && !testutil.TestEnvSupportsNetAdmin {
		log.Warningf("Testing with network=host but test environment does not support net admin or raw sockets. Raw sockets will not be enabled.")
	} else {
		args = append(args, "-net-raw")
	}
	if *overlay {
		// Writable backing files on the gofer's root mount can prevent its
		// read-only remount. Keep them on the test scratch mount.
		dir := testutil.TmpDir()
		if strings.ContainsAny(dir, ":,") {
			// The overlay2 flag reserves ':' and ','. Give scratch a path
			// that the flag can represent without changing the backing mount.
			aliasDir, err := os.MkdirTemp("/tmp", "overlay-")
			if err != nil {
				return err
			}
			defer os.RemoveAll(aliasDir)
			alias := filepath.Join(aliasDir, "scratch")
			if err := os.Symlink(dir, alias); err != nil {
				return err
			}
			dir = alias
		}
		args = append(args, "-overlay2=all:dir="+dir)
	} else {
		args = append(args, "-overlay2=none")
	}
	if *debug {
		args = append(args, "-debug", "-log-packets=true")
	}
	if *strace {
		args = append(args, "-strace")
	}
	if *addHostUDS {
		args = append(args, "-host-uds=open")
	}
	if *addHostConnector {
		args = append(args, "-host-uds=create")
	}
	if *addHostFIFO {
		args = append(args, "-host-fifo=open")
	}
	if *addHostRandom {
		args = append(args, "-character-device-policy=passthrough")
	}
	if *leakCheck {
		args = append(args, "-ref-leak-mode=log-names")
	}
	if *trace {
		flag, err := enableAllTraces(rootDir)
		if err != nil {
			return fmt.Errorf("enabling all traces: %w", err)
		}
		log.Infof("Enabling all trace points: %s", flag)
		args = append(args, flag)
	}
	if *directfs {
		args = append(args, "-directfs")
	} else {
		args = append(args, "-directfs=false")
	}
	if *kvmUseCPUNums {
		args = append(args, "-kvm-use-cpu-nums")
	} else {
		args = append(args, "-kvm-use-cpu-nums=false")
	}
	if *inSandboxCgroup != "" {
		args = append(args, "-in-sandbox-cgroup="+*inSandboxCgroup)
	}
	if *nftables {
		args = append(args, "-TESTONLY-nftables=true")
	}

	outputs, err := newTestOutputs(name)
	if err != nil {
		return err
	}
	log.Infof("runsc logs: %s", outputs.runscLogDir)
	s := &sandbox{
		id: id,
		args: append(args,
			// A trailing slash makes runsc write a log file for each command
			// in runscLogDir. See specutils.OpenDebugLogFile.
			"-debug-log", outputs.runscLogDir+"/",
			"-coverage-report", outputs.runscCoverageDir+"/",
			// The default -log sends messages to stderr, which makes the test
			// log difficult to read. The debug log keeps these messages.
			"-log=/dev/null",
		),
		bundleDir:  bundleDir,
		extraFiles: extraFiles,
		passFDArgs: passFDArgs,
		outputs:    outputs,
	}

	// runsc writes its logs from here on.
	defer func() {
		err = errors.Join(err, checkRunscLogs(outputs.runscLogDir))
		if err == nil {
			// If the test passed, then we erase the log directory. This speeds up
			// uploading logs in continuous integration & saves on disk space.
			os.RemoveAll(outputs.testDir)
		}
	}()

	signalled, stop := s.handleSIGTERM(name)
	defer stop()

	switch {
	case *save:
		return s.runSaveRestore(signalled)
	case *saveResume:
		return s.runSaveResume()
	case *waitForPid != 0:
		return s.runAfterWait()
	default:
		return s.run()
	}
}

// testOutputs are the directories in TEST_UNDECLARED_OUTPUTS_DIR where a test
// case keeps its outputs.
type testOutputs struct {
	// root is TEST_UNDECLARED_OUTPUTS_DIR.
	root string
	// testDir is the directory of the test case in root.
	testDir string
	// runscLogDir is the directory of the runsc debug logs, in testDir.
	runscLogDir string
	// runscCoverageDir is the directory of the runsc coverage reports, in
	// testDir.
	runscCoverageDir string
}

// newTestOutputs creates the output directories of the test case with the
// given name.
func newTestOutputs(name string) (testOutputs, error) {
	root, ok := os.LookupEnv("TEST_UNDECLARED_OUTPUTS_DIR")
	if !ok {
		return testOutputs{}, errors.New("TEST_UNDECLARED_OUTPUTS_DIR is not set")
	}
	if root == "" {
		return testOutputs{}, errors.New("TEST_UNDECLARED_OUTPUTS_DIR is empty")
	}
	testDir := filepath.Join(root, strings.ReplaceAll(name, "/", "_"))
	if err := os.MkdirAll(testDir, 0755); err != nil {
		return testOutputs{}, fmt.Errorf("could not create test dir: %w", err)
	}
	runscDir, err := os.MkdirTemp(testDir, "runsc")
	if err != nil {
		return testOutputs{}, fmt.Errorf("could not create temp dir: %w", err)
	}
	runscLogDir := filepath.Join(runscDir, "logs")
	if err := os.Mkdir(runscLogDir, 0755); err != nil {
		return testOutputs{}, fmt.Errorf("could not create log dir: %w", err)
	}
	return testOutputs{
		root:             root,
		testDir:          testDir,
		runscLogDir:      runscLogDir,
		runscCoverageDir: filepath.Join(runscDir, "coverage"),
	}, nil
}

// newSaveDir creates a directory for the checkpoint with the given index.
func (o testOutputs) newSaveDir(index int) (string, error) {
	dir, err := os.MkdirTemp(o.root, fmt.Sprintf("state.%v.", index))
	if err != nil {
		return "", fmt.Errorf("failed to create state file directory: %w", err)
	}
	return dir, nil
}

// sandbox runs one test case in runsc.
type sandbox struct {
	// id is the container ID.
	id string
	// args are the runsc flags of every command.
	args []string
	// bundleDir is the OCI bundle of the container.
	bundleDir string
	// extraFiles are the host descriptors that passFDArgs pass to the
	// sandbox.
	extraFiles []*os.File
	// passFDArgs are the --pass-fd flags of the commands that create the
	// sandbox.
	passFDArgs []string
	// outputs are the output directories of the test case.
	outputs testOutputs
}

// command returns a runsc command with the flags of the sandbox, then args.
// The command writes to the stdout and stderr of the runner.
func (s *sandbox) command(args ...string) *exec.Cmd {
	args = append(slices.Clip(s.args), args...)
	log.Infof("Executing: %v", append([]string{specutils.ExePath}, args...))
	cmd := runscCommand(args...)
	cmd.Stdout = os.Stdout
	cmd.Stderr = os.Stderr
	return cmd
}

// startCommand returns a runsc command that creates or starts the sandbox.
// The command runs as root in a new user namespace, and gets the descriptors
// that passFDArgs name.
func (s *sandbox) startCommand(args ...string) *exec.Cmd {
	cmd := s.command(args...)
	cmd.ExtraFiles = s.extraFiles
	runAsRoot(cmd)
	if *container || *network == "host" {
		cmd.SysProcAttr.Cloneflags |= unix.CLONE_NEWNET
		wrapInSetupContainer(cmd)
	}
	return cmd
}

// runAsRoot makes cmd run as root in a new user and mount namespace, where it
// has CAP_SYS_ADMIN, which the runner does not have.
func runAsRoot(cmd *exec.Cmd) {
	cmd.SysProcAttr = &unix.SysProcAttr{
		Cloneflags: unix.CLONE_NEWUSER | unix.CLONE_NEWNS,
		// Set current user/group as root inside the namespace.
		UidMappings: []syscall.SysProcIDMap{
			{ContainerID: 0, HostID: os.Getuid(), Size: 1},
		},
		GidMappings: []syscall.SysProcIDMap{
			{ContainerID: 0, HostID: os.Getgid(), Size: 1},
		},
		GidMappingsEnableSetgroups: false,
		Credential: &syscall.Credential{
			Uid: 0,
			Gid: 0,
		},
	}
}

// run runs the test in a new sandbox. flags are more runsc flags.
func (s *sandbox) run(flags ...string) error {
	return s.startCommand(slices.Concat(flags, []string{"run"}, s.passFDArgs, []string{"--bundle", s.bundleDir, s.id})...).Run()
}

// restore restores the sandbox from the checkpoint in imagePath. flags are
// more runsc flags.
func (s *sandbox) restore(imagePath string, flags ...string) error {
	return s.startCommand(slices.Concat(flags, []string{"restore"}, s.passFDArgs, []string{"--image-path", imagePath, "--bundle", s.bundleDir, s.id})...).Run()
}

// handleSIGTERM makes the runner print the stacks of the sandbox and send
// SIGTERM to it when the runner gets SIGTERM, for example at the test timeout.
// signalled reports whether the runner got SIGTERM. stop stops the handling.
func (s *sandbox) handleSIGTERM(name string) (signalled *atomic.Bool, stop func()) {
	signalled = new(atomic.Bool)
	sig := make(chan os.Signal, 1)
	signal.Notify(sig, unix.SIGTERM)
	go func() {
		got, ok := <-sig
		if !ok {
			return
		}
		signalled.Store(true)
		log.Warningf("%s: Got signal: %v", name, got)
		done := make(chan struct{})
		go func() {
			defer close(done)
			s.command("debug", "--stacks", s.id).Run()
		}()
		select {
		case <-time.After(3 * time.Second):
			log.Infof("runsc debug --stacks is timeouted")
		case <-done:
		}

		log.Warningf("Send SIGTERM to the sandbox process")
		s.command("debug", fmt.Sprintf("--signal=%d", unix.SIGTERM), s.id).Run()
	}()
	return signalled, func() {
		signal.Stop(sig)
		close(sig)
	}
}

// runSaveRestore runs the test in a sandbox that saves a checkpoint and exits.
// Then it restores the sandbox from each checkpoint until a checkpoint is
// empty, which means that the test exited.
func (s *sandbox) runSaveRestore(signalled *atomic.Bool) error {
	saveDir, err := s.outputs.newSaveDir(0)
	if err != nil {
		return err
	}
	if err := s.run("-TESTONLY-autosave-image-path", saveDir); err != nil {
		return fmt.Errorf("run error: %w", err)
	}
	for i := 1; ; i++ {
		if signalled.Load() {
			return errors.New("timeout")
		}
		restoreDir := saveDir
		isEmpty, err := deleteIfEmptyCheckpointDir(restoreDir)
		if err != nil {
			return err
		}
		if isEmpty {
			return nil
		}

		// Delete the existing sandbox.
		if err := s.command("delete", "-force=true", s.id).Run(); err != nil {
			printCheckpointDir(restoreDir)
			os.RemoveAll(restoreDir)
			return fmt.Errorf("delete error: %w", err)
		}

		// Restore into a new sandbox.
		saveDir, err = s.outputs.newSaveDir(i)
		if err != nil {
			printCheckpointDir(restoreDir)
			os.RemoveAll(restoreDir)
			return err
		}
		if err := s.restore(restoreDir, "-TESTONLY-autosave-image-path", saveDir); err != nil {
			printCheckpointDir(restoreDir)
			os.RemoveAll(restoreDir)
			os.RemoveAll(saveDir)
			return fmt.Errorf("after restore error: %w", err)
		}
		// Delete the checkpoint that the sandbox restored from.
		os.RemoveAll(restoreDir)
	}
}

// runSaveResume runs the test in a sandbox that saves checkpoints and
// continues to run after each save.
func (s *sandbox) runSaveResume() error {
	// runsc writes nothing to the checkpoint directory in this mode, but
	// autosave needs one.
	saveDir, err := s.outputs.newSaveDir(0)
	if err != nil {
		return err
	}
	defer os.RemoveAll(saveDir)
	if err := s.run("-TESTONLY-autosave-image-path", saveDir, "-TESTONLY-autosave-resume=true"); err != nil {
		return fmt.Errorf("save resume error: %w", err)
	}
	return nil
}

// runAfterWait creates the sandbox, then waits for --wait-for-pid or SIGUSR1
// so that a debugger can attach to the sandbox. Then it starts the test and
// waits for it to exit.
func (s *sandbox) runAfterWait() error {
	pidFile := filepath.Join(s.outputs.testDir, "pid")
	defer os.Remove(pidFile)
	create := s.startCommand(slices.Concat([]string{"create"}, s.passFDArgs, []string{"-pid-file", pidFile, "--bundle", s.bundleDir, s.id})...)
	if err := create.Run(); err != nil {
		return fmt.Errorf("could not create sandbox: %w", err)
	}

	sandboxPidBytes, err := os.ReadFile(pidFile)
	if err != nil {
		return fmt.Errorf("could not read pid file: %w", err)
	}
	msg := `

		Sandbox is running. You can now attach to it from a debugger of your choice.
		For example, with Delve you can call: $ dlv attach %s.
		The test will automatically start after %s.
		You may also signal the test process to start the test immediately: $ kill -SIGUSR1 %d.

		If you're running a test using Make/docker, you'll have to obtain the runsc and test PIDs manually.
		To attach run: $ dlv attach $(ps aux | grep -m 1 -e 'runsc-sandbox' | awk '{print $2}')
		To signal the test process run: $ kill -SIGUSR1 $(ps aux | grep -m 1 -e 'bash.*test/syscalls' | awk '{print $2}')`
	log.Infof(msg, sandboxPidBytes, *waitForPid, os.Getpid())

	sigCh := make(chan os.Signal, 1)
	signal.Notify(sigCh, unix.SIGUSR1)
	select {
	case <-sigCh:
	case <-time.After(*waitForPid):
	}
	signal.Reset(unix.SIGUSR1)

	start := s.startCommand("start", s.id)
	// The create command passed the descriptors to the sandbox.
	start.ExtraFiles = nil
	if err := start.Run(); err != nil {
		return fmt.Errorf("could not start container: %w", err)
	}

	wait := s.command("wait", s.id)
	runAsRoot(wait)
	var stdout bytes.Buffer
	wait.Stdout = &stdout
	err = wait.Run()
	var wres struct {
		ID         string `json:"id"`
		ExitStatus int    `json:"exitStatus"`
	}
	if err := json.NewDecoder(&stdout).Decode(&wres); err != nil {
		return fmt.Errorf("could not decode wait result: %w", err)
	}
	if wres.ExitStatus != 0 {
		return fmt.Errorf("test failed with status: %d", wres.ExitStatus)
	}
	return err
}

// checkRunscLogs returns the errors that the runsc logs in dir report: Go race
// detector reports and unexpected warnings. It prints the race reports to
// stderr.
//
// The Sentry and the gofer write their stderr, and thus their race reports, to
// the runsc logs. The runsc commands that the runner starts write their stderr
// to the test log, and they exit with status 66 instead of 0 after they report
// a race.
func checkRunscLogs(dir string) error {
	warnings, races, err := scanRunscLogs(dir)
	if err != nil {
		return err
	}
	for _, race := range races {
		fmt.Fprintln(os.Stderr, race)
	}
	var errs []error
	if len(races) > 0 {
		errs = append(errs, fmt.Errorf("%d data race(s) found in runsc logs %s", len(races), dir))
	}
	if len(warnings) > 0 {
		errs = append(errs, fmt.Errorf("warnings found: %s", warnings))
	}
	return errors.Join(errs...)
}

// raceReportDelimiter is the line that the Go race detector prints before
// and after each report.
const raceReportDelimiter = "=================="

// scanRunscLogs returns the unexpected warnings and the Go race detector
// reports in the runsc log files in dir.
func scanRunscLogs(dir string) (warnings []string, races []string, err error) {
	files, err := os.ReadDir(dir)
	if err != nil {
		return nil, nil, err
	}
	for _, file := range files {
		path := filepath.Join(dir, file.Name())
		fileWarnings, fileRaces, err := scanRunscLog(path)
		if err != nil {
			return nil, nil, fmt.Errorf("scanning %s: %w", path, err)
		}
		warnings = append(warnings, fileWarnings...)
		races = append(races, fileRaces...)
	}
	return warnings, races, nil
}

func scanRunscLog(path string) (warnings []string, races []string, err error) {
	f, err := os.Open(path)
	if err != nil {
		return nil, nil, err
	}
	defer func() {
		err = errors.Join(err, f.Close())
	}()
	scanner := bufio.NewScanner(f)
	// With -log-packets and -strace, a log line can be much longer than the
	// default limit of 64 KiB.
	scanner.Buffer(nil, 64<<20)
	var race []string
	addRace := func() {
		races = append(races, path+":\n"+strings.Join(race, "\n"))
		race = nil
	}
	for scanner.Scan() {
		line := scanner.Text()
		if race != nil {
			race = append(race, line)
			if line == raceReportDelimiter {
				addRace()
			}
			continue
		}
		switch {
		case line == "WARNING: DATA RACE":
			race = []string{raceReportDelimiter, line}
		case isWarning(line):
			warnings = append(warnings, strings.TrimSpace(line))
		}
	}
	if race != nil {
		addRace()
	}
	return warnings, races, scanner.Err()
}

// Regex matching some performance-related warnings that are safe to ignore in tests.
var performanceWarningRegexp = regexp.MustCompile(`(?i).*(slows?|slowing).*(startup|teardown).*`)

func isWarning(line string) bool {
	if len(line) >= 5 && line[:5] == "panic" {
		return true
	}
	if !hasWarningPrefix(line) {
		return false
	}
	// Ignore a basic set of warnings that we've
	// determined to be fine. We want these to stay
	// as warnings, even if they are constant.
	switch {
	// Reasonable warnings, allowed during tests.
	case strings.Contains(line, "Will try waiting on the sandbox process instead."):
	case strings.Contains(line, "lisafs: batch closing FDs"):
	case strings.Contains(line, "This is only safe in tests!"):
	case strings.Contains(line, "Capability \"checkpoint_restore\" is not permitted, dropping it."):
	case strings.Contains(line, "syscall filters less restrictive!"):
	case strings.Contains(line, "Getdent64: skipping file"):
	// Capability "perfmon" is not permitted, dropping it.
	case strings.Contains(line, "is not permitted, dropping it."):
	case strings.Contains(line, "sndPrepopulatedMsg failed"):
	case strings.Contains(line, "TSC snapshot unavailable"):
	case strings.Contains(line, "No TSC snapshot is available, unable to save TSC"):
	case strings.Contains(line, "copy up failed to copy up contents"):
	case strings.Contains(line, "populate failed for"):
	case strings.Contains(line, "ASAN is enabled: syscall filters less restrictive"):
	case strings.Contains(line, "MSAN is enabled: syscall filters less restrictive"):
	case strings.Contains(line, "TSAN is enabled: syscall filters less restrictive"):
	case strings.Contains(line, "Optional feature EnablePCID not supported"):
	case strings.Contains(line, "Optional feature EnableSMEP not supported"):
	case strings.Contains(line, "Optional feature EnableVPID not supported"):
	case strings.Contains(line, "Optional feature GMPWithVPID not supported"):
	case strings.Contains(line, "Optional feature ValidateGMPPF not supported"):
	case strings.Contains(line, "Pass-through networking enabled"):
	// Expected in some tests that create files as 0755,
	// ex. /gvisor/test/syscalls/linux/exec.cc
	case strings.Contains(line, "Opened a writable executable"):
	// Expected in some tests, eg. /gvisor/test/syscalls/linux/sysret.cc
	case strings.Contains(line, "invalid rip for 64 bit mode"):
	// Expected in some tests that create pipes or sockets.
	case strings.Contains(line, "Rejecting attempt to open fifo/pipe"):
	case strings.Contains(line, "Rejecting attempt to open unix domain socket"):
	case strings.Contains(line, "Rejecting attempt to connect to unix domain socket"):
	case strings.Contains(line, "Rejecting attempt to create unix domain socket"):
	// Expected in some socket tests.
	case strings.Contains(line, "tcp.Endpoint.handleListenSegment() failed") && strings.Contains(line, "connection aborted"):

	// Ignore clock frequency adjustment messages.
	case strings.Contains(line, "adjusted frequency from"):

	// FIXME(b/70990997): URPC error: possible race?
	case strings.Contains(line, "urpc: error decoding: bad file descriptor"):

	// FIXME(b/147228315): GVISOR_PREEMPTION_INTERRUPT not yet supported on AMD.
	case strings.Contains(line, "Optional feature PreemptionInterrupt not supported"):
	// FIXME(b/478302010): CPUID faulting is not yet supported.
	case strings.Contains(line, "Failed to enable CPUID fault for thread id"):

	// Ignore denied dirty timestamp writebacks. It occurs because,
	// in tests, gofer doesn't have permission to change atime.
	case strings.Contains(line, "gofer.dentry.destroyLocked: failed to close file with write dirty timestamps: operation not permitted"):
	case strings.Contains(line, "Tsetattrclunk failed, losing FID"):
	// gsys_get_timekeeping_params hasn't been implemented for ARM.
	case strings.Contains(line, "Error retrieving TSC snapshot, unable to save TSC: function not implemented"):

	// Caused by properties of the host that runsc doesn't necessarily control.
	case strings.Contains(line, "Host limit is lower than recommended"):
	case strings.Contains(line, "Cannot seal the code and the read-only data of the Sentry"):

	// TODO(gvisor.dev/issue/13542): Disabling arm64 PAC fails and generates a warning on kernels
	// before 5.13.
	case strings.Contains(line, "Unable to disable pointer authentication"):

	// Performance-related warnings.
	case performanceWarningRegexp.MatchString(line):

	case *save:
		// Ignore these warnings for S/R tests as we try to delete the sandbox
		// after the sandbox has exited and before attempting to restore it.
		if strings.Contains(line, "couldn't find container") ||
			strings.Contains(line, "Container not found, creating new one, cid:") ||
			strings.Contains(line, "Error sending signal") ||
			strings.Contains(line, "Cannot signal container") {
			break
		}

	default:
		return true
	}
	return false
}

func hasWarningPrefix(line string) bool {
	// This is trivial match for Google's log file format.
	return len(line) >= 2 && (line[0] == 'E' || line[0] == 'W') && (line[1] >= '0' && line[1] <= '9')
}

// setupHostUDSTree updates the spec to expose a UDS files tree for testing
// communication with the host.
func setupHostUDSTree(spec *specs.Spec) (cleanup func(), err error) {
	socketDir, cleanup, err := uds.CreateBoundUDSTree("/tmp")
	if err != nil {
		return nil, fmt.Errorf("failed to create socket tree: %v", err)
	}

	// Standard access to entire tree.
	spec.Mounts = append(spec.Mounts, specs.Mount{
		Destination: "/tmp/sockets",
		Source:      socketDir,
		Type:        "bind",
	})

	// Individual attach points for each socket to test mounts that attach
	// directly to the sockets.
	for _, protocol := range []string{"stream", "seqpacket"} {
		for _, name := range []string{"echo", "nonlistening"} {
			spec.Mounts = append(spec.Mounts, specs.Mount{
				Destination: filepath.Join("/tmp/sockets-attach", protocol, name),
				Source:      filepath.Join(socketDir, protocol, name),
				Type:        "bind",
			})
		}
	}
	spec.Mounts = append(spec.Mounts, specs.Mount{
		Destination: "/tmp/sockets-attach/dgram/null",
		Source:      filepath.Join(socketDir, "dgram/null"),
		Type:        "bind",
	})

	spec.Process.Env = append(spec.Process.Env, "TEST_UDS_TREE=/tmp/sockets")
	spec.Process.Env = append(spec.Process.Env, "TEST_UDS_ATTACH_TREE=/tmp/sockets-attach")

	return cleanup, nil
}

// setupHostFifoTree starts goroutines that will attempt to connect to sockets
// in a directory that will be bind mounted into the container.
func setupHostConnectorTree(spec *specs.Spec) (cleanup func(), err error) {
	connectorDir, cleanup, err := uds.CreateSocketConnectors("/tmp")
	if err != nil {
		return nil, fmt.Errorf("failed to create connector tree: %v", err)
	}

	// Standard access to entire tree.
	spec.Mounts = append(spec.Mounts, specs.Mount{
		Destination: "/tmp/connectors",
		Source:      connectorDir,
		Type:        "bind",
	})
	// We can not create individual attach points for sockets that have not been
	// created yet.
	spec.Process.Env = append(spec.Process.Env, "TEST_CONNECTOR_TREE=/tmp/connectors")
	return cleanup, nil
}

// setupHostFifoTree updates the spec to expose FIFO file tree for testing
// communication with the host.
func setupHostFifoTree(spec *specs.Spec) (cleanup func(), err error) {
	fifoDir, cleanup, err := uds.CreateFifoTree("/tmp")
	if err != nil {
		return nil, fmt.Errorf("failed to create FIFO tree: %v", err)
	}

	// Standard access to entire tree.
	spec.Mounts = append(spec.Mounts, specs.Mount{
		Destination: "/tmp/pipes",
		Source:      fifoDir,
		Type:        "bind",
	})

	// Individual attach points for each pipe to test mounts that attach
	// directly to the pipe.
	for _, name := range []string{"in", "out", "idle"} {
		spec.Mounts = append(spec.Mounts, specs.Mount{
			Destination: filepath.Join("/tmp/pipes-attach", name),
			Source:      filepath.Join(fifoDir, name),
			Type:        "bind",
		})
	}

	spec.Process.Env = append(spec.Process.Env, "TEST_FIFO_TREE=/tmp/pipes")
	spec.Process.Env = append(spec.Process.Env, "TEST_FIFO_ATTACH_TREE=/tmp/pipes-attach")

	return cleanup, nil
}

// runsTestCaseRunsc runs the test case in runsc.
func runTestCaseRunsc(testBin string, tc *gtest.TestCase, args []string, t *testing.T) {
	// Run a new container with the test executable and filter for the
	// given test suite and name.
	args = append(args, gtest.TestFlags...)
	var spec *specs.Spec
	if *fusefs {
		fuseServer, err := testutil.FindFile("test/runner/fuse/fuse")
		if err != nil {
			fatalf("cannot find fuse: %v", err)
		}
		cmdArgs := append([]string{testBin}, args...)
		cmd := strings.Join(cmdArgs, " ")
		spec = testutil.NewSpecWithArgs([]string{fuseServer, fmt.Sprintf("--debug=%t", *debug), fmt.Sprintf("--cmd=\"%s\"", cmd)}...)
	} else {
		spec = testutil.NewSpecWithArgs(append([]string{testBin}, args...)...)
	}
	// Mark the root as writeable, as some tests attempt to
	// write to the rootfs, and expect EACCES, not EROFS.
	spec.Root.Readonly = false
	if *limitPorts {
		// Join the namespace prepared by setup_container instead of creating
		// another empty namespace when the sandbox starts.
		spec.Linux = &specs.Linux{
			Namespaces: []specs.LinuxNamespace{{
				Type: specs.NetworkNamespace,
				Path: "/proc/self/ns/net",
			}},
		}
	}

	// Test spec comes with pre-defined mounts that we don't want. Reset it.
	spec.Mounts = nil
	testTmpDir := "/tmp"
	if *useTmpfs {
		// Forces '/tmp' to be mounted as tmpfs, otherwise test that rely on
		// features only available in gVisor's internal tmpfs may fail.
		spec.Mounts = append(spec.Mounts, specs.Mount{
			Destination: "/tmp",
			Type:        "tmpfs",
		})
	} else {
		// Use a gofer-backed directory for $TEST_TMPDIR.
		//
		// Tests might be running in parallel, so make sure each has a
		// unique test temp dir.
		//
		// Some tests (e.g., sticky) access this mount from other
		// users, so make sure it is world-accessible.
		tmpDir, err := os.MkdirTemp(testutil.TmpDir(), "")
		if err != nil {
			t.Fatalf("could not create temp dir: %v", err)
		}
		defer os.RemoveAll(tmpDir)

		if err := os.Chmod(tmpDir, 0777); err != nil {
			t.Fatalf("could not chmod temp dir: %v", err)
		}

		testTmpDir = tmpDir
		// Note that tmpDir exists in container rootfs mount, whose cacheability is
		// set by fileAccess flag appropriately.
	}
	if *fusefs {
		// In fuse tests, the fuse server forwards all filesystem ops from /tmp
		// to /fuse.
		spec.Mounts = append(spec.Mounts, specs.Mount{
			Destination: "/fuse",
			Type:        "tmpfs",
		})
	}
	if *network == "host" && !testutil.TestEnvSupportsNetAdmin {
		log.Warningf("Testing with network=host but test environment does not support net admin or raw sockets. Dropping CAP_NET_ADMIN and CAP_NET_RAW.")
		specutils.DropCapability(spec.Process.Capabilities, "CAP_NET_ADMIN")
		specutils.DropCapability(spec.Process.Capabilities, "CAP_NET_RAW")
	}

	// Set environment variables that indicate we are running in gVisor with
	// the given platform, network, and filesystem stack.
	const (
		platformVar = "TEST_ON_GVISOR"
		networkVar  = "GVISOR_NETWORK"
		runtimeVar  = "GVISOR_RUNTIME"
		ioUringVar  = "IOURING_ENABLED"
		fuseVar     = "GVISOR_FUSE_TEST"
		saveVar     = "GVISOR_SAVE_TEST"
	)
	env := append(os.Environ(), platformVar+"="+*platform, networkVar+"="+*network, runtimeVar+"=runsc")
	env = addHostKernelVersionEnv(env)
	if *platformSupport != "" {
		env = append(env, fmt.Sprintf("%s=%s", platformSupportEnvVar, *platformSupport))
	}
	if *ioUring {
		env = append(env, ioUringVar+"=TRUE")
	} else {
		env = append(env, ioUringVar+"=FALSE")
	}
	if *fusefs {
		env = append(env, fuseVar+"=TRUE")
	} else {
		env = append(env, fuseVar+"=FALSE")
	}
	if *save || *saveResume {
		env = append(env, saveVar+"=TRUE")
	} else {
		env = append(env, saveVar+"=FALSE")
	}
	env = removeShardAndXMLEnvVars(env, tc)

	// Set TEST_TMPDIR to testTmpDir, which has been appropriately configured.
	env = filterEnv(env, []string{"TEST_TMPDIR"})
	env = append(env, fmt.Sprintf("TEST_TMPDIR=%s", testTmpDir))

	spec.Process.Env = env

	if *addHostUDS {
		cleanup, err := setupHostUDSTree(spec)
		if err != nil {
			t.Fatalf("error creating UDS tree: %v", err)
		}
		defer cleanup()
	}
	if *addHostConnector {
		cleanup, err := setupHostConnectorTree(spec)
		if err != nil {
			t.Fatalf("error creating connector tree: %v", err)
		}
		defer cleanup()
	}
	if *addHostFIFO {
		cleanup, err := setupHostFifoTree(spec)
		if err != nil {
			t.Fatalf("error creating FIFO tree: %v", err)
		}
		defer cleanup()
	}

	if *addHostRandom {
		spec.Mounts = append(spec.Mounts, specs.Mount{
			Destination: "/dev/random",
			Source:      "/dev/random",
			Type:        "bind",
		})
	}

	if *addHostVFIO {
		group := os.Getenv("TEST_VFIO_GROUP")
		if !regexp.MustCompile(`^/dev/vfio/[0-9]+$`).MatchString(group) {
			t.Fatalf("TEST_VFIO_GROUP must name a numeric /dev/vfio group, got %q", group)
		}
		if spec.Linux == nil {
			spec.Linux = new(specs.Linux)
		}
		for _, path := range []string{"/dev/vfio/vfio", group} {
			var stat unix.Stat_t
			if err := unix.Stat(path, &stat); err != nil {
				t.Fatalf("stat %s: %v", path, err)
			}
			if stat.Mode&unix.S_IFMT != unix.S_IFCHR {
				t.Fatalf("%s is not a character device", path)
			}
			spec.Linux.Devices = append(spec.Linux.Devices, specs.LinuxDevice{
				Path:  path,
				Type:  "c",
				Major: int64(unix.Major(stat.Rdev)),
				Minor: int64(unix.Minor(stat.Rdev)),
			})
		}
		// A VFIO device need not be a TPU. This test uses the open device
		// descriptors directly and does not need TPU-specific PCI sysfs.
		spec.Mounts = append(spec.Mounts, specs.Mount{Destination: "/sys", Type: "tmpfs"})
	}

	// Add cgroup mount to enable cgroups for all tests.
	spec.Mounts = append(spec.Mounts, specs.Mount{
		Destination: "/sys/fs/cgroup",
		Type:        "cgroup",
	})
	if err := runRunsc(tc, spec); err != nil {
		t.Errorf("test %q failed with error %v, want nil", tc.FullName(), err)
	}
}

// filterEnv returns an environment with the excluded variables removed.
func filterEnv(env, exclude []string) []string {
	var out []string
	for _, kv := range env {
		ok := true
		for _, k := range exclude {
			if strings.HasPrefix(kv, k+"=") {
				ok = false
				break
			}
		}
		if ok {
			out = append(out, kv)
		}
	}
	return out
}

func fatalf(s string, args ...any) {
	fmt.Fprintf(os.Stderr, s+"\n", args...)
	os.Exit(1)
}

func matchString(a, b string) (bool, error) {
	return a == b, nil
}

func main() {
	flag.Parse()
	if flag.NArg() != 1 {
		fatalf("test must be provided")
	}
	testBin := flag.Args()[0] // Only argument.

	log.SetLevel(log.Info)
	if *debug {
		log.SetLevel(log.Debug)
	}

	if *hostNofile != 0 {
		// Raise the host allowance before creating user namespaces. Raising a
		// guest limit later cannot raise the sentry's host descriptor limit.
		var limit unix.Rlimit
		if err := unix.Getrlimit(unix.RLIMIT_NOFILE, &limit); err != nil {
			fatalf("getting host RLIMIT_NOFILE: %v", err)
		}
		limit.Cur = max(limit.Cur, *hostNofile)
		limit.Max = max(limit.Max, *hostNofile)
		// Set even unchanged values so Go preserves them across child exec.
		if err := unix.Setrlimit(unix.RLIMIT_NOFILE, &limit); err != nil {
			fatalf("setting host RLIMIT_NOFILE to %+v: %v", limit, err)
		}
		log.Infof("Host RLIMIT_NOFILE: soft=%d hard=%d", limit.Cur, limit.Max)
	}

	if *release != "" {
		runsc, err := testutil.FindFile(filepath.Join(*release, "runsc"))
		if err != nil {
			fatalf("finding runsc in release %q: %v", *release, err)
		}
		sidecars, err := testutil.FindFile(filepath.Join(*release, "gvisor-bin"))
		if err != nil {
			fatalf("finding sidecars in release %q: %v", *release, err)
		}
		if err := flag.Set("runsc", runsc); err != nil {
			fatalf("setting --runsc: %v", err)
		}
		if err := os.Setenv("GVISOR_SIDECAR_BINARIES_DIR", sidecars); err != nil {
			fatalf("setting GVISOR_SIDECAR_BINARIES_DIR: %v", err)
		}
	}
	if *platform != "native" {
		if err := testutil.ConfigureExePath(); err != nil {
			panic(err.Error())
		}
	}

	// Make sure stdout and stderr are opened with O_APPEND, otherwise logs
	// from outside the sandbox can (and will) stomp on logs from inside
	// the sandbox.
	for _, f := range []*os.File{os.Stdout, os.Stderr} {
		flags, err := unix.FcntlInt(f.Fd(), unix.F_GETFL, 0)
		if err != nil {
			fatalf("error getting file flags for %v: %v", f, err)
		}
		if flags&unix.O_APPEND == 0 {
			flags |= unix.O_APPEND
			if _, err := unix.FcntlInt(f.Fd(), unix.F_SETFL, flags); err != nil {
				fatalf("error setting file flags for %v: %v", f, err)
			}
		}
	}

	// Get all test cases in each binary.
	testCases, err := gtest.ParseTestCases(testBin, true)
	if err != nil {
		fatalf("ParseTestCases(%q) failed: %v", testBin, err)
	}

	// Get subset of tests corresponding to shard.
	indices, err := testutil.TestIndicesForShard(len(testCases))
	if err != nil {
		fatalf("TestsForShard() failed: %v", err)
	}

	// Resolve the absolute path for the binary.
	testBin, err = filepath.Abs(testBin)
	if err != nil {
		fatalf("Abs() failed: %v", err)
	}

	var tests []testing.InternalTest
	if *oneSandbox {
		if len(indices) != 0 {
			tc := gtest.TestCase{
				Suite: "main",
				Name:  "test",
			}

			tests = append(tests, testing.InternalTest{
				Name: fmt.Sprintf("%s_%s", tc.Suite, tc.Name),
				F: func(t *testing.T) {
					args := gtest.BuildTestArgs(indices, testCases)
					if *platform == "native" {
						// Run the test case on host.
						runTestCaseNative(testBin, &tc, args, t)
					} else {
						// Run the test case in runsc.
						runTestCaseRunsc(testBin, &tc, args, t)
					}
				},
			})
		}
	} else {
		// Run the tests.
		for _, tci := range indices {
			// Capture tc.
			tc := testCases[tci]
			tests = append(tests, testing.InternalTest{
				Name: fmt.Sprintf("%s_%s", tc.Suite, tc.Name),
				F: func(t *testing.T) {
					if *platform == "native" {
						// Run the test case on host.
						runTestCaseNative(testBin, &tc, tc.Args(), t)
					} else {
						// Run the test case in runsc.
						runTestCaseRunsc(testBin, &tc, tc.Args(), t)
					}
				},
			})
		}
	}

	// When oneSandbox=false, we need to collate the XMLs produced by each individual test case.
	if !*oneSandbox {
		if origXML, ok := unix.Getenv("XML_OUTPUT_FILE"); ok && len(origXML) > 0 {
			tests = append(tests, testing.InternalTest{
				Name: "FakeTestForNotOneSandbox_CollateXML",
				F: func(t *testing.T) {
					if err := collateXMLs(origXML); err != nil {
						t.Fatalf("Failed to collate XML files: %v", err)
					}
				},
			})
		}
	}

	testing.Main(matchString, tests, nil, nil)
}

func enableAllTraces(dir string) (string, error) {
	builder := config.Builder{}
	if err := builder.LoadAllPoints(specutils.ExePath); err != nil {
		return "", err
	}
	builder.AddSink(seccheck.SinkConfig{
		Name: "null",
	})
	path := filepath.Join(dir, "pod_init.json")
	cfgFile, err := os.Create(path)
	if err != nil {
		return "", err
	}
	defer cfgFile.Close()

	if err := builder.WriteInitConfig(cfgFile); err != nil {
		return "", fmt.Errorf("writing config file: %w", err)
	}
	return "--pod-init-config=" + path, nil
}
