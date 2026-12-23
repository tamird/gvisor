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

package systrap

import (
	"bytes"
	"errors"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"runtime"
	"strings"
	"syscall"
	"testing"

	"golang.org/x/sys/unix"
	"gvisor.dev/gvisor/pkg/hostarch"
	"gvisor.dev/gvisor/pkg/sentry/arch"
	"gvisor.dev/gvisor/pkg/sentry/pgalloc"
)

// TestInjectedSyscallFault checks that an injected system call fails, instead
// of retrying forever, if the stub thread faults.
func TestInjectedSyscallFault(t *testing.T) {
	th := newTestStub(t)
	regs := createSyscallRegs(&th.initRegs, unix.SYS_GETPID)
	// Nothing is mapped at address 0.
	regs.SetInstructionPointer(0)
	if _, _, err := th.syscall(&regs); !errors.Is(err, errStubFault) {
		t.Errorf("injected system call at address 0: got error %v, want %v", err, errStubFault)
	}
}

// newUnpooledSubprocess calls newSubprocess, which creates a new subprocess
// instead of returning a pooled one.
func newUnpooledSubprocess(create func() (*thread, error), memoryFile *pgalloc.MemoryFile, seccompNotify bool) (*subprocess, error) {
	globalPool.mu.Lock()
	available := globalPool.available
	globalPool.available = nil
	globalPool.mu.Unlock()
	defer func() {
		globalPool.mu.Lock()
		globalPool.available = append(globalPool.available, available...)
		globalPool.mu.Unlock()
	}()
	return newSubprocess(create, memoryFile, seccompNotify, true /* disablePatching */)
}

// newTestFutexSubprocess creates a subprocess that uses the futex to wait for
// the syscall thread, as the global pool source does.
func newTestFutexSubprocess(t *testing.T) *subprocess {
	t.Helper()
	s, _, _, _ := newSystrapTest(t)
	sp, err := newUnpooledSubprocess(createStub, s.memoryFile, false /* seccompNotify */)
	if err != nil {
		t.Fatalf("cannot create subprocess: %v", err)
	}
	return sp
}

// TestNewSubprocessSysmsgThreadFailure checks that newSubprocess returns an
// error, instead of crashing this process, if the stub process cannot create
// its first sysmsg thread.
func TestNewSubprocessSysmsgThreadFailure(t *testing.T) {
	if unix.Geteuid() == 0 {
		// RLIMIT_NPROC does not apply to root, so run this test as
		// another user. -test.timeout prints all stacks if it hangs.
		cmd := exec.Command("/proc/self/exe", "-test.run=^TestNewSubprocessSysmsgThreadFailure$", "-test.count=20", "-test.timeout=2m", "-test.v")
		cmd.SysProcAttr = &syscall.SysProcAttr{
			Credential: &syscall.Credential{Uid: 65534, Gid: 65534},
		}
		// The child must not write the output files of this test.
		for _, kv := range os.Environ() {
			if !strings.HasPrefix(kv, "XML_OUTPUT_FILE=") && !strings.HasPrefix(kv, "TEST_PREMATURE_EXIT_FILE=") {
				cmd.Env = append(cmd.Env, kv)
			}
		}
		dumpable, err := unix.PrctlRetInt(unix.PR_GET_DUMPABLE, 0, 0, 0, 0)
		if err != nil {
			t.Fatalf("PR_GET_DUMPABLE: %v", err)
		}
		out, err := cmd.CombinedOutput()
		// The child changes its UID before execve, while it still
		// shares the memory of this process, so Linux marks this
		// process non-dumpable. Without CAP_SYS_PTRACE, this process
		// cannot attach to the stub processes that it forks after
		// that.
		if err := unix.Prctl(unix.PR_SET_DUMPABLE, uintptr(dumpable), 0, 0, 0); err != nil {
			t.Fatalf("PR_SET_DUMPABLE: %v", err)
		}
		if err != nil {
			t.Fatalf("test as UID 65534 failed: %v\n%s", err, out)
		}
		if n := bytes.Count(out, []byte("--- PASS: TestNewSubprocessSysmsgThreadFailure ")); n != 20 {
			t.Fatalf("test as UID 65534 passed %d times, want 20:\n%s", n, out)
		}
		return
	}
	s, _, _, _ := newSystrapTest(t)
	create := func() (*thread, error) {
		th, err := globalPool.source.createStub()
		if err != nil {
			return nil, err
		}
		// This user has other processes, so clone fails in the stub.
		if err := unix.Prlimit(int(th.tid), unix.RLIMIT_NPROC, &unix.Rlimit{Cur: 1, Max: 1}, nil); err != nil {
			th.killAndReap()
			return nil, err
		}
		return th, nil
	}
	sp, err := newUnpooledSubprocess(create, s.memoryFile, true /* seccompNotify */)
	if err == nil {
		sp.Release()
		t.Fatalf("newSubprocess with RLIMIT_NPROC=1: got nil error, want error")
	}
}

// forEachSeccompNotifyWait runs f as the subtest name/poll of t, with the poll
// that hosts older than Linux 6.11 need. On newer hosts, it also runs f as the
// subtest name/recv, without the poll.
func forEachSeccompNotifyWait(t *testing.T, name string, f func(t *testing.T)) {
	// newSystrapTest initializes seccompNotifyRecvNeedsPoll.
	newSystrapTest(t)
	needsPoll := seccompNotifyRecvNeedsPoll.Load()
	for _, poll := range []bool{false, true} {
		if !poll && needsPoll {
			continue
		}
		sub := name + "/recv"
		if poll {
			sub = name + "/poll"
		}
		t.Run(sub, func(t *testing.T) {
			old := seccompNotifyRecvNeedsPoll.Swap(poll)
			defer seccompNotifyRecvNeedsPoll.Store(old)
			f(t)
		})
	}
}

// TestSeccompNotifyStubFault checks that a system call returns
// errDeadSubprocess, instead of waiting forever for a seccomp notification, if
// the syscall thread of a stub process that uses seccomp notifications
// faults.
func TestSeccompNotifyStubFault(t *testing.T) {
	forEachSeccompNotifyWait(t, "fault", func(t *testing.T) {
		s, _, _, _ := newSystrapTest(t)
		sp, err := newUnpooledSubprocess(globalPool.source.createStub, s.memoryFile, true /* seccompNotify */)
		if err != nil {
			t.Fatalf("cannot create subprocess: %v", err)
		}
		defer sp.destroyAfterInitFailure()
		st := sp.syscallThread
		if st.seccompNotify.Load() < 0 {
			t.Skip("the host kernel does not support seccomp notifications")
		}
		// Do not dump core, which can take long.
		if err := unix.Prlimit(int(st.thread.tgid), unix.RLIMIT_CORE, &unix.Rlimit{Cur: 1, Max: 1}, nil); err != nil {
			t.Fatalf("cannot set RLIMIT_CORE of the stub process: %v", err)
		}
		// Wait on an OS thread that did not create the stub process
		// or its parent.
		runtime.LockOSThread()
		defer runtime.UnlockOSThread()
		errCh := make(chan error)
		go func() {
			runtime.LockOSThread()
			defer runtime.UnlockOSThread()
			// The syscall thread writes the return value to the stub
			// message after the system call, which then faults.
			_, err := sp.syscall(unix.SYS_MUNMAP,
				arch.SyscallArgument{Value: st.stubAddr + syscallStubMessageOffset},
				arch.SyscallArgument{Value: uintptr(hostarch.PageSize)})
			errCh <- err
		}()
		if err := <-errCh; !errors.Is(err, errDeadSubprocess) {
			t.Errorf("system call that unmaps the stub message: got error %v, want %v", err, errDeadSubprocess)
		}
	})
}

// TestDetachAfterStubDeath checks that syscallThread.detach returns
// errDeadSubprocess, instead of crashing this process or waiting forever, if
// the stub process dies while the syscall thread is attached.
func TestDetachAfterStubDeath(t *testing.T) {
	for _, tc := range []struct {
		name string
		// kill kills the stub process. The calling OS thread is the
		// tracer.
		kill       func(t *testing.T, th *thread)
		wantReaped bool
	}{
		{
			// The ptrace requests of detach fail with ESRCH.
			name: "reaped",
			kill: func(t *testing.T, th *thread) {
				th.killAndReap()
			},
			wantReaped: true,
		},
		{
			// The ptrace requests of detach succeed, and detach then
			// waits for a seccomp notification that never comes.
			name: "exit stop",
			kill: func(t *testing.T, th *thread) {
				th.kill()
				for {
					var status unix.WaitStatus
					_, err := unix.Wait4(int(th.tid), &status, unix.WALL, nil)
					if err == unix.EINTR {
						continue
					}
					if err != nil {
						t.Fatalf("wait4: %v", err)
					}
					if status.Exited() || status.Signaled() {
						t.Skip("the host kernel does not stop a killed tracee at PTRACE_EVENT_EXIT")
					}
					if status.Stopped() && status.TrapCause() == unix.PTRACE_EVENT_EXIT {
						return
					}
					unix.PtraceCont(int(th.tid), 0)
				}
			},
		},
	} {
		forEachSeccompNotifyWait(t, tc.name, func(t *testing.T) {
			s, _, _, _ := newSystrapTest(t)
			sp, err := newUnpooledSubprocess(globalPool.source.createStub, s.memoryFile, true /* seccompNotify */)
			if err != nil {
				t.Fatalf("cannot create subprocess: %v", err)
			}
			defer sp.destroyAfterInitFailure()
			sp.syscallThreadMu.Lock()
			defer sp.syscallThreadMu.Unlock()
			runtime.LockOSThread()
			if err := sp.syscallThread.attach(); err != nil {
				runtime.UnlockOSThread()
				t.Fatalf("attach: %v", err)
			}
			tc.kill(t, sp.syscallThread.thread)
			if err := sp.syscallThread.detach(); !errors.Is(err, errDeadSubprocess) {
				t.Errorf("detach: got %v, want %v", err, errDeadSubprocess)
			}
			if !sp.dead.Load() {
				t.Errorf("subprocess is not marked dead")
			}
			if tc.wantReaped && !sp.reaped.Load() {
				t.Errorf("stub process is not marked reaped")
			}
		})
	}
}

// TestKillAndReapAfterExitStop checks that killAndReap returns if a wait
// already reported the PTRACE_EVENT_EXIT stop of the process.
func TestKillAndReapAfterExitStop(t *testing.T) {
	newSystrapTest(t)
	runtime.LockOSThread()
	defer runtime.UnlockOSThread()
	th, err := globalPool.source.createStub()
	if err != nil {
		t.Fatalf("cannot create stub: %v", err)
	}
	// thread.syscall reports the PTRACE_EVENT_EXIT stop.
	regs := createSyscallRegs(&th.initRegs, unix.SYS_EXIT_GROUP)
	if _, _, err := th.syscall(&regs); err == nil {
		t.Fatalf("injected exit_group: got nil error, want error")
	}
	th.killAndReap()
}

// tracedProcesses returns the processes that a thread of this process traces.
func tracedProcesses(t *testing.T) []string {
	t.Helper()
	tasks, err := os.ReadDir("/proc/self/task")
	if err != nil {
		t.Fatalf("cannot list threads: %v", err)
	}
	self := make(map[string]bool)
	for _, task := range tasks {
		self[task.Name()] = true
	}
	procs, err := filepath.Glob("/proc/[0-9]*/status")
	if err != nil {
		t.Fatalf("cannot list processes: %v", err)
	}
	var traced []string
	for _, p := range procs {
		b, err := os.ReadFile(p)
		if err != nil {
			continue
		}
		for _, l := range strings.Split(string(b), "\n") {
			if v, ok := strings.CutPrefix(l, "TracerPid:"); ok && self[strings.TrimSpace(v)] {
				traced = append(traced, filepath.Base(filepath.Dir(p)))
			}
		}
	}
	return traced
}

// TestRequestThreadAttachFailure checks that the request goroutine reaps the
// stub process and marks the subprocess dead if it cannot attach to the
// syscall thread because the stub process is dead.
func TestRequestThreadAttachFailure(t *testing.T) {
	s, _, _, _ := newSystrapTest(t)
	sp, err := newUnpooledSubprocess(globalPool.source.createStub, s.memoryFile, true /* seccompNotify */)
	if err != nil {
		t.Fatalf("cannot create subprocess: %v", err)
	}
	defer sp.destroyAfterInitFailure()
	// PTRACE_ATTACH fails on a zombie.
	th := sp.syscallThread.thread
	th.kill()
	var info unix.Siginfo
	for {
		err := unix.Waitid(unix.P_PID, int(th.tid), &info, unix.WEXITED|unix.WNOWAIT, nil)
		if err == unix.EINTR {
			continue
		}
		if err != nil {
			t.Fatalf("waitid: %v", err)
		}
		break
	}
	r := requestThread{thread: make(chan *thread)}
	sp.requests <- r
	if th := <-r.thread; th != nil {
		t.Errorf("request for a thread: got %d, want nil", th.tid)
	}
	// The request goroutine replies before it detaches.
	sp.syscallThreadMu.Lock()
	dead, reaped := sp.dead.Load(), sp.reaped.Load()
	sp.syscallThreadMu.Unlock()
	if !dead || !reaped {
		t.Errorf("subprocess dead %t, reaped %t; want both true", dead, reaped)
	}
}

// TestCreateSysmsgThreadFailure checks that a sysmsg thread that
// createSysmsgThread fails to initialize after it attaches is not left
// traced.
func TestCreateSysmsgThreadFailure(t *testing.T) {
	s, _, _, _ := newSystrapTest(t)
	sp, err := newUnpooledSubprocess(globalPool.source.createStub, s.memoryFile, true /* seccompNotify */)
	if err != nil {
		t.Fatalf("cannot create subprocess: %v", err)
	}
	defer sp.destroyAfterInitFailure()
	// The request goroutine traces processes while it holds
	// syscallThreadMu, and it replies before it detaches.
	sp.syscallThreadMu.Lock()
	before := len(tracedProcesses(t))
	sp.syscallThreadMu.Unlock()
	// The stub process cannot map the stack of the new thread.
	tid := int(sp.syscallThread.thread.tid)
	b, err := os.ReadFile(fmt.Sprintf("/proc/%d/statm", tid))
	if err != nil {
		t.Fatalf("cannot read the memory size of the stub process: %v", err)
	}
	var pages uint64
	if _, err := fmt.Sscan(string(b), &pages); err != nil {
		t.Fatalf("cannot parse %q: %v", b, err)
	}
	size := pages * uint64(hostarch.PageSize)
	if err := unix.Prlimit(tid, unix.RLIMIT_AS, &unix.Rlimit{Cur: size, Max: size}, nil); err != nil {
		t.Fatalf("cannot set RLIMIT_AS of the stub process: %v", err)
	}
	if err := sp.createSysmsgThread(); err == nil {
		t.Fatalf("createSysmsgThread: got nil error, want error")
	}
	sp.syscallThreadMu.Lock()
	traced := tracedProcesses(t)
	sp.syscallThreadMu.Unlock()
	if len(traced) != before {
		t.Errorf("traced processes: got %v, want %d", traced, before)
	}
}

// TestSyscallThreadFault checks that a system call that the syscall thread
// executes fails, instead of waiting forever, if the syscall thread faults.
func TestSyscallThreadFault(t *testing.T) {
	sp := newTestFutexSubprocess(t)
	defer sp.destroyAfterInitFailure()

	// Do not dump core, which can take long.
	st := sp.syscallThread
	if err := unix.Prlimit(int(st.thread.tgid), unix.RLIMIT_CORE, &unix.Rlimit{Cur: 1, Max: 1}, nil); err != nil {
		t.Fatalf("cannot set RLIMIT_CORE of the stub process: %v", err)
	}
	// The syscall thread writes the return value to the stub message after
	// the system call, which then faults.
	_, err := st.syscall(unix.SYS_MUNMAP,
		arch.SyscallArgument{Value: st.stubAddr + syscallStubMessageOffset},
		arch.SyscallArgument{Value: uintptr(hostarch.PageSize)})
	if !errors.Is(err, errDeadSubprocess) {
		t.Errorf("system call that unmaps the stub message: got error %v, want %v", err, errDeadSubprocess)
	}
	if !sp.reaped.Load() {
		t.Errorf("stub process was not reaped")
	}
}

// TestMapRegionsAfterStubDeath checks that the initialization steps of
// newSubprocess that follow unmap return an error, instead of panicking, if
// the stub process dies.
func TestMapRegionsAfterStubDeath(t *testing.T) {
	sp := newTestFutexSubprocess(t)
	sp.syscallThread.thread.kill()
	if err := sp.mapPrivateRegions(); !errors.Is(err, errDeadSubprocess) {
		t.Errorf("mapPrivateRegions: got error %v, want %v", err, errDeadSubprocess)
	}
	// Run mapSharedRegions again, as newSubprocess does on a new
	// subprocess.
	sp.contextQueue = nil
	sp.threadContextRegion = 0
	if err := sp.mapSharedRegions(); !errors.Is(err, errDeadSubprocess) {
		t.Errorf("mapSharedRegions: got error %v, want %v", err, errDeadSubprocess)
	}
	sp.destroyAfterInitFailure()
	if !sp.reaped.Load() {
		t.Errorf("stub process was not reaped")
	}
}
