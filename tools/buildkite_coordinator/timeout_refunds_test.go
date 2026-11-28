package main

import (
	"context"
	"errors"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"

	compute "google.golang.org/api/compute/v1"
	"google.golang.org/api/option"
)

func TestRefundCredit(t *testing.T) {
	now := time.Now()
	for _, tc := range []struct {
		elapsed time.Duration
		want    time.Duration
	}{{0, 60 * time.Minute}, {time.Minute, 59 * time.Minute}, {25*time.Minute + time.Second, 34 * time.Minute}, {2 * time.Hour, 0}} {
		elapsed, want := tc.elapsed, tc.want
		var calls int
		var got time.Duration
		pt := pendingTimer{chargedAt: now, chargedMinutes: 60, refundUnused: func(_ context.Context, unused time.Duration) error {
			calls++
			got = unused
			return errors.New("ambiguous refund response")
		}}
		pt.mu.Lock()
		pt.refundTime(context.Background(), now.Add(elapsed))
		pt.refundTime(context.Background(), now.Add(elapsed))
		pt.mu.Unlock()
		if got != want || (want > 0 && calls != 1) || (want == 0 && calls != 0) {
			t.Fatalf("elapsed %v: refund %v in %d calls, want %v at most once", elapsed, got, calls, want)
		}
	}
}

func TestRefundAfterConfirmedDeletion(t *testing.T) {
	ctx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
	defer cancel()
	var deleting atomic.Bool
	scheduled, gone := make(chan struct{}), make(chan struct{})
	var release sync.Once
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		switch {
		case strings.HasSuffix(r.URL.Path, "/setMetadata"):
			w.Write([]byte(`{"status":"DONE"}`))
		case strings.HasSuffix(r.URL.Path, "/deleteInstances"):
			deleting.Store(true)
			close(scheduled)
			w.Write([]byte(`{"status":"DONE"}`))
		case deleting.Load():
			select {
			case <-gone:
				w.WriteHeader(http.StatusNotFound)
				w.Write([]byte(`{"error":{"code":404,"message":"gone"}}`))
			case <-r.Context().Done():
			}
		default:
			w.Write([]byte(`{"metadata":{"items":[{"key":"created-by","value":"projects/p/zones/z/instanceGroupManagers/g"}]}}`))
		}
	}))
	defer func() {
		release.Do(func() { close(gone) })
		srv.Close()
	}()
	svc, err := compute.NewService(ctx, option.WithEndpoint(srv.URL+"/"), option.WithoutAuthentication())
	if err != nil {
		t.Fatal(err)
	}
	tc := &TimeoutController{svc: svc, pendingTimers: make(map[instanceIdentity]*pendingTimer)}
	id := instanceIdentity{projectID: "p", zone: "z", instanceID: "123", instanceName: "vm"}
	refunded := make(chan time.Duration, 1)
	refund := func(_ context.Context, unused time.Duration) error {
		refunded <- unused
		return nil
	}
	if _, err := tc.RegisterTimeout(ctx, id, time.Hour, ReplaceTimeout, refund); err != nil {
		t.Fatal(err)
	}
	if _, err := tc.RegisterTimeout(ctx, id, 10*time.Minute, ReplaceTimeout, refund); err != nil {
		t.Fatal(err)
	}
	select {
	case amount := <-refunded:
		if amount != 59*time.Minute {
			t.Fatalf("replacement refund = %v, want 59 minutes", amount)
		}
	case <-ctx.Done():
		t.Fatal(ctx.Err())
	}
	if _, err := tc.RegisterTimeout(ctx, id, 0, ShortenTimeout, nil); err != nil {
		t.Fatal(err)
	}
	select {
	case <-scheduled:
	case <-ctx.Done():
		t.Fatal(ctx.Err())
	}
	select {
	case amount := <-refunded:
		t.Fatalf("refunded %v before provider-confirmed disappearance", amount)
	default:
	}
	release.Do(func() { close(gone) })
	select {
	case amount := <-refunded:
		if amount != 9*time.Minute {
			t.Fatalf("refund = %v, want 9 minutes", amount)
		}
	case <-ctx.Done():
		t.Fatal(ctx.Err())
	}
}
