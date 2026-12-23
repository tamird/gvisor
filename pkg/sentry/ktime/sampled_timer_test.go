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
	"testing"
	"time"

	"gvisor.dev/gvisor/pkg/atomicbitops"
)

// testSampledClock is a SampledClock whose time the test sets.
type testSampledClock struct {
	WallRateClock
	NoClockEvents
	now atomicbitops.Int64
}

func (c *testSampledClock) Now() Time {
	return FromNanoseconds(c.now.Load())
}

func (c *testSampledClock) NewTimer(l Listener) Timer {
	return NewSampledTimer(c, l)
}

// testListener counts expirations.
type testListener struct {
	exp atomicbitops.Uint64
}

func (l *testListener) NotifyTimer(exp uint64) {
	l.exp.Add(exp)
}

func TestSampledTimerUpdate(t *testing.T) {
	c := &testSampledClock{}
	l := &testListener{}
	timer := NewSampledTimer(c, l)
	defer timer.Destroy()
	timer.Set(Setting{Enabled: true, Next: FromNanoseconds(int64(time.Hour))}, nil)
	for _, test := range []struct {
		name string
		now  time.Duration
		want uint64
	}{
		{
			name: "before the expiration",
			now:  time.Hour - 1,
			want: 0,
		},
		{
			name: "at the expiration",
			now:  time.Hour,
			want: 1,
		},
		{
			name: "after the expiration",
			now:  2 * time.Hour,
			want: 1,
		},
	} {
		c.now.Store(int64(test.now))
		timer.Update()
		if got := l.exp.Load(); got != test.want {
			t.Errorf("%s: got %d expirations, want %d", test.name, got, test.want)
		}
	}
}

func TestSampledTimerUpdateNotResumed(t *testing.T) {
	c := &testSampledClock{}
	l := &testListener{}
	c.now.Store(int64(time.Hour))
	// This is the state of a SampledTimer that was not paused during save.
	timer := SampledTimer{
		clock:    c,
		listener: l,
		setting:  Setting{Enabled: true, Next: FromNanoseconds(int64(time.Hour))},
	}
	timer.Update()
	if got := l.exp.Load(); got != 0 {
		t.Errorf("got %d expirations, want 0", got)
	}
}
