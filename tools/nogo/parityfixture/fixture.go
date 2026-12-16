package parityfixture

import (
	_ "archive/zip"
	"context"
	"sync"
	"sync/atomic"

	"gvisor.dev/gvisor/tools/nogo/parityfixture/dep"
)

func copyMutex(m sync.Mutex) {}
func suppressedCopy(m sync.Mutex) {}

func load(p *int32) int32 {
	return atomic.LoadInt32(p)
}

func lostCancel(ctx context.Context) context.Context {
	ctx, _ = context.WithCancel(ctx)
	return ctx
}

func dereferenceNil() int {
	var p *int
	return *p
}

type sample struct {
	Field string `json:bad`
}

func (sample) UnmarshalJSON([]byte) {}

var _ = dep.CopyMutex
