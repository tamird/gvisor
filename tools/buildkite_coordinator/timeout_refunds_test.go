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

func TestEndTimeout(t *testing.T) {
	var calls int
	pt := pendingTimer{onEnd: func(context.Context) { calls++ }}
	pt.mu.Lock()
	pt.endTimeout(context.Background())
	pt.endTimeout(context.Background())
	pt.mu.Unlock()
	if calls != 1 {
		t.Fatalf("callback calls = %d, want 1", calls)
	}
}

func TestRefundAfterConfirmedDeletion(t *testing.T) {
	ctx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
	defer cancel()
	var deleting, failMetadata, failWait atomic.Bool
	scheduled, gone := make(chan struct{}), make(chan struct{})
	var release sync.Once
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		switch {
		case strings.HasSuffix(r.URL.Path, "/setMetadata"):
			if failMetadata.Load() {
				w.WriteHeader(http.StatusForbidden)
				w.Write([]byte(`{"error":{"code":403,"message":"metadata denied"}}`))
				return
			}
			if failWait.Load() {
				w.Write([]byte(`{"status":"PENDING","name":"expiry-update"}`))
				return
			}
			w.Write([]byte(`{"status":"DONE"}`))
		case strings.HasSuffix(r.URL.Path, "/wait"):
			w.WriteHeader(http.StatusForbidden)
			w.Write([]byte(`{"error":{"code":403,"message":"wait denied"}}`))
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
	ended := make(chan int, 2)
	if _, err := tc.RegisterTimeout(ctx, id, time.Hour, ReplaceTimeout, func(context.Context) { ended <- 1 }); err != nil {
		t.Fatal(err)
	}
	failMetadata.Store(true)
	if _, err := tc.RegisterTimeout(ctx, id, 10*time.Minute, ReplaceTimeout, func(context.Context) { ended <- -1 }); err == nil {
		t.Fatal("registration succeeded despite denied metadata update")
	} else if _, ok := errors.AsType[*timeoutUpdateError](err); !ok {
		t.Fatalf("metadata error = %v, want timeoutUpdateError", err)
	}
	select {
	case previous := <-ended:
		t.Fatalf("callback %d ran after failed registration", previous)
	default:
	}
	failMetadata.Store(false)
	failWait.Store(true)
	if _, err := tc.RegisterTimeout(ctx, id, 10*time.Minute, ReplaceTimeout, nil); err == nil {
		t.Fatal("registration succeeded despite denied operation wait")
	} else if _, ok := errors.AsType[*timeoutUpdateError](err); !ok {
		t.Fatalf("operation wait error = %v, want timeoutUpdateError", err)
	}
	select {
	case previous := <-ended:
		t.Fatalf("callback %d ran after failed operation wait", previous)
	default:
	}
	failWait.Store(false)
	if _, err := tc.RegisterTimeout(ctx, id, 10*time.Minute, ReplaceTimeout, func(context.Context) { ended <- 2 }); err != nil {
		t.Fatal(err)
	}
	select {
	case previous := <-ended:
		if previous != 1 {
			t.Fatalf("replacement callback = %d, want 1", previous)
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
	case previous := <-ended:
		t.Fatalf("callback %d ran before provider-confirmed disappearance", previous)
	default:
	}
	release.Do(func() { close(gone) })
	select {
	case previous := <-ended:
		if previous != 2 {
			t.Fatalf("deletion callback = %d, want 2", previous)
		}
	case <-ctx.Done():
		t.Fatal(ctx.Err())
	}
}
