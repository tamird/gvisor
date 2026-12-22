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

package timerfd

import (
	"testing"
	"time"

	"gvisor.dev/gvisor/pkg/abi/linux"
	"gvisor.dev/gvisor/pkg/atomicbitops"
	"gvisor.dev/gvisor/pkg/context"
	"gvisor.dev/gvisor/pkg/sentry/contexttest"
	"gvisor.dev/gvisor/pkg/sentry/ktime"
	"gvisor.dev/gvisor/pkg/sentry/vfs"
	"gvisor.dev/gvisor/pkg/sync"
	"gvisor.dev/gvisor/pkg/usermem"
	"gvisor.dev/gvisor/pkg/waiter"
)

// testClock is a ktime.SampledClock that reads the host monotonic time.
type testClock struct {
	ktime.WallRateClock
	ktime.NoClockEvents
}

var testClockStart = time.Now()

// Now implements ktime.Clock.Now.
func (*testClock) Now() ktime.Time {
	return ktime.FromNanoseconds(time.Since(testClockStart).Nanoseconds())
}

// Latest implements ktime.SampledClock.Latest.
func (*testClock) Latest() ktime.Time {
	return ktime.MaxTime
}

// SupportsTimers implements ktime.Clock.SupportsTimers.
func (*testClock) SupportsTimers() bool {
	return true
}

// NewTimer implements ktime.Clock.NewTimer.
func (c *testClock) NewTimer(l ktime.Listener) ktime.Timer {
	return ktime.NewSampledTimer(c, l)
}

func newTimerFD(t *testing.T, ctx context.Context, vfsObj *vfs.VirtualFilesystem, clock ktime.SampledClock, set *Set) (*vfs.FileDescription, *TimerFileDescription) {
	t.Helper()
	fd, err := New(ctx, vfsObj, clock, linux.O_RDONLY, set)
	if err != nil {
		t.Fatalf("New: %v", err)
	}
	t.Cleanup(func() { fd.DecRef(ctx) })
	return fd, fd.Impl().(*TimerFileDescription)
}

func newVFS(t *testing.T, ctx context.Context) *vfs.VirtualFilesystem {
	t.Helper()
	vfsObj := &vfs.VirtualFilesystem{}
	if err := vfsObj.Init(ctx); err != nil {
		t.Fatalf("VirtualFilesystem.Init: %v", err)
	}
	t.Cleanup(func() { vfsObj.Release(ctx) })
	return vfsObj
}

func newEpoll(t *testing.T, ctx context.Context, vfsObj *vfs.VirtualFilesystem) (*vfs.FileDescription, *vfs.EpollInstance) {
	t.Helper()
	epfd, err := vfsObj.NewEpollInstanceFD(ctx)
	if err != nil {
		t.Fatalf("NewEpollInstanceFD: %v", err)
	}
	t.Cleanup(func() { epfd.DecRef(ctx) })
	return epfd, epfd.Impl().(*vfs.EpollInstance)
}

// Epoll instances, a waiter like the one of O_ASYNC, and readers all use one
// periodic timer fd at the same time. Run with the race detector.
func TestConcurrentWaiters(t *testing.T) {
	ctx := contexttest.Context(t)
	vfsObj := newVFS(t, ctx)
	var set Set
	clock := &testClock{}
	fd, tfd := newTimerFD(t, ctx, vfsObj, clock, &set)

	type interest struct {
		ep     *vfs.EpollInstance
		file   *vfs.FileDescription
		events uint32
	}
	var interests []interest
	for _, events := range []uint32{
		linux.EPOLLIN,
		linux.EPOLLIN | linux.EPOLLET,
		linux.EPOLLIN | linux.EPOLLONESHOT,
		linux.EPOLLIN | linux.EPOLLET | linux.EPOLLONESHOT,
	} {
		for range 2 {
			_, ep := newEpoll(t, ctx, vfsObj)
			interests = append(interests, interest{ep, fd, events})
		}
	}
	// An epoll instance that watches another one.
	innerFD, inner := newEpoll(t, ctx, vfsObj)
	_, outer := newEpoll(t, ctx, vfsObj)
	interests = append(interests,
		interest{inner, fd, linux.EPOLLIN | linux.EPOLLET},
		interest{outer, innerFD, linux.EPOLLIN})
	for _, i := range interests {
		if err := i.ep.AddInterest(i.file, 0, linux.EpollEvent{Events: i.events}); err != nil {
			t.Fatalf("AddInterest: %v", err)
		}
	}

	var asyncNotifications atomicbitops.Uint64
	asyncEntry := waiter.NewFunctionEntry(waiter.ReadableEvents, func(waiter.EventMask) {
		asyncNotifications.Add(1)
	})
	if err := fd.EventRegister(&asyncEntry); err != nil {
		t.Fatalf("EventRegister: %v", err)
	}
	defer fd.EventUnregister(&asyncEntry)

	const period = 50 * time.Microsecond
	s, err := ktime.SettingFromSpec(period, period, clock)
	if err != nil {
		t.Fatalf("SettingFromSpec: %v", err)
	}
	tfd.SetTime(clock, s)
	defer tfd.SetTime(clock, ktime.Setting{})

	const iterations = 2000
	var wg sync.WaitGroup
	run := func(f func()) {
		wg.Add(1)
		go func() {
			defer wg.Done()
			for range iterations {
				f()
			}
		}()
	}
	for _, i := range interests {
		run(func() { i.ep.UpdateEvents() })
		run(func() {
			if len(i.ep.ReadEvents(nil, 1)) != 0 && i.events&linux.EPOLLONESHOT != 0 {
				if err := i.ep.ModifyInterest(i.file, 0, linux.EpollEvent{Events: i.events}); err != nil {
					t.Errorf("ModifyInterest: %v", err)
				}
			}
		})
	}
	for range 4 {
		run(func() { fd.Readiness(waiter.ReadableEvents) })
	}
	var reads atomicbitops.Uint64
	for range 2 {
		run(func() {
			var buf [8]byte
			if n, _ := fd.Read(ctx, usermem.BytesIOSequence(buf[:]), vfs.ReadOptions{}); n != 0 {
				reads.Add(1)
			}
		})
	}
	wg.Wait()
	// The timer still works.
	for reads.Load() == 0 {
		var buf [8]byte
		if n, _ := fd.Read(ctx, usermem.BytesIOSequence(buf[:]), vfs.ReadOptions{}); n != 0 {
			reads.Add(1)
		}
	}
	if asyncNotifications.Load() == 0 {
		t.Errorf("waiter got no notifications")
	}
}
