// Copyright 2026 The gVisor Authors.
//
// Licensed under the Apache License, Version 2.0 (the "License");
// you may not use this file except in compliance with the License.
// You may obtain a copy of the License at
//
//     https://www.apache.org/licenses/LICENSE-2.0
//
// Unless required by applicable law or agreed to in writing, software
// distributed under the License is distributed on an "AS IS" BASIS,
// WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
// See the License for the specific language governing permissions and
// limitations under the License.

package sandbox

import (
	"bytes"
	"debug/elf"
	"encoding/binary"
	"fmt"
	"os"
	"path/filepath"
	"runtime"
)

// The init process of the sandbox keeps the sandbox alive for Exec calls. It
// is a program that New writes to initHostDir in the bundle directory, and
// that the sandbox mounts read-only at initDir. Thus it does not depend on the
// programs in the sandbox.
const (
	initHostDir = "init"
	initDir     = "/.sandboxexec"
	initName    = "init"
)

// initArgs is the command line of the init process.
var initArgs = []string{initDir + "/" + initName}

// initProgram returns a static ELF executable for goarch that calls
// ppoll(NULL, 0, NULL, NULL) in a loop. Without file descriptors and without a
// timeout, ppoll returns only when a signal handler runs, and the program has
// no signal handlers.
func initProgram(goarch string) ([]byte, error) {
	var machine elf.Machine
	var code []byte
	switch goarch {
	case "amd64":
		machine = elf.EM_X86_64
		code = []byte{
			0x31, 0xff, // xor %edi, %edi
			0x31, 0xf6, // xor %esi, %esi
			0x31, 0xd2, // xor %edx, %edx
			0x45, 0x31, 0xd2, // xor %r10d, %r10d
			0xb8, 0x0f, 0x01, 0x00, 0x00, // mov $271 (SYS_ppoll), %eax
			0x0f, 0x05, // syscall
			0xeb, 0xee, // jmp to the first instruction
		}
	case "arm64":
		machine = elf.EM_AARCH64
		code = []byte{
			0x00, 0x00, 0x80, 0xd2, // mov x0, #0
			0x01, 0x00, 0x80, 0xd2, // mov x1, #0
			0x02, 0x00, 0x80, 0xd2, // mov x2, #0
			0x03, 0x00, 0x80, 0xd2, // mov x3, #0
			0x28, 0x09, 0x80, 0xd2, // mov x8, #73 (SYS_ppoll)
			0x01, 0x00, 0x00, 0xd4, // svc #0
			0xfa, 0xff, 0xff, 0x17, // b to the first instruction
		}
	default:
		return nil, fmt.Errorf("no init program for GOARCH %q", goarch)
	}

	// The file is an ELF header, two program headers and the code, which is
	// loaded with the headers at vaddr. The PT_GNU_STACK header makes the
	// stack not executable.
	const (
		vaddr      = 0x400000
		headerSize = 64
		progSize   = 56
		progNum    = 2
	)
	size := uint64(headerSize + progNum*progSize + len(code))
	var b bytes.Buffer
	header := elf.Header64{
		Type:      uint16(elf.ET_EXEC),
		Machine:   uint16(machine),
		Version:   uint32(elf.EV_CURRENT),
		Entry:     vaddr + headerSize + progNum*progSize,
		Phoff:     headerSize,
		Ehsize:    headerSize,
		Phentsize: progSize,
		Phnum:     progNum,
	}
	copy(header.Ident[:], elf.ELFMAG)
	header.Ident[elf.EI_CLASS] = byte(elf.ELFCLASS64)
	header.Ident[elf.EI_DATA] = byte(elf.ELFDATA2LSB)
	header.Ident[elf.EI_VERSION] = byte(elf.EV_CURRENT)
	binary.Write(&b, binary.LittleEndian, &header)
	binary.Write(&b, binary.LittleEndian, &elf.Prog64{
		Type:   uint32(elf.PT_LOAD),
		Flags:  uint32(elf.PF_R | elf.PF_X),
		Vaddr:  vaddr,
		Paddr:  vaddr,
		Filesz: size,
		Memsz:  size,
		Align:  0x1000,
	})
	binary.Write(&b, binary.LittleEndian, &elf.Prog64{
		Type:  uint32(elf.PT_GNU_STACK),
		Flags: uint32(elf.PF_R | elf.PF_W),
		Align: 0x10,
	})
	b.Write(code)
	return b.Bytes(), nil
}

// writeInit writes the init program to a new directory initHostDir in
// bundleDir.
func writeInit(bundleDir string) error {
	prog, err := initProgram(runtime.GOARCH)
	if err != nil {
		return err
	}
	dir := filepath.Join(bundleDir, initHostDir)
	if err := os.Mkdir(dir, 0755); err != nil {
		return err
	}
	if err := writeInitFile(dir, prog); err != nil {
		os.RemoveAll(dir)
		return err
	}
	return nil
}

// writeInitFile writes prog to initName in dir. Any user of the sandbox can
// run it: os.Mkdir and os.OpenFile apply the umask, so writeInitFile sets the
// modes explicitly.
func writeInitFile(dir string, prog []byte) error {
	if err := os.Chmod(dir, 0755); err != nil {
		return err
	}
	f, err := os.OpenFile(filepath.Join(dir, initName), os.O_WRONLY|os.O_CREATE|os.O_EXCL, 0555)
	if err != nil {
		return err
	}
	if err := f.Chmod(0555); err != nil {
		f.Close()
		return err
	}
	if _, err := f.Write(prog); err != nil {
		f.Close()
		return err
	}
	return f.Close()
}
