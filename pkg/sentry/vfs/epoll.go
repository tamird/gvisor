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

package vfs

import (
	"gvisor.dev/gvisor/pkg/abi/linux"
	"gvisor.dev/gvisor/pkg/atomicbitops"
	"gvisor.dev/gvisor/pkg/context"
	"gvisor.dev/gvisor/pkg/errors/linuxerr"
	"gvisor.dev/gvisor/pkg/sentry/kernel/auth"
	"gvisor.dev/gvisor/pkg/sync"
	"gvisor.dev/gvisor/pkg/waiter"
)

// epollCycleMu serializes attempts to register EpollInstances with other
// EpollInstances in order to check for cycles.
var epollCycleMu sync.Mutex

// maxEpollChain is the maximum number of EpollInstances in a chain in which
// each one is registered with the previous one.
const maxEpollChain = 5

// epollUpdateSeq is the number of calls to EpollInstance.UpdateEvents that
// updated an EpollInstance.
var epollUpdateSeq atomicbitops.Uint64

// EpollInstance represents an epoll instance, as described by epoll(7).
//
// +stateify savable
type EpollInstance struct {
	vfsfd FileDescription
	FileDescriptionDefaultImpl
	DentryMetadataFileDescriptionImpl
	NoLockFD

	// q holds waiters on this EpollInstance.
	q waiter.Queue

	// interestMu protects interest and most fields in registered
	// epollInterests. interestMu is analogous to Linux's struct
	// eventpoll::mtx.
	interestMu sync.Mutex `state:"nosave"`

	// interest is the set of file descriptors that are registered with the
	// EpollInstance for monitoring.
	interest map[epollInterestKey]*epollInterest

	// updaters is the set of epollInterests in interest whose key.file.impl is
	// an EventUpdater or an EpollInstance. updaters is protected by
	// interestMu.
	updaters map[*epollInterest]struct{}

	// hasUpdaters is true if updaters is not empty. It is written with
	// interestMu locked, and can be read without interestMu.
	hasUpdaters atomicbitops.Bool

	// updateSeq is the value of epollUpdateSeq of the last call to
	// updateEvents. updateSeq is protected by interestMu.
	updateSeq uint64 `state:"nosave"`

	// readyMu protects ready, readySeq, epollInterest.ready, and
	// epollInterest.epollInterestEntry. ready is analogous to Linux's struct
	// eventpoll::lock.
	readyMu epollReadyInstanceMutex `state:"nosave"`

	// ready is the set of file descriptors that may be "ready" for I/O. Note
	// that this must be an ordered list, not a map: "If more than maxevents
	// file descriptors are ready when epoll_wait() is called, then successive
	// epoll_wait() calls will round robin through the set of ready file
	// descriptors. This behavior helps avoid starvation scenarios, where a
	// process fails to notice that additional file descriptors are ready
	// because it focuses on a set of file descriptors that are already known
	// to be ready." - epoll_wait(2)
	//
	// ready is not saved: readyMu does not participate in the save, so a
	// notification that is not quiesced for it can tear the list mid-encode.
	// It is rebuilt on restore by epollInterest.afterLoad.
	ready epollInterestList `state:"nosave"`

	// readySeq is used to detect calls to epollInterest.NotifyEvent() while
	// Readiness() or ReadEvents() are running with readyMu unlocked. readySeq
	// is protected by both interestMu and readyMu; reading requires either
	// mutex to be locked, but mutation requires both mutexes to be locked.
	readySeq uint32
}

// +stateify savable
type epollInterestKey struct {
	// file is the registered FileDescription. No reference is held on file;
	// instead, when the last reference is dropped, FileDescription.DecRef()
	// removes the FileDescription from all EpollInstances. file is immutable.
	file *FileDescription

	// num is the file descriptor number with which this entry was registered.
	// num is immutable.
	num int32
}

// epollInterest represents an EpollInstance's interest in a file descriptor.
//
// +stateify savable
type epollInterest struct {
	// epoll is the owning EpollInstance. epoll is immutable.
	epoll *EpollInstance `state:"wait"`

	// key is the file to which this epollInterest applies. key is immutable.
	key epollInterestKey

	// waiter is registered with key.file. entry is protected by
	// epoll.interestMu.
	waiter waiter.Entry

	// mask is the event mask associated with this registration, including
	// flags EPOLLET and EPOLLONESHOT. If mask is 0, the epollInterest has been
	// deleted. mask is protected by epoll.interestMu.
	mask uint32

	// ready is true if epollInterestEntry is linked into epoll.ready. readySeq
	// is the value of epoll.readySeq when NotifyEvent() was last called.
	// ready, epollInterestEntry, and readySeq are protected by epoll.readyMu.
	// None of them are saved, for the reason on EpollInstance.ready.
	ready              bool `state:"nosave"`
	epollInterestEntry `state:"nosave"`
	readySeq           uint32 `state:"nosave"`

	// userData is the struct epoll_event::data associated with this
	// epollInterest. userData is protected by epoll.interestMu.
	userData [2]int32
}

// EventUpdater is implemented by FileDescriptionImpls that can have events
// that are due, but of which they did not notify their waiters yet. An example
// is a timer fd whose timer expired before the goroutine of the timer ran.
type EventUpdater interface {
	// UpdateEvents notifies the waiters of the events that are due. When
	// UpdateEvents returns, the notifications of these events are complete.
	UpdateEvents()
}

// readiness is like epi.key.file.Readiness, but it does not update the events
// of a registered EpollInstance.
func (epi *epollInterest) readiness(mask waiter.EventMask) waiter.EventMask {
	if ep, ok := epi.key.file.impl.(*EpollInstance); ok {
		return ep.notifiedReadiness(mask)
	}
	return epi.key.file.Readiness(mask)
}

// NewEpollInstanceFD returns a FileDescription representing a new epoll
// instance. A reference is taken on the returned FileDescription.
func (vfs *VirtualFilesystem) NewEpollInstanceFD(ctx context.Context) (*FileDescription, error) {
	vd := vfs.NewAnonVirtualDentry("[eventpoll]")
	defer vd.DecRef(ctx)
	ep := &EpollInstance{
		interest: make(map[epollInterestKey]*epollInterest),
	}
	if err := ep.vfsfd.Init(ep, linux.O_RDWR, auth.CredentialsFromContext(ctx), vd.Mount(), vd.Dentry(), &FileDescriptionOptions{
		DenyPRead:         true,
		DenyPWrite:        true,
		UseDentryMetadata: true,
	}); err != nil {
		return nil, err
	}
	return &ep.vfsfd, nil
}

// Release implements FileDescriptionImpl.Release.
func (ep *EpollInstance) Release(ctx context.Context) {
	// Unregister all polled fds.
	ep.interestMu.Lock()
	defer ep.interestMu.Unlock()
	for key, epi := range ep.interest {
		file := key.file
		file.EventUnregister(&epi.waiter)
		epi.mask = 0
		file.epollMu.Lock()
		delete(file.epolls, epi)
		file.epollMu.Unlock()
	}
	ep.interest = nil
	ep.updaters = nil
	ep.hasUpdaters.Store(false)
}

// Readiness implements waiter.Waitable.Readiness.
func (ep *EpollInstance) Readiness(mask waiter.EventMask) waiter.EventMask {
	ready := ep.notifiedReadiness(mask)
	if ready == 0 && mask&waiter.ReadableEvents != 0 && ep.UpdateEvents() {
		ready = ep.notifiedReadiness(mask)
	}
	return ready
}

// notifiedReadiness is like Readiness, but it does not check for events that
// are due and not notified yet.
func (ep *EpollInstance) notifiedReadiness(mask waiter.EventMask) waiter.EventMask {
	if mask&waiter.ReadableEvents == 0 {
		return 0
	}

	// We can't call FileDescription.Readiness() while holding ep.readyMu.
	// Instead, hold ep.interestMu to prevent changes to the set of
	// epollInterests, then temporarily move all epollInterests already on
	// ep.ready to a local list that we can iterate without holding ep.readyMu.
	// epollInterest.ready is left set to true so that
	// epollInterest.NotifyEvent() doesn't touch epollInterestEntry.
	ep.interestMu.Lock()
	defer ep.interestMu.Unlock()
	var (
		ready    epollInterestList
		notReady epollInterestList
	)
	ep.readyMu.Lock()
	ready.PushBackList(&ep.ready)
	ep.readySeq++
	ep.readyMu.Unlock()
	if ready.Empty() {
		return 0
	}
	defer func() {
		notify := false
		ep.readyMu.Lock()
		ep.ready.PushFrontList(&ready)
		var next *epollInterest
		for epi := notReady.Front(); epi != nil; epi = next {
			next = epi.Next()
			notReady.Remove(epi)
			if epi.readySeq == ep.readySeq {
				// epi.NotifyEvent() was called while we were running.
				ep.ready.PushBack(epi)
				notify = true
			} else {
				epi.ready = false
			}
		}
		ep.readyMu.Unlock()
		if notify {
			ep.q.Notify(waiter.ReadableEvents)
		}
	}()

	var next *epollInterest
	for epi := ready.Front(); epi != nil; epi = next {
		next = epi.Next()
		wmask := waiter.EventMaskFromLinux(epi.mask)
		if epi.readiness(wmask)&wmask != 0 {
			return waiter.ReadableEvents
		}
		// epi.key.file was readied spuriously; leave it off of ep.ready.
		ready.Remove(epi)
		notReady.PushBack(epi)
	}
	return 0
}

// EventRegister implements waiter.Waitable.EventRegister.
func (ep *EpollInstance) EventRegister(e *waiter.Entry) error {
	ep.q.EventRegister(e)
	return nil
}

// EventUnregister implements waiter.Waitable.EventUnregister.
func (ep *EpollInstance) EventUnregister(e *waiter.Entry) {
	ep.q.EventUnregister(e)
}

// Epollable implements FileDescriptionImpl.Epollable.
func (ep *EpollInstance) Epollable() bool {
	return true
}

// Seek implements FileDescriptionImpl.Seek.
func (ep *EpollInstance) Seek(ctx context.Context, offset int64, whence int32) (int64, error) {
	// Linux: fs/eventpoll.c:eventpoll_fops.llseek == noop_llseek
	return 0, nil
}

// AddInterest implements the semantics of EPOLL_CTL_ADD.
//
// Preconditions:
//   - A reference must be held on file.
//   - file.Epollable() is true.
func (ep *EpollInstance) AddInterest(file *FileDescription, num int32, event linux.EpollEvent) error {
	subep, _ := file.impl.(*EpollInstance)

	// Linux: fs/eventpoll.c:do_epoll_ctl() rejects EPOLLEXCLUSIVE when
	// the target is an epoll instance, or when combined with event bits other
	// than EPOLLEXCLUSIVE_OK_BITS.
	if event.Events&linux.EPOLLEXCLUSIVE != 0 {
		if subep != nil || event.Events&^linux.EPOLLEXCLUSIVE_OK_BITS != 0 {
			return linuxerr.EINVAL
		}
	}

	// Check for cyclic and too deep polling if necessary.
	if subep != nil {
		epollCycleMu.Lock()
		// epollCycleMu must be locked for the rest of AddInterest to ensure
		// that neither is introduced after the check.
		defer epollCycleMu.Unlock()
		above := ep.chainAbove(make(map[*EpollInstance]int))
		if above+subep.chainBelow(ep, make(map[*EpollInstance]int)) > maxEpollChain {
			return linuxerr.ELOOP
		}
	}

	ep.interestMu.Lock()
	defer ep.interestMu.Unlock()

	// Fail if the key is already registered.
	key := epollInterestKey{
		file: file,
		num:  num,
	}
	if _, ok := ep.interest[key]; ok {
		return linuxerr.EEXIST
	}

	// Register interest in file.
	mask := event.Events | linux.EPOLLERR | linux.EPOLLHUP
	epi := &epollInterest{
		epoll:    ep,
		key:      key,
		mask:     mask,
		userData: event.Data,
	}
	ep.interest[key] = epi
	if _, ok := file.impl.(EventUpdater); ok || subep != nil {
		if ep.updaters == nil {
			ep.updaters = make(map[*epollInterest]struct{})
		}
		ep.updaters[epi] = struct{}{}
		ep.hasUpdaters.Store(true)
	}
	wmask := waiter.EventMaskFromLinux(mask)
	epi.waiter.Init(epi, wmask)
	if err := file.EventRegister(&epi.waiter); err != nil {
		// EventRegister can notify the waiter before returning an error.
		ep.removeLocked(epi)
		return err
	}

	// Check if the file is already ready.
	if m := file.Readiness(wmask) & wmask; m != 0 {
		epi.NotifyEvent(m)
	}

	// Add epi to file.epolls so that it is removed when the last
	// FileDescription reference is dropped.
	file.epollMu.Lock()
	if file.epolls == nil {
		file.epolls = make(map[*epollInterest]struct{})
	}
	file.epolls[epi] = struct{}{}
	file.epollMu.Unlock()

	return nil
}

// chainAbove returns the number of EpollInstances in the longest chain that
// ends with ep, in which each one is registered with the previous one. chains
// contains the results of previous calls.
//
// Preconditions: epollCycleMu must be locked.
func (ep *EpollInstance) chainAbove(chains map[*EpollInstance]int) int {
	if n, ok := chains[ep]; ok {
		return n
	}
	var parents []*EpollInstance
	ep.vfsfd.epollMu.Lock()
	for epi := range ep.vfsfd.epolls {
		parents = append(parents, epi.epoll)
	}
	ep.vfsfd.epollMu.Unlock()
	n := 0
	for _, parent := range parents {
		n = max(n, parent.chainAbove(chains))
	}
	chains[ep] = n + 1
	return n + 1
}

// chainBelow returns the number of EpollInstances in the longest chain that
// starts with ep, in which each one is registered with the previous one. If a
// chain contains target, chainBelow returns at least maxEpollChain. chains
// contains the results of previous calls.
//
// Preconditions: epollCycleMu must be locked.
func (ep *EpollInstance) chainBelow(target *EpollInstance, chains map[*EpollInstance]int) int {
	if ep == target {
		return maxEpollChain
	}
	if n, ok := chains[ep]; ok {
		return n
	}
	ep.interestMu.Lock()
	defer ep.interestMu.Unlock()
	n := 0
	for epi := range ep.updaters {
		if subep, ok := epi.key.file.impl.(*EpollInstance); ok {
			n = max(n, subep.chainBelow(target, chains))
		}
	}
	chains[ep] = n + 1
	return n + 1
}

// ModifyInterest implements the semantics of EPOLL_CTL_MOD.
//
// Preconditions:
//   - A reference must be held on file.
//   - file.Epollable() is true.
func (ep *EpollInstance) ModifyInterest(file *FileDescription, num int32, event linux.EpollEvent) error {
	// Linux: fs/eventpoll.c:do_epoll_ctl() does not permit EPOLLEXCLUSIVE
	// in EPOLL_CTL_MOD, since the wait queue entry is only set up by
	// EPOLL_CTL_ADD.
	if event.Events&linux.EPOLLEXCLUSIVE != 0 {
		return linuxerr.EINVAL
	}

	ep.interestMu.Lock()
	defer ep.interestMu.Unlock()

	// Fail if the key is not already registered.
	epi, ok := ep.interest[epollInterestKey{
		file: file,
		num:  num,
	}]
	if !ok {
		return linuxerr.ENOENT
	}

	// Linux: fs/eventpoll.c:do_epoll_ctl() leaves interests added with
	// EPOLLEXCLUSIVE unmodifiable.
	if epi.mask&linux.EPOLLEXCLUSIVE != 0 {
		return linuxerr.EINVAL
	}

	// Update epi for the next call to ep.ReadEvents().
	mask := event.Events | linux.EPOLLERR | linux.EPOLLHUP
	epi.mask = mask
	epi.userData = event.Data

	// Re-register with the new mask.
	file.EventUnregister(&epi.waiter)
	wmask := waiter.EventMaskFromLinux(mask)
	epi.waiter.Init(epi, wmask)
	if err := file.EventRegister(&epi.waiter); err != nil {
		return err
	}

	// Check if the file is already ready with the new mask.
	if m := file.Readiness(wmask) & wmask; m != 0 {
		epi.NotifyEvent(m)
	}

	return nil
}

// DeleteInterest implements the semantics of EPOLL_CTL_DEL.
//
// Preconditions:
//   - A reference must be held on file.
//   - file.Epollable() is true.
func (ep *EpollInstance) DeleteInterest(file *FileDescription, num int32) error {
	ep.interestMu.Lock()
	defer ep.interestMu.Unlock()

	// Fail if the key is not already registered.
	epi, ok := ep.interest[epollInterestKey{
		file: file,
		num:  num,
	}]
	if !ok {
		return linuxerr.ENOENT
	}

	// Unregister from the file so that epi will no longer be readied.
	file.EventUnregister(&epi.waiter)

	// Forget about epi.
	ep.removeLocked(epi)

	file.epollMu.Lock()
	delete(file.epolls, epi)
	file.epollMu.Unlock()

	return nil
}

// NotifyEvent implements waiter.EventListener.NotifyEvent.
func (epi *epollInterest) NotifyEvent(waiter.EventMask) {
	newReady := false
	epi.epoll.readyMu.Lock()
	if !epi.ready {
		newReady = true
		epi.ready = true
		epi.epoll.ready.PushBack(epi)
	}
	epi.readySeq = epi.epoll.readySeq
	epi.epoll.readyMu.Unlock()
	if newReady {
		epi.epoll.q.Notify(waiter.ReadableEvents)
	}
}

// Preconditions: ep.interestMu must be locked.
func (ep *EpollInstance) removeLocked(epi *epollInterest) {
	delete(ep.interest, epi.key)
	if _, ok := ep.updaters[epi]; ok {
		delete(ep.updaters, epi)
		ep.hasUpdaters.Store(len(ep.updaters) != 0)
	}
	epi.mask = 0
	ep.readyMu.Lock()
	if epi.ready {
		epi.ready = false
		ep.ready.Remove(epi)
	}
	ep.readyMu.Unlock()
}

// UpdateEvents makes the registered files, and the files registered with nested
// EpollInstances, notify their waiters of the events that are due. When
// UpdateEvents returns, the notifications of these events are complete. It
// returns false if no registered file can have such events.
func (ep *EpollInstance) UpdateEvents() bool {
	if !ep.hasUpdaters.Load() {
		return false
	}
	ep.updateEvents(epollUpdateSeq.Add(1))
	return true
}

// updateEvents implements UpdateEvents. seq identifies the call to
// UpdateEvents.
func (ep *EpollInstance) updateEvents(seq uint64) {
	ep.interestMu.Lock()
	defer ep.interestMu.Unlock()
	if ep.updateSeq >= seq {
		// This call, or one that started later, already updated ep. So each
		// call updates ep once, even if many paths lead to ep.
		return
	}
	ep.updateSeq = seq
	for epi := range ep.updaters {
		switch impl := epi.key.file.impl.(type) {
		case *EpollInstance:
			impl.updateEvents(seq)
		case EventUpdater:
			impl.UpdateEvents()
		}
	}
}

// ReadEvents appends up to maxReady events to events and returns the updated
// slice of events.
func (ep *EpollInstance) ReadEvents(events []linux.EpollEvent, maxEvents int) []linux.EpollEvent {
	// We can't call FileDescription.Readiness() while holding ep.readyMu.
	// Instead, hold ep.interestMu to prevent changes to the set of
	// epollInterests, then temporarily move all epollInterests already on
	// ep.ready to a local list that we can iterate without holding ep.readyMu.
	// epollInterest.ready is left set to true so that
	// epollInterest.NotifyEvent() doesn't touch epollInterestEntry.
	ep.interestMu.Lock()
	defer ep.interestMu.Unlock()
	var (
		ready    epollInterestList
		notReady epollInterestList
		requeue  epollInterestList
	)
	ep.readyMu.Lock()
	ready.PushBackList(&ep.ready)
	ep.readySeq++
	ep.readyMu.Unlock()
	if ready.Empty() {
		return nil
	}
	defer func() {
		notify := false
		ep.readyMu.Lock()
		// epollInterests that we never checked are re-inserted at the start of
		// ep.ready. epollInterests that were ready are re-inserted at the end
		// for reasons described by EpollInstance.ready.
		ep.ready.PushFrontList(&ready)
		var next *epollInterest
		for epi := notReady.Front(); epi != nil; epi = next {
			next = epi.Next()
			notReady.Remove(epi)
			if epi.readySeq == ep.readySeq {
				// epi.NotifyEvent() was called while we were running.
				ep.ready.PushBack(epi)
				notify = true
			} else {
				epi.ready = false
			}
		}
		ep.ready.PushBackList(&requeue)
		ep.readyMu.Unlock()
		if notify {
			ep.q.Notify(waiter.ReadableEvents)
		}
	}()

	i := 0
	var next *epollInterest
	for epi := ready.Front(); epi != nil; epi = next {
		next = epi.Next()
		// Regardless of what else happens, epi is initially removed from the
		// ready list.
		ready.Remove(epi)
		wmask := waiter.EventMaskFromLinux(epi.mask)
		if epi.mask&linux.EPOLLET != 0 {
			if updater, ok := epi.key.file.impl.(EventUpdater); ok {
				// epi.readiness can notify epi of the events that it
				// returns, which makes epi ready again. Get the
				// notifications of the events that are due now first, and
				// discard them. An event that becomes due after this can
				// still make epi ready again.
				updater.UpdateEvents()
				ep.readyMu.Lock()
				epi.readySeq = ep.readySeq - 1
				ep.readyMu.Unlock()
			}
		}
		ievents := epi.readiness(wmask) & wmask
		if ievents == 0 {
			// Leave epi off the ready list.
			notReady.PushBack(epi)
			continue
		}
		// Determine what we should do with epi.
		switch {
		case epi.mask&linux.EPOLLONESHOT != 0:
			// Clear all events from the mask; they must be re-added by
			// EPOLL_CTL_MOD.
			epi.mask &= linux.EP_PRIVATE_BITS
			fallthrough
		case epi.mask&linux.EPOLLET != 0:
			// Leave epi off the ready list.
			notReady.PushBack(epi)
		default:
			// Queue epi to be moved to the end of the ready list.
			requeue.PushBack(epi)
		}
		// Report ievents.
		events = append(events, linux.EpollEvent{
			Events: ievents.ToLinux(),
			Data:   epi.userData,
		})
		i++
		if i == maxEvents {
			break
		}
	}
	return events
}
