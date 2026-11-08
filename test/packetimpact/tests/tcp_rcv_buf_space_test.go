// Copyright 2020 The gVisor Authors.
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

package tcp_rcv_buf_space_test

import (
	"context"
	"flag"
	"testing"
	"time"

	"golang.org/x/sys/unix"
	"gvisor.dev/gvisor/pkg/tcpip/header"
	"gvisor.dev/gvisor/test/packetimpact/testbench"
)

func init() {
	testbench.Initialize(flag.CommandLine)
}

// TestReduceRecvBuf verifies that a reduced receive buffer can drop in-window
// data before the application drains it.
func TestReduceRecvBuf(t *testing.T) {
	dut := testbench.NewDUT(t)
	listenFd, remotePort := dut.CreateListener(t, unix.SOCK_STREAM, unix.IPPROTO_TCP, 1)
	defer dut.Close(t, listenFd)
	conn := dut.Net.NewTCPIPv4(t, testbench.TCP{DstPort: &remotePort}, testbench.TCP{SrcPort: &remotePort})
	defer conn.Close(t)

	conn.Connect(t)
	acceptFd, _ := dut.Accept(t, listenFd)
	defer dut.Close(t, acceptFd)

	// Set a small receive buffer for the test.
	const rcvBufSz = 4096
	dut.SetSockOptInt(t, acceptFd, unix.SOL_SOCKET, unix.SO_RCVBUF, rcvBufSz)

	// Retrieve the actual buffer.
	bufSz := dut.GetSockOptInt(t, acceptFd, unix.SOL_SOCKET, unix.SO_RCVBUF)

	// Generate a payload of 1 more than the actual buffer size used by the
	// DUT.
	sampleData := testbench.GenerateRandomPayload(t, int(bufSz)+1)
	// Observe the DUT's ACK for each segment before sending the next. A
	// duplicate ACK identifies the first gap without draining the socket
	// while data is still in flight.
	synAck := conn.SynAck(t)
	wire := dut.Net.NewIPv4Conn(t, testbench.IPv4{}, testbench.IPv4{})
	defer wire.Close(t)
	ack := uint32(*conn.LocalSeqNum(t))
	want := testbench.Layers{nil, nil, &testbench.TCP{
		SrcPort: synAck.SrcPort,
		DstPort: synAck.DstPort,
		Flags:   testbench.TCPFlags(header.TCPFlagAck),
	}}

	const pktSize = 1400
	acknowledged := 0
	for acknowledged < len(sampleData) {
		n := min(pktSize, len(sampleData)-acknowledged)
		conn.Send(t, testbench.TCP{Flags: testbench.TCPFlags(header.TCPFlagAck)}, &testbench.Payload{Bytes: sampleData[acknowledged : acknowledged+n]})
		frame, err := wire.ExpectFrame(t, want, 3*time.Second)
		if err != nil {
			t.Fatalf("waiting for ACK after offering %d bytes: %v", acknowledged+n, err)
		}
		next := *frame[2].(*testbench.TCP).AckNum
		if next == ack {
			break
		}
		if next != ack+uint32(n) {
			t.Fatalf("DUT acknowledged %d bytes of a %d-byte segment", next-ack, n)
		}
		ack = next
		acknowledged += n
	}
	if acknowledged == 0 || acknowledged == len(sampleData) {
		t.Fatalf("DUT acknowledged %d of %d bytes, want a nonempty prefix", acknowledged, len(sampleData))
	}

	// First read should read < len(sampleData).
	// Follow up with non-blocking reads to drain the receive buffer in case
	// of partial reads.
	var totalRead int
	ret, _, err := dut.RecvWithErrno(context.Background(), t, acceptFd, int32(len(sampleData)), 0)
	if ret == -1 {
		t.Fatalf("dut.RecvWithErrno(ctx, t, %d, %d, 0) = %d,_, %s", acceptFd, int32(len(sampleData)), ret, err)
	}
	if ret == 0 {
		t.Fatalf("dut.RecvWithErrno(ctx, t, %d, %d, 0) returned 0 bytes", acceptFd, int32(len(sampleData)))
	}
	totalRead += int(ret)

	for totalRead < len(sampleData) {
		ret, _, err := dut.RecvWithErrno(context.Background(), t, acceptFd, int32(len(sampleData)-totalRead), unix.MSG_DONTWAIT)
		if ret == -1 {
			if err == unix.EAGAIN {
				break
			}
			t.Fatalf("dut.RecvWithErrno(ctx, t, %d, %d, unix.MSG_DONTWAIT) failed: %s", acceptFd, int32(len(sampleData)-totalRead), err)
		}
		if ret == 0 {
			t.Fatalf("dut.RecvWithErrno(ctx, t, %d, %d, unix.MSG_DONTWAIT) returned 0 bytes", acceptFd, int32(len(sampleData)-totalRead))
		}
		totalRead += int(ret)
	}

	if totalRead != acknowledged {
		t.Fatalf("read %d bytes, but DUT acknowledged %d", totalRead, acknowledged)
	}

	// The accepted prefix has been drained.
	if ret, got, err := dut.RecvWithErrno(context.Background(), t, acceptFd, int32(len(sampleData)), unix.MSG_DONTWAIT); got != nil || ret != -1 || err != unix.EAGAIN {
		t.Fatalf("expected no packets but got: %s", got)
	}
}
