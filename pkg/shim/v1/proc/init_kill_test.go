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

package proc

import (
	"context"
	"errors"
	"testing"
	"time"

	"golang.org/x/sys/unix"
)

func TestKillAllWedgedRunscReturnsAndSparesSandbox(t *testing.T) {
	t.Parallel()
	p := newRuntimeWedgedInit(t)
	// A pinned sandbox makes an escalation past runsc kill possible.
	p.Sandbox = true
	_, pipe := pinnedTestProcess(t, p)

	start := time.Now()
	p.KillAll(context.Background())
	requireBounded(t, start)

	// The shim must not escalate past runsc kill.
	requireLiveProcessFor(t, pipe, 500*time.Millisecond)
}

func TestKillWedgedRunscTimesOut(t *testing.T) {
	t.Parallel()
	p := newRuntimeWedgedInit(t)
	start := time.Now()
	// kill sets its own deadline, which has no cause.
	if err := p.kill(context.Background(), uint32(unix.SIGTERM), false); !errors.Is(err, context.DeadlineExceeded) {
		t.Fatalf("kill error = %v, want %v", err, context.DeadlineExceeded)
	}
	requireBounded(t, start)
}
