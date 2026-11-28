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

package main

import (
	"context"
	"crypto/rand"
	"errors"
	"net"
	"os"
	"reflect"
	"strconv"
	"sync"
	"testing"
	"time"

	"google.golang.org/api/iterator"
	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/status"
)

func newFirestoreQuota(t *testing.T) *RateLimitController {
	t.Helper()
	endpoint := os.Getenv("FIRESTORE_EMULATOR_HOST")
	if endpoint == "" {
		t.Skip("requires a local Firestore emulator")
	}
	host, _, err := net.SplitHostPort(endpoint)
	if err != nil || (host != "localhost" && !net.ParseIP(host).IsLoopback()) {
		t.Fatal("Firestore tests require a loopback emulator")
	}
	r, err := NewRateLimitController(context.Background(), "test-project", "quota-"+rand.Text(), map[uint]uint{1: 180})
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		ctx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
		defer cancel()
		for _, collection := range []string{r.collection, r.collection + "Instances"} {
			iter := r.client.Collection(collection).Documents(ctx)
			for {
				doc, err := iter.Next()
				if err == iterator.Done {
					break
				}
				if err != nil {
					t.Errorf("cleanup query: %v", err)
					break
				}
				if _, err := doc.Ref.Delete(ctx); err != nil {
					t.Errorf("cleanup delete: %v", err)
				}
			}
			iter.Stop()
		}
		r.client.Close()
	})
	return r
}

func readMinutes(t *testing.T, r *RateLimitController, author authorID) int64 {
	t.Helper()
	ctx, cancel := context.WithTimeout(context.Background(), firestoreTimeout)
	defer cancel()
	snapshot, err := r.quotaRef(author).Get(ctx)
	if status.Code(err) == codes.NotFound {
		return 0
	}
	if err != nil {
		t.Fatal(err)
	}
	var doc quotaDoc
	if err := snapshot.DataTo(&doc); err != nil {
		t.Fatal(err)
	}
	var total int64
	for _, minutes := range doc.MinutesPerDay {
		total += minutes
	}
	return total
}

func TestFirestoreRestartAndProviderConfirmation(t *testing.T) {
	r := newFirestoreQuota(t)
	ctx := context.Background()
	now := time.Date(2026, 11, 28, 12, 0, 0, 0, time.UTC)
	instance := instanceIdentity{projectID: "test-project", zone: "zone", instanceID: "123"}
	ref, _, _, err := r.ReserveTime(ctx, 42, instance, now, now.Add(time.Hour))
	if err != nil || ref == nil {
		t.Fatalf("reserve = %v, %v", ref, err)
	}
	if err := r.Activate(ctx, ref); err != nil {
		t.Fatal(err)
	}
	restarted, err := NewRateLimitController(ctx, "test-project", r.collection, r.limits)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { restarted.client.Close() })
	r = restarted
	if err := r.Cancel(ctx, ref); err != nil {
		t.Fatal(err)
	}
	if got := readMinutes(t, r, 42); got != 60 {
		t.Fatalf("active cancel changed debit to %d", got)
	}
	inventory := map[reservedInstance]struct{}{instance.reservedInstance(): {}}
	if err := r.Reconcile(ctx, inventory, func(context.Context, reservedInstance) (time.Time, error) {
		t.Fatal("queried a VM present in inventory")
		return time.Time{}, nil
	}); err != nil {
		t.Fatal(err)
	}
	unknown := func(context.Context, reservedInstance) (time.Time, error) {
		return time.Time{}, errors.New("provider unavailable")
	}
	if err := r.Reconcile(ctx, nil, unknown); err == nil {
		t.Fatal("provider error ignored")
	}
	if got := readMinutes(t, r, 42); got != 60 {
		t.Fatalf("unknown release refunded debit: %d", got)
	}
	gone := func(context.Context, reservedInstance) (time.Time, error) { return now.Add(10 * time.Minute), nil }
	if err := r.Reconcile(ctx, nil, gone); err != nil {
		t.Fatal(err)
	}
	if err := r.Reconcile(ctx, nil, gone); err != nil {
		t.Fatal(err)
	}
	if got := readMinutes(t, r, 42); got != 10 {
		t.Fatalf("settled debit = %d, want 10", got)
	}
}

func TestFirestorePendingCancellationAndOwner(t *testing.T) {
	r := newFirestoreQuota(t)
	ctx := context.Background()
	now := time.Date(2026, 11, 28, 12, 0, 0, 0, time.UTC)
	instance := instanceIdentity{projectID: "test-project", zone: "zone", instanceID: "123"}
	ref, _, _, err := r.ReserveTime(ctx, 0, instance, now, now.Add(time.Hour))
	if err != nil {
		t.Fatal(err)
	}
	if next, _, _, err := r.ReserveTime(ctx, 42, instance, now, now.Add(time.Hour)); !errors.Is(err, errGrantPending) || next != nil {
		t.Fatalf("competing unpinned grant = %v, %v", next, err)
	}
	if err := r.Cancel(ctx, ref); err != nil {
		t.Fatal(err)
	}
	if err := r.Cancel(ctx, ref); err != nil {
		t.Fatal(err)
	}
	if err := r.Activate(ctx, ref); err == nil {
		t.Fatal("canceled grant activated")
	}
	ref, _, _, err = r.ReserveTime(ctx, 0, instance, now, now.Add(time.Hour))
	if err != nil {
		t.Fatal(err)
	}
	if err := r.Activate(ctx, ref); err != nil {
		t.Fatal(err)
	}
	if next, _, _, err := r.ReserveTime(ctx, 42, instance, now, now.Add(time.Hour)); !errors.Is(err, errAllocationOwner) || next != nil {
		t.Fatalf("owner transition = %v, %v", next, err)
	}
	if got := readMinutes(t, r, 42); got != 0 {
		t.Fatalf("rejected owner charged %d", got)
	}
	instance.instanceID = "456"
	next, _, _, err := r.ReserveTime(ctx, 42, instance, now, now.Add(time.Hour))
	if err != nil || next == nil {
		t.Fatalf("fresh VM admission = %v, %v", next, err)
	}
	if got := readMinutes(t, r, 42); got != 60 {
		t.Fatalf("fresh VM charge = %d", got)
	}
	if err := r.Cancel(ctx, next); err != nil {
		t.Fatal(err)
	}
	if got := readMinutes(t, r, 42); got != 0 {
		t.Fatalf("failed-pin charge retained: %d", got)
	}
}

func TestFirestoreConcurrentAdmission(t *testing.T) {
	for _, tc := range []struct {
		name          string
		ids           []string
		limit         uint
		pendingErrors int
	}{
		{"author-quota", []string{"123", "456"}, 90, 0},
		{"same-VM", []string{"123", "123"}, 180, 1},
	} {
		t.Run(tc.name, func(t *testing.T) {
			r := newFirestoreQuota(t)
			r.limits = map[uint]uint{1: tc.limit}
			now := time.Date(2026, 11, 28, 12, 0, 0, 0, time.UTC)
			type result struct {
				ref *reservationRef
				err error
			}
			results := make(chan result, 2)
			var wg sync.WaitGroup
			start := make(chan struct{})
			for _, id := range tc.ids {
				wg.Go(func() {
					<-start
					ref, _, _, err := r.ReserveTime(context.Background(), 42, instanceIdentity{projectID: "test-project", zone: "zone", instanceID: id}, now, now.Add(time.Hour))
					results <- result{ref, err}
				})
			}
			close(start)
			wg.Wait()
			close(results)
			admitted, pending := 0, 0
			for result := range results {
				if result.ref != nil {
					admitted++
				}
				if errors.Is(result.err, errGrantPending) {
					pending++
				} else if result.err != nil {
					t.Error(result.err)
				}
			}
			if admitted != 1 || pending != tc.pendingErrors || readMinutes(t, r, 42) != 60 {
				t.Fatalf("concurrent admissions=%d pending=%d, want one60-minute debit and%d pending errors", admitted, pending, tc.pendingErrors)
			}
		})
	}
}

func TestFirestoreConcurrentActivationCancellation(t *testing.T) {
	r := newFirestoreQuota(t)
	ctx := context.Background()
	now := time.Now()
	instance := instanceIdentity{projectID: "test-project", zone: "zone", instanceID: "123"}
	ref, _, _, err := r.ReserveTime(ctx, 42, instance, now, now.Add(time.Hour))
	if err != nil {
		t.Fatal(err)
	}
	var activationErr, cancelErr error
	var wg sync.WaitGroup
	start := make(chan struct{})
	wg.Go(func() { <-start; activationErr = r.Activate(ctx, ref) })
	wg.Go(func() { <-start; cancelErr = r.Cancel(ctx, ref) })
	close(start)
	wg.Wait()
	if cancelErr != nil {
		t.Fatal(cancelErr)
	}
	want := int64(60)
	if activationErr != nil {
		snapshot, err := r.instanceRef(instance.reservedInstance()).Get(ctx)
		if status.Code(err) == codes.NotFound {
			want = 0
		} else if err != nil {
			t.Fatal(err)
		} else {
			var vm vmAllocation
			if err := snapshot.DataTo(&vm); err != nil {
				t.Fatal(err)
			}
			if vm.StartedAt.IsZero() || vm.Pending != nil {
				t.Fatalf("activation failed but allocation was neither canceled nor activated: %+v", vm)
			}
		}
	}
	if got := readMinutes(t, r, 42); got != want {
		t.Fatalf("activation error %v with debit %d, want %d", activationErr, got, want)
	}
}

func TestFirestoreConcurrentSettlementAdmission(t *testing.T) {
	r := newFirestoreQuota(t)
	ctx := context.Background()
	now := time.Date(2026, 11, 28, 12, 0, 0, 0, time.UTC)
	first := instanceIdentity{projectID: "test-project", zone: "zone", instanceID: "123"}
	ref, _, _, err := r.ReserveTime(ctx, 42, first, now, now.Add(time.Hour))
	if err != nil {
		t.Fatal(err)
	}
	if err := r.Activate(ctx, ref); err != nil {
		t.Fatal(err)
	}
	var wg sync.WaitGroup
	start := make(chan struct{})
	wg.Go(func() {
		<-start
		if err := r.settle(ctx, first.reservedInstance(), now.Add(10*time.Minute)); err != nil {
			t.Error(err)
		}
	})
	wg.Go(func() {
		<-start
		ref, _, _, err := r.ReserveTime(ctx, 42, instanceIdentity{projectID: "test-project", zone: "zone", instanceID: "456"}, now, now.Add(time.Hour))
		if err != nil || ref == nil {
			t.Errorf("reserve: %v, %v", ref, err)
		}
	})
	close(start)
	wg.Wait()
	if got := readMinutes(t, r, 42); got != 70 {
		t.Fatalf("settlement/admission debit = %d, want 10+60", got)
	}
}

func TestFirestoreRestartCancelsUnactivatedGrant(t *testing.T) {
	r := newFirestoreQuota(t)
	ctx := context.Background()
	now := time.Now().Add(-10 * time.Minute)
	instance := instanceIdentity{projectID: "test-project", zone: "zone", instanceID: "123"}
	ref, _, _, err := r.ReserveTime(ctx, 42, instance, now, now.Add(time.Hour))
	if err != nil {
		t.Fatal(err)
	}
	restarted, err := NewRateLimitController(ctx, "test-project", r.collection, r.limits)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { restarted.client.Close() })
	if err := restarted.Reconcile(ctx, map[reservedInstance]struct{}{instance.reservedInstance(): {}}, func(context.Context, reservedInstance) (time.Time, error) {
		t.Fatal("queried a VM in inventory")
		return time.Time{}, nil
	}); err != nil {
		t.Fatal(err)
	}
	if err := r.Activate(ctx, ref); err == nil {
		t.Fatal("orphan canceled on restart could still grant capability")
	}
	if got := readMinutes(t, r, 42); got != 0 {
		t.Fatalf("orphan retained debit %d", got)
	}
}

func TestFirestoreAdmissionDayAndSettlement(t *testing.T) {
	r := newFirestoreQuota(t)
	r.limits = map[uint]uint{1: 100, 7: 100}
	r.maxDays = 7
	ctx := context.Background()
	now := time.Now().UTC().Truncate(time.Second)
	oldStart := time.Date(now.Year(), now.Month(), now.Day(), 0, 0, 0, 0, time.UTC).Add(-time.Second)
	first := instanceIdentity{projectID: "test-project", zone: "zone", instanceID: "123"}
	second := instanceIdentity{projectID: "test-project", zone: "zone", instanceID: "456"}
	debitDay := func(instance instanceIdentity) string {
		snapshot, err := r.instanceRef(instance.reservedInstance()).Get(ctx)
		if err != nil {
			t.Fatal(err)
		}
		var vm vmAllocation
		if err := snapshot.DataTo(&vm); err != nil {
			t.Fatal(err)
		}
		day := vm.Pending.DebitDay
		if day < now.Format(time.DateOnly) || day > snapshot.ReadTime.UTC().Format(time.DateOnly) {
			t.Fatalf("admission day=%s outside storage read interval", day)
		}
		return day
	}
	want := make(map[string]int64)
	assertDebits := func() {
		snapshot, err := r.quotaRef(42).Get(ctx)
		if err != nil {
			t.Fatal(err)
		}
		var doc quotaDoc
		if err := snapshot.DataTo(&doc); err != nil {
			t.Fatal(err)
		}
		if !reflect.DeepEqual(doc.MinutesPerDay, want) {
			t.Fatalf("debits=%v, want %v", doc.MinutesPerDay, want)
		}
	}
	newer, _, _, err := r.ReserveTime(ctx, 42, first, now, now.Add(time.Hour))
	if err != nil || newer == nil {
		t.Fatalf("newer admission=%v,%v", newer, err)
	}
	firstDay := debitDay(first)
	want[firstDay] += 60
	if err := r.Activate(ctx, newer); err != nil {
		t.Fatal(err)
	}
	// Persisting a submicrosecond tail must not turn a one-minute extension
	// into two debited minutes that its stored deadline cannot represent.
	reused, _, _, err := r.ReserveTime(ctx, 42, first, now.Add(time.Minute), now.Add(61*time.Minute+400*time.Nanosecond))
	if err != nil || reused == nil {
		t.Fatalf("reuse admission = %v, %v", reused, err)
	}
	reuseDay := debitDay(first)
	want[reuseDay]++
	if err := r.Activate(ctx, reused); err != nil {
		t.Fatal(err)
	}
	assertDebits()
	// The older captured request is admitted after the newer one. Its VM
	// interval remains old, but its debit belongs to this transaction's day.
	older, _, _, err := r.ReserveTime(ctx, 42, second, oldStart, oldStart.Add(10*time.Minute))
	if err != nil || older == nil {
		t.Fatalf("older admission=%v,%v", older, err)
	}
	secondDay := debitDay(second)
	if secondDay == oldStart.Format(time.DateOnly) {
		t.Fatal("charged the stale request day")
	}
	want[secondDay] += 10
	assertDebits()
	if err := r.Cancel(ctx, older); err != nil {
		t.Fatal(err)
	}
	want[secondDay] -= 10
	assertDebits()
	older, _, _, err = r.ReserveTime(ctx, 42, second, oldStart, oldStart.Add(10*time.Minute))
	if err != nil || older == nil {
		t.Fatalf("older readmission=%v,%v", older, err)
	}
	secondDay = debitDay(second)
	want[secondDay] += 10
	if err := r.Activate(ctx, older); err != nil {
		t.Fatal(err)
	}
	denied, _, _, err := r.ReserveTime(ctx, 42, instanceIdentity{projectID: "test-project", zone: "zone", instanceID: "789"}, oldStart, oldStart.Add(time.Hour))
	if err != nil || denied != nil {
		t.Fatalf("stale request bypassed quota: %v,%v", denied, err)
	}
	assertDebits()
	if err := r.settle(ctx, second.reservedInstance(), oldStart.Add(5*time.Minute)); err != nil {
		t.Fatal(err)
	}
	want[secondDay] -= 5
	assertDebits()
	if err := r.settle(ctx, first.reservedInstance(), now.Add(15*time.Minute)); err != nil {
		t.Fatal(err)
	}
	want[reuseDay]--
	want[firstDay] -= 45
	assertDebits()
}

func TestFirestoreReconcileProgress(t *testing.T) {
	r := newFirestoreQuota(t)
	ctx := context.Background()
	now := time.Now().UTC().Truncate(time.Second)
	day := now.Format(time.DateOnly)
	var instances [3]reservedInstance
	for i := range instances {
		instance := reservedInstance{Project: "test-project", Zone: "zone", ID: strconv.Itoa(1000 + i)}
		instances[i] = instance
		vm := vmAllocation{Author: "42", Instance: instance, StartedAt: now, ReservedUntil: now.Add(time.Hour), Debits: map[string]int64{day: 60}}
		if _, err := r.instanceRef(instance).Set(ctx, vm); err != nil {
			t.Fatal(err)
		}
	}
	first, second, last := instances[0], instances[1], instances[2]
	const total = 180
	if _, err := r.quotaRef(42).Set(ctx, quotaDoc{MinutesPerDay: map[string]int64{day: total}}); err != nil {
		t.Fatal(err)
	}
	passCtx, cancel := context.WithCancel(ctx)
	defer cancel()
	calls := make(map[reservedInstance]int)
	providerFailure := errors.New("persistent provider failure")
	gone := func(itemCtx context.Context, instance reservedInstance) (time.Time, error) {
		calls[instance]++
		switch instance {
		case first:
			deadline, ok := itemCtx.Deadline()
			if !ok || deadline.After(time.Now().Add(firestoreTimeout)) {
				t.Fatal("provider call lacks a bounded item deadline")
			}
			if calls[instance] == 1 {
				return time.Time{}, context.DeadlineExceeded
			}
			return time.Time{}, providerFailure
		case second:
			if calls[instance] == 1 {
				cancel()
				return time.Time{}, itemCtx.Err()
			}
			return time.Time{}, providerFailure
		case last:
			return now.Add(5 * time.Minute), nil
		default:
			t.Fatalf("queried unexpected VM %v", instance)
			return time.Time{}, nil
		}
	}
	if err := r.Reconcile(passCtx, nil, gone); !errors.Is(err, context.DeadlineExceeded) || !errors.Is(err, context.Canceled) {
		t.Fatalf("interrupted pass=%v, want item failure and parent cancellation", err)
	}
	if calls[first] != 1 || calls[second] != 1 || calls[last] != 0 {
		t.Fatalf("interrupted calls=%v", calls)
	}
	if err := r.Reconcile(ctx, nil, gone); err != nil {
		t.Fatal(err)
	}
	if calls[first] != 1 || calls[second] != 1 || calls[last] != 1 {
		t.Fatalf("resumed pass restarted at failed prefix: %v", calls)
	}
	if got := readMinutes(t, r, 42); got != total-55 {
		t.Fatalf("later release debit=%d, want %d", got, total-55)
	}
	// Exhausting the resumed stream wraps the cursor, so failed VMs are retried.
	if err := r.Reconcile(ctx, nil, gone); !errors.Is(err, providerFailure) {
		t.Fatalf("wrapped pass=%v, want provider failure", err)
	}
	if calls[first] != 2 || calls[second] != 2 || calls[last] != 1 {
		t.Fatalf("wrapped calls=%v", calls)
	}
}
