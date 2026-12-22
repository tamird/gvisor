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

package ktime

import (
	"math"
	"runtime"
	"testing"
	"time"

	"gvisor.dev/gvisor/pkg/atomicbitops"
)

// testSampledClock is a SampledClock whose Now and Latest times the test
// sets. It counts the calls to Now. If latestCalled is not nil, Latest sends
// to it.
type testSampledClock struct {
	WallRateClock
	NoClockEvents
	now          atomicbitops.Int64
	latest       atomicbitops.Int64
	nowCalls     atomicbitops.Int64
	latestCalled chan struct{}
}

func (c *testSampledClock) Now() Time {
	now := FromNanoseconds(c.now.Load())
	// Count the call after the load, so that a test that observes the call
	// can change the time without an effect on the call.
	c.nowCalls.Add(1)
	return now
}

func (c *testSampledClock) Latest() Time {
	if c.latestCalled != nil {
		c.latestCalled <- struct{}{}
	}
	return FromNanoseconds(c.latest.Load())
}

func (c *testSampledClock) NewTimer(l Listener) Timer {
	return NewSampledTimer(c, l)
}

// testListener counts expirations. If notified is not nil, NotifyTimer sends
// to it, and then waits for release.
type testListener struct {
	exp      atomicbitops.Uint64
	notified chan struct{}
	release  chan struct{}
}

func (l *testListener) NotifyTimer(exp uint64) {
	l.exp.Add(exp)
	if l.notified != nil {
		l.notified <- struct{}{}
		<-l.release
	}
}

// newTestSampledTimer returns a SampledTimer of c and l that expires once at
// next, an hour after the time of c. The goroutine of the timer does not read
// c after newTestSampledTimer returns.
func newTestSampledTimer(t *testing.T, c *testSampledClock, l Listener) *SampledTimer {
	timer := NewSampledTimer(c, l)
	t.Cleanup(timer.Destroy)
	// Wait for the goroutine of the timer to start its first tick, which
	// reads c. Its next tick is an hour later.
	for c.nowCalls.Load() == 0 {
		runtime.Gosched()
	}
	timer.Set(Setting{Enabled: true, Next: FromNanoseconds(c.now.Load()).Add(time.Hour)}, nil)
	return timer
}

func TestSampledTimerUpdate(t *testing.T) {
	c := &testSampledClock{}
	var l testListener
	timer := newTestSampledTimer(t, c, &l)
	next := int64(time.Hour)

	check := func(name string, wantNowCalls bool, wantExp uint64) {
		t.Helper()
		before := c.nowCalls.Load()
		timer.Update()
		if got := c.nowCalls.Load() != before; got != wantNowCalls {
			t.Errorf("%s: Update called Now: got %t, want %t", name, got, wantNowCalls)
		}
		if got := l.exp.Load(); got != wantExp {
			t.Errorf("%s: got %d expirations, want %d", name, got, wantExp)
		}
	}

	c.now.Store(next)
	c.latest.Store(next - 1)
	check("Latest before the expiration", false, 0)
	c.latest.Store(next)
	c.now.Store(next - 1)
	check("Now before the expiration", true, 0)
	c.now.Store(next)
	timer.Pause()
	// The clock can be unavailable during restore.
	check("paused", false, 0)

	// Resume also starts a tick, and exactly one of it and Update records
	// the expiration.
	timer.Resume()
	timer.Update()
	if got := l.exp.Load(); got != 1 {
		t.Errorf("at the expiration: got %d expirations, want 1", got)
	}
	if got := timer.next.Load(); got != math.MaxInt64 {
		t.Errorf("after the expiration: next = %d, want math.MaxInt64", got)
	}
}

func TestSampledTimerUpdateWaitsForNotification(t *testing.T) {
	c := &testSampledClock{}
	l := testListener{
		notified: make(chan struct{}),
		release:  make(chan struct{}),
	}
	timer := newTestSampledTimer(t, c, &l)
	next := int64(time.Hour)

	// Start a notification, and hold it in progress.
	c.now.Store(next)
	c.latest.Store(next)
	firstDone := make(chan struct{})
	go func() {
		defer close(firstDone)
		timer.Update()
	}()
	<-l.notified
	if got := timer.next.Load(); got != math.MinInt64 {
		t.Errorf("during notification: next = %d, want math.MinInt64", got)
	}

	// Latest is before the expiration, but Update still waits for the
	// notification in progress.
	c.latest.Store(next - 1)
	c.latestCalled = make(chan struct{}, 1)
	secondDone := make(chan struct{})
	go func() {
		defer close(secondDone)
		timer.Update()
	}()
	<-c.latestCalled
	select {
	case <-secondDone:
		t.Fatal("Update returned during a notification")
	default:
	}
	close(l.release)
	<-firstDone
	<-secondDone
	if got := l.exp.Load(); got != 1 {
		t.Errorf("got %d expirations, want 1", got)
	}
	if got := timer.next.Load(); got != math.MaxInt64 {
		t.Errorf("after notification: next = %d, want math.MaxInt64", got)
	}
}
