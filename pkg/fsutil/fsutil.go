// Copyright 2022 The gVisor Authors.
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

// Package fsutil contains filesystem utilities that can be shared between the
// sentry and other sandbox components.
package fsutil

import "golang.org/x/sys/unix"

// SelfFilestorePrefix is the prefix of the self filestore file name.
const SelfFilestorePrefix = ".gvisor.filestore."

// DirentHandler is a function that handles a dirent.
type DirentHandler func(ino uint64, off int64, ftype uint8, name string, reclen uint16)

// ForEachDirent retrieves all dirents from dirfd using getdents64(2) and
// invokes handleDirent on them.
func ForEachDirent(dirfd int, handleDirent DirentHandler) error {
	if _, err := unix.Seek(dirfd, unix.SEEK_SET, 0); err != nil {
		return err
	}
	var direntsBuf [8192]byte
	for {
		n, err := unix.Getdents(dirfd, direntsBuf[:])
		if err != nil {
			return err
		}
		if n <= 0 {
			return nil
		}
		ParseDirents(direntsBuf[:n], handleDirent)
	}
}

// DirentNames retrieves all dirents from dirfd using getdents64(2) and returns
// all the recorded dirent names.
func DirentNames(dirfd int) ([]string, error) {
	var names []string
	err := ForEachDirent(dirfd, func(_ uint64, _ int64, _ uint8, name string, _ uint16) {
		names = append(names, name)
	})
	return names, err
}

// fallocateAttempts is the maximum number of times that Fallocate calls
// fallocate(2). A signal rarely arrives at a thread that is already in a
// syscall, so a few attempts are usually enough. But some signals, such as
// the per-thread SIGPROF of Go CPU profiling, can interrupt every call to a
// slow fallocate(2). After fallocateAttempts calls, Fallocate returns EINTR to
// the caller.
const fallocateAttempts = 8

// Fallocate calls fallocate(2). If it fails with EINTR, Fallocate tries again,
// up to fallocateAttempts times in total.
//
// Host fallocate(2) can fail with EINTR when a signal arrives during the call.
// The Go runtime sends signals to its own threads, for example to preempt a
// goroutine. A signal that is sent just before the thread enters
// fallocate(2) arrives during the call. The number of attempts is limited
// because some filesystems undo the allocation when they return EINTR, so
// frequent signals could otherwise prevent progress.
func Fallocate(fd int, mode uint32, off, length int64) error {
	var err error
	for range fallocateAttempts {
		if err = unix.Fallocate(fd, mode, off, length); err != unix.EINTR {
			break
		}
	}
	return err
}

// RenameAt is a convenience wrapper to make the renameat syscall.
//
// RenameAt is equivalent to RenameAt2 with a zero flags argument.
func RenameAt(oldDirFD int, oldName string, newDirFD int, newName string) error {
	return RenameAt2(oldDirFD, oldName, newDirFD, newName, 0)
}
