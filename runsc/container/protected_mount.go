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

package container

import (
	"bufio"
	"fmt"
	"os"
	"path/filepath"
	"runtime"
	"slices"
	"strconv"
	"strings"
	"syscall"

	specs "github.com/opencontainers/runtime-spec/specs-go"
	"golang.org/x/sys/unix"
	"gvisor.dev/gvisor/runsc/specutils"
)

type protectedMountRequest struct {
	mount specs.Mount
	flags uint32
}

func protectedMountRequests(mounts []specs.Mount, mountConfs specutils.GoferMountConfFlags) ([]protectedMountRequest, error) {
	var reqs []protectedMountRequest
	mountConfIdx := 1 // Index 0 is the root filesystem.
	for _, mount := range mounts {
		if !specutils.HasMountConfig(mount) {
			continue
		}
		if mountConfIdx >= len(mountConfs) {
			return nil, fmt.Errorf("missing gofer mount configuration for %q", mount.Destination)
		}
		mountConf := mountConfs[mountConfIdx]
		mountConfIdx++
		if !mountConf.ShouldUseLisafs() || !specutils.IsIDMappedMount(mount) {
			continue
		}
		flags := specutils.OptionsToFlags(mount.Options) | unix.MS_BIND
		if mountConf.ShouldUseOverlayfs() {
			flags |= unix.MS_RDONLY
		}
		reqs = append(reqs, protectedMountRequest{mount: mount, flags: flags})
	}
	return reqs, nil
}

func createIDMappedUserNS(uidMappings, gidMappings []specs.LinuxIDMapping) (*os.File, error) {
	var sysUIDMaps []syscall.SysProcIDMap
	for _, m := range uidMappings {
		sysUIDMaps = append(sysUIDMaps, syscall.SysProcIDMap{ContainerID: int(m.ContainerID), HostID: int(m.HostID), Size: int(m.Size)})
	}
	var sysGIDMaps []syscall.SysProcIDMap
	for _, m := range gidMappings {
		sysGIDMaps = append(sysGIDMaps, syscall.SysProcIDMap{ContainerID: int(m.ContainerID), HostID: int(m.HostID), Size: int(m.Size)})
	}

	// Pdeathsig is tied to the spawning thread. Keep it alive until the helper
	// has been killed and reaped.
	runtime.LockOSThread()
	defer runtime.UnlockOSThread()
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

	pidfdUsed := false
	proc.WithHandle(func(uintptr) { pidfdUsed = true })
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

func openIDMappedMount(req protectedMountRequest) (*os.File, error) {
	mountInfo, err := os.Open("/proc/thread-self/mountinfo")
	if err != nil {
		return nil, fmt.Errorf("opening mount information: %w", err)
	}
	defer mountInfo.Close()
	source, err := unix.Open(req.mount.Source, unix.O_PATH|unix.O_CLOEXEC, 0)
	if err != nil {
		return nil, fmt.Errorf("opening protected source %q: %w", req.mount.Source, err)
	}
	defer unix.Close(source)
	if err := checkProtectedSource(mountInfo, source); err != nil {
		return nil, fmt.Errorf("checking protected source %q: %w", req.mount.Source, err)
	}
	usernsFD, err := createIDMappedUserNS(req.mount.UIDMappings, req.mount.GIDMappings)
	if err != nil {
		return nil, err
	}
	defer usernsFD.Close()

	// Keep covering mounts until the gofer inherits the tree. Its namespace
	// can then enforce the inherited mount locks on a nonrecursive clone.
	openTreeFlags := uint(unix.OPEN_TREE_CLONE | unix.OPEN_TREE_CLOEXEC | unix.AT_RECURSIVE)
	fd, err := unix.OpenTree(source, "", openTreeFlags|unix.AT_EMPTY_PATH)
	if err != nil {
		return nil, fmt.Errorf("open_tree(%q) failed: %w", req.mount.Source, err)
	}
	// The intermediate namespace can still receive propagation from the
	// host. Mountinfo reports a change since open even if the mount was
	// removed again before the capture completed.
	if n, err := unix.Poll([]unix.PollFd{{Fd: int32(mountInfo.Fd()), Events: unix.POLLPRI}}, 0); err != nil || n != 0 {
		unix.Close(fd)
		if err != nil {
			return nil, fmt.Errorf("checking protected source mount changes: %w", err)
		}
		return nil, fmt.Errorf("mount namespace changed while capturing %q", req.mount.Source)
	}

	setattrFlags := uint(unix.AT_EMPTY_PATH)
	if req.flags&unix.MS_REC != 0 && slices.Contains(req.mount.Options, "ridmap") {
		setattrFlags |= unix.AT_RECURSIVE
	}
	if err := unix.MountSetattr(fd, "", setattrFlags, &unix.MountAttr{
		Attr_set:  unix.MOUNT_ATTR_IDMAP,
		Userns_fd: uint64(usernsFD.Fd()),
	}); err != nil {
		unix.Close(fd)
		return nil, fmt.Errorf("mount_setattr(%q) failed: %w", req.mount.Source, err)
	}

	atimeFlags := req.flags & (unix.MS_NOATIME | unix.MS_NODIRATIME | unix.MS_RELATIME | unix.MS_STRICTATIME)
	if atimeFlags != 0 {
		attrSet, attrClr := specutils.MountAttrsFromFlags(atimeFlags)
		flags := uint(unix.AT_EMPTY_PATH)
		if req.flags&unix.MS_REC != 0 {
			flags |= unix.AT_RECURSIVE
		}
		if err := unix.MountSetattr(fd, "", flags, &unix.MountAttr{Attr_set: attrSet, Attr_clr: attrClr}); err != nil {
			unix.Close(fd)
			return nil, fmt.Errorf("setting atime attributes on %q: %w", req.mount.Source, err)
		}
	}
	if err := unix.MountSetattr(fd, "", unix.AT_EMPTY_PATH|unix.AT_RECURSIVE, &unix.MountAttr{Propagation: unix.MS_SLAVE}); err != nil {
		unix.Close(fd)
		return nil, fmt.Errorf("making protected mount %q recursively slave: %w", req.mount.Source, err)
	}
	return os.NewFile(uintptr(fd), req.mount.Source), nil
}

// checkProtectedSource rejects mount trees that open_tree may prune. Compare
// mount IDs instead of paths, since a source may be reached through a symlink
// or renamed between lookup and capture.
func checkProtectedSource(mountInfo *os.File, source int) error {
	var st unix.Statx_t
	if err := unix.Statx(source, "", unix.AT_EMPTY_PATH, unix.STATX_MNT_ID, &st); err != nil {
		return err
	}
	if st.Mask&unix.STATX_MNT_ID == 0 {
		return fmt.Errorf("missing source mount ID")
	}
	root := strconv.FormatUint(st.Mnt_id, 10)
	parents := make(map[string]string)
	var unbindable []string
	scanner := bufio.NewScanner(mountInfo)
	for scanner.Scan() {
		fields := strings.Fields(scanner.Text())
		if len(fields) < 10 {
			return fmt.Errorf("malformed mount information")
		}
		end := slices.Index(fields[6:], "-")
		if end < 0 {
			return fmt.Errorf("malformed mount information")
		}
		parents[fields[0]] = fields[1]
		if slices.Contains(fields[6:6+end], "unbindable") {
			unbindable = append(unbindable, fields[0])
		}
	}
	if err := scanner.Err(); err != nil {
		return err
	}
	if _, ok := parents[root]; !ok {
		return fmt.Errorf("source mount is absent from mount information")
	}
	for _, id := range unbindable {
		for id != "" {
			if id == root {
				return fmt.Errorf("source is on a mount tree with an unbindable mount")
			}
			parent := parents[id]
			if parent == id {
				break
			}
			id = parent
		}
	}
	return nil
}

func stageProtectedMounts(stagingRoot string, reqs []protectedMountRequest) error {
	// Capture all sources before staging changes the mount tree. A source
	// can contain the staging path or resolve through it.
	mounts := make([]*os.File, 0, len(reqs))
	defer func() {
		for _, mount := range mounts {
			mount.Close()
		}
	}()
	for _, req := range reqs {
		mount, err := openIDMappedMount(req)
		if err != nil {
			return err
		}
		mounts = append(mounts, mount)
	}
	if err := unix.Mount("runsc-protected-mounts", stagingRoot, "tmpfs", unix.MS_NOSUID|unix.MS_NODEV|unix.MS_NOEXEC, ""); err != nil {
		return fmt.Errorf("mounting protected mount staging filesystem: %w", err)
	}
	for i, mount := range mounts {
		req := reqs[i]
		var err error
		var stat unix.Stat_t
		if err := unix.Fstat(int(mount.Fd()), &stat); err != nil {
			return fmt.Errorf("stat protected mount %q: %w", req.mount.Source, err)
		}
		target := filepath.Join(stagingRoot, fmt.Sprintf("%d", i))
		if stat.Mode&unix.S_IFMT == unix.S_IFDIR {
			err = os.Mkdir(target, 0700)
		} else {
			var targetFile *os.File
			targetFile, err = os.OpenFile(target, os.O_CREATE|os.O_EXCL, 0600)
			if err == nil {
				err = targetFile.Close()
			}
		}
		if err != nil {
			return fmt.Errorf("creating protected mount target: %w", err)
		}
		if err := unix.MoveMount(int(mount.Fd()), "", unix.AT_FDCWD, target, unix.MOVE_MOUNT_F_EMPTY_PATH); err != nil {
			return fmt.Errorf("attaching protected mount %q: %w", req.mount.Source, err)
		}
	}
	return nil
}
