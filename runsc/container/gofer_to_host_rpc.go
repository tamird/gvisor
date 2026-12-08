// Copyright 2024 The gVisor Authors.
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

package container

import (
	"fmt"
	"os"
	"runtime"
	"slices"
	"sync"
	"syscall"

	specs "github.com/opencontainers/runtime-spec/specs-go"
	"golang.org/x/sys/unix"
	"gvisor.dev/gvisor/pkg/log"
	"gvisor.dev/gvisor/pkg/urpc"
	"gvisor.dev/gvisor/runsc/specutils"
)

// OpenMountArgs represents a mount to be opened along with its flags.
type OpenMountArgs struct {
	Mount *specs.Mount
	Flags uint32
}

type openMountRequest struct {
	args   *OpenMountArgs
	result *OpenMountResult
	done   chan error
	userns *os.File
}

// goferToHostRPC is an rpc server that allows the gofer process to do RPC
// calls outside of its namespace container. It is used to configure sandbox
// mounts.
type goferToHostRPC struct {
	mu                sync.Mutex
	openMountRequests chan *openMountRequest
	goferPID          int
}

// OpenMountResult is a result of the rpcp.OpenMount call.
type OpenMountResult struct {
	urpc.FilePayload
}

func createIDMappedUserNS(uidMappings, gidMappings []specs.LinuxIDMapping) (*os.File, error) {
	var sysUIDMaps []syscall.SysProcIDMap
	for _, m := range uidMappings {
		sysUIDMaps = append(sysUIDMaps, syscall.SysProcIDMap{
			ContainerID: int(m.ContainerID),
			HostID:      int(m.HostID),
			Size:        int(m.Size),
		})
	}

	var sysGIDMaps []syscall.SysProcIDMap
	for _, m := range gidMappings {
		sysGIDMaps = append(sysGIDMaps, syscall.SysProcIDMap{
			ContainerID: int(m.ContainerID),
			HostID:      int(m.HostID),
			Size:        int(m.Size),
		})
	}

	proc, err := os.StartProcess("/proc/self/exe", []string{"runsc[getUsernsFD]"}, &os.ProcAttr{
		Sys: &syscall.SysProcAttr{
			Cloneflags:  unix.CLONE_NEWUSER,
			UidMappings: sysUIDMaps,
			GidMappings: sysGIDMaps,
			Ptrace:      true,
			Pdeathsig:   syscall.SIGKILL,
		},
	})
	if err != nil {
		return nil, fmt.Errorf("failed to start helper process for userns unshare: %w", err)
	}

	defer func() {
		proc.Kill()
		proc.Wait()
	}()

	// Ensure the Go runtime is using pidfds, which are required for the
	// proc.Signal() call to correctly guarantee we opened the usernsfd
	// for the right process.
	//
	// Technically, we could fetch the handle from the pidfd directly
	// using the PIDFD_GET_USER_NAMESPACE ioctl, but this was only added
	// in kernel 6.11.
	pidfdUsed := false
	proc.WithHandle(func(pidfd uintptr) {
		pidfdUsed = true
	})
	if !pidfdUsed {
		return nil, fmt.Errorf("failed to refer to userns helper process as pidfds are not supported")
	}

	usernsFD, err := os.Open(fmt.Sprintf("/proc/%d/ns/user", proc.Pid))
	if err != nil {
		return nil, fmt.Errorf("failed to open user namespace descriptor for child PID %d: %w", proc.Pid, err)
	}

	if err := proc.Signal(syscall.Signal(0)); err != nil {
		usernsFD.Close()
		return nil, fmt.Errorf("failed to verify userns helper process validity: %w", err)
	}

	return usernsFD, nil
}

func openIDMappedMount(req *OpenMountArgs, source, usernsFD *os.File, context string) (*os.File, error) {
	ns, nsErr := os.Readlink("/proc/thread-self/ns/mnt")
	var before unix.Statfs_t
	beforeErr := unix.Fstatfs(int(source.Fd()), &before)
	log.Warningf("IDMAP-CONTROL context=%s namespace=%s nsErr=%v sourceFD=%d usernsFD=%d source=%q options=%v flags=%#x inherited=%#x statErr=%v", context, ns, nsErr, source.Fd(), usernsFD.Fd(), req.Mount.Source, req.Mount.Options, req.Flags, before.Flags, beforeErr)
	openTreeFlags := uint(unix.OPEN_TREE_CLONE | unix.OPEN_TREE_CLOEXEC | unix.AT_EMPTY_PATH)
	if req.Flags&unix.MS_REC != 0 {
		openTreeFlags |= unix.AT_RECURSIVE
	}

	fd, err := unix.OpenTree(int(source.Fd()), "", openTreeFlags)
	log.Warningf("IDMAP-CONTROL context=%s open_tree flags=%#x result=%d err=%v", context, openTreeFlags, fd, err)
	if err != nil {
		return nil, fmt.Errorf("open_tree(%q) failed: %w", req.Mount.Source, err)
	}

	flags := req.Flags | unix.MS_NOSUID
	for _, f := range []struct{ st, ms int }{
		{unix.ST_RDONLY, unix.MS_RDONLY}, {unix.ST_NOEXEC, unix.MS_NOEXEC},
		{unix.ST_NODEV, unix.MS_NODEV}, {unix.ST_NOATIME, unix.MS_NOATIME},
		{unix.ST_NODIRATIME, unix.MS_NODIRATIME}, {unix.ST_RELATIME, unix.MS_RELATIME},
	} {
		if int(before.Flags)&f.st == f.st { flags |= uint32(f.ms) }
	}
	if flags&(unix.MS_NOATIME|unix.MS_RELATIME) == 0 { flags |= unix.MS_STRICTATIME }
	attrSet, attrClr := diagnosticMountAttrs(flags)
	attrs := &unix.MountAttr{Attr_set: attrSet, Attr_clr: attrClr}
	optionFlags := uint(unix.AT_EMPTY_PATH)
	if req.Flags&unix.MS_REC != 0 { optionFlags |= unix.AT_RECURSIVE }
	// Diagnostic only: each option transition starts from a fresh clone of
	// the same pinned source, without an ID mapping.
	for _, probe := range []struct {
		name string
		set uint64
		clear uint64
	}{
		{"noop", 0, 0},
		{"readonly", unix.MOUNT_ATTR_RDONLY, 0},
		{"nosuid", unix.MOUNT_ATTR_NOSUID, 0},
		{"noexec", unix.MOUNT_ATTR_NOEXEC, 0},
		{"nodiratime", unix.MOUNT_ATTR_NODIRATIME, 0},
		{"noatime", unix.MOUNT_ATTR_NOATIME, unix.MOUNT_ATTR__ATIME},
		{"relatime", unix.MOUNT_ATTR_RELATIME, unix.MOUNT_ATTR__ATIME},
		{"strictatime", unix.MOUNT_ATTR_STRICTATIME, unix.MOUNT_ATTR__ATIME},
		{"non-atime", attrSet &^ unix.MOUNT_ATTR__ATIME, 0},
		{"full", attrSet, attrClr},
	} {
		probeFD, cloneErr := unix.OpenTree(int(source.Fd()), "", openTreeFlags)
		if cloneErr != nil {
			log.Warningf("IDMAP-ATTRIBUTE name=%s cloneErr=%v", probe.name, cloneErr)
			continue
		}
		var initial, final unix.Statfs_t
		initialErr := unix.Fstatfs(probeFD, &initial)
		probeAttrs := &unix.MountAttr{Attr_set: probe.set, Attr_clr: probe.clear}
		optionErr := unix.MountSetattr(probeFD, "", optionFlags, probeAttrs)
		finalErr := unix.Fstatfs(probeFD, &final)
		log.Warningf("IDMAP-ATTRIBUTE name=%s sourceFD=%d optionFlags=%#x set=%#x clear=%#x before=%#x initialErr=%v after=%#x finalErr=%v optionErr=%v", probe.name, source.Fd(), optionFlags, probe.set, probe.clear, initial.Flags, initialErr, final.Flags, finalErr, optionErr)
		unix.Close(probeFD)
	}
	err = unix.MountSetattr(fd, "", optionFlags, attrs)
	log.Warningf("IDMAP-CONTROL context=%s options flags=%#x attrs=%+v err=%v", context, optionFlags, attrs, err)
	var after unix.Statfs_t
	afterErr := unix.Fstatfs(int(source.Fd()), &after)
	log.Warningf("IDMAP-CONTROL context=%s sourceFlagsBefore=%#x after=%#x err=%v", context, before.Flags, after.Flags, afterErr)
	if err != nil { unix.Close(fd); return nil, fmt.Errorf("diagnostic option attributes: %w", err) }
	setattrFlags := uint(unix.AT_EMPTY_PATH)
	if slices.Contains(req.Mount.Options, "ridmap") {
		setattrFlags |= unix.AT_RECURSIVE
	}

	attr := &unix.MountAttr{
		Attr_set:  unix.MOUNT_ATTR_IDMAP,
		Userns_fd: uint64(usernsFD.Fd()),
	}

	err = unix.MountSetattr(fd, "", setattrFlags, attr)
	log.Warningf("IDMAP-CONTROL context=%s idmap flags=%#x attrs=%+v err=%v", context, setattrFlags, attr, err)
	if err != nil {
		unix.Close(fd)
		return nil, fmt.Errorf("mount_setattr(%q) failed: %w", req.Mount.Source, err)
	}

	var mapped unix.Statfs_t
	mappedErr := unix.Fstatfs(fd, &mapped)
	var finalSource unix.Statfs_t
	finalErr := unix.Fstatfs(int(source.Fd()), &finalSource)
	log.Warningf("IDMAP-CONTROL context=%s post-IDMAP cloneFlags=%#x cloneErr=%v sourceFlags=%#x sourceErr=%v", context, mapped.Flags, mappedErr, finalSource.Flags, finalErr)
	return os.NewFile(uintptr(fd), req.Mount.Source), nil
}

func (rpc *goferToHostRPC) handleRequest(req *openMountRequest) {
	defer close(req.done)

	fd, err := os.OpenFile(req.args.Mount.Source, unix.O_PATH|unix.O_CLOEXEC, 0)
	if err != nil {
		req.done <- err
		return
	}

	if req.userns != nil {
		defer fd.Close()
		mount, err := openIDMappedMount(req.args, fd, req.userns, "gofer-options-first")
		if err != nil { req.done <- err; return }
		req.result.Files = []*os.File{mount}
		return
	}
	req.result.Files = []*os.File{fd}
}

func (rpc *goferToHostRPC) openMountThread() error {
	if err := unix.Unshare(unix.CLONE_FS); err != nil {
		return fmt.Errorf("open mount thread: unshare filesystem attributes: %w", err)
	}
	selfUserNS, selfErr := os.Readlink("/proc/thread-self/ns/user")
	goferUserNS, goferErr := os.Readlink(fmt.Sprintf("/proc/%d/ns/user", rpc.goferPID))
	log.Warningf("IDMAP-NS self=%s selfErr=%v gofer=%s goferErr=%v euid=%d", selfUserNS, selfErr, goferUserNS, goferErr, os.Geteuid())
	nsFd, err := os.Open(fmt.Sprintf("/proc/%d/ns/mnt", rpc.goferPID))
	if err != nil {
		return fmt.Errorf("open mount thread: open container mntns: %w", err)
	}
	defer nsFd.Close()
	if err := unix.Setns(int(nsFd.Fd()), unix.CLONE_NEWNS); err != nil {
		return fmt.Errorf("open mount thread: join container mntns: %w", err)
	}
	for req := range rpc.openMountRequests {
		rpc.handleRequest(req)
	}
	return nil
}

// OpenMount opens a specified mount and returns a file descriptor to it. It is
// used when the mount isn't accessible from the gofer user namespace.
func (rpc *goferToHostRPC) OpenMount(reqArg *OpenMountArgs, res *OpenMountResult) error {
	rpc.mu.Lock()
	defer rpc.mu.Unlock()

	if rpc.openMountRequests == nil {
		rpc.openMountRequests = make(chan *openMountRequest)
		go func() {
			// This goroutine holds the current threads forever. It
			// never exits, because child processes can set
			// PDEATHSIG. It can't serve other go-routines, because
			// it does unshare CLONE_FS.
			runtime.LockOSThread()
			if err := rpc.openMountThread(); err != nil {
				for req := range rpc.openMountRequests {
					req.done <- err
				}
			}
			panic("unreachable")
		}()
	}
	var userns *os.File
	if specutils.IsIDMappedMount(*reqArg.Mount) {
		var err error
		userns, err = createIDMappedUserNS(reqArg.Mount.UIDMappings, reqArg.Mount.GIDMappings)
		if err != nil { return err }
		defer userns.Close()
	}
	req := openMountRequest{
		args:   reqArg,
		userns: userns,
		result: res,
		done:   make(chan error),
	}
	rpc.openMountRequests <- &req
	if err := <-req.done; err != nil {
		return err
	}
	return nil
}

func diagnosticMountAttrs(flags uint32) (attrSet uint64, attrClr uint64) {
	if flags&unix.MS_RDONLY != 0 {
		attrSet |= unix.MOUNT_ATTR_RDONLY
	}
	if flags&unix.MS_NOSUID != 0 {
		attrSet |= unix.MOUNT_ATTR_NOSUID
	}
	if flags&unix.MS_NODEV != 0 {
		attrSet |= unix.MOUNT_ATTR_NODEV
	}
	if flags&unix.MS_NOEXEC != 0 {
		attrSet |= unix.MOUNT_ATTR_NOEXEC
	}
	if flags&unix.MS_NODIRATIME != 0 {
		attrSet |= unix.MOUNT_ATTR_NODIRATIME
	}

	if flags&unix.MS_NOATIME != 0 {
		attrSet |= unix.MOUNT_ATTR_NOATIME
		attrClr |= unix.MOUNT_ATTR__ATIME
	} else if flags&unix.MS_RELATIME != 0 {
		attrSet |= unix.MOUNT_ATTR_RELATIME
		attrClr |= unix.MOUNT_ATTR__ATIME
	} else if flags&unix.MS_STRICTATIME != 0 {
		attrSet |= unix.MOUNT_ATTR_STRICTATIME
		attrClr |= unix.MOUNT_ATTR__ATIME
	}

	return attrSet, attrClr
}
