// Copyright 2018 The gVisor Authors.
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

#include "test/syscalls/linux/base_poll_test.h"

#include <signal.h>
#include <unistd.h>

#include <atomic>
#include <functional>
#include <memory>
#include <utility>

#include "gtest/gtest.h"
#include "absl/time/clock.h"
#include "absl/time/time.h"
#include "test/util/logging.h"
#include "test/util/posix_error.h"
#include "test/util/proc_util.h"
#include "test/util/signal_util.h"
#include "test/util/thread_util.h"

namespace gvisor {
namespace testing {

namespace {

std::atomic<int> signals_handled = 0;

void SigAlarmHandler(int, siginfo_t*, void*) { signals_handled.fetch_add(1); }

// How long SignalBlockedThenWake waits between the signal and wake.
constexpr absl::Duration kBlockedSignalCheck = absl::Milliseconds(100);

}  // namespace

BasePollTest::BasePollTest() {
  signals_handled.store(0);
  // Register our SIGALRM handler, but save the original so we can restore in
  // the destructor.
  //
  // poll, ppoll, select and pselect fail with EINTR even with SA_RESTART.
  // SA_RESTART keeps a signal that comes after the call from failing other
  // system calls of the test.
  struct sigaction sa = {};
  sa.sa_sigaction = SigAlarmHandler;
  sa.sa_flags = SA_SIGINFO | SA_RESTART;
  sigfillset(&sa.sa_mask);
  TEST_PCHECK(sigaction(SIGALRM, &sa, &original_alarm_sa_) == 0);
}

BasePollTest::~BasePollTest() {
  TEST_PCHECK(sigaction(SIGALRM, &original_alarm_sa_, nullptr) == 0);
}

bool BasePollTest::SignalHandled() const { return signals_handled.load() > 0; }

AsleepSignaler::AsleepSignaler()
    : thread_([this, tgid = getpid(), tid = gettid()] { Run(tgid, tid); }) {}

AsleepSignaler::~AsleepSignaler() { done_.store(true); }

void AsleepSignaler::Run(pid_t tgid, pid_t tid) {
  while (true) {
    // Once done_ is set, the thread sleeps in the join, so this returns.
    if (const PosixError err = WaitUntilInterruptibleSleep(tgid, tid);
        !err.ok()) {
      ADD_FAILURE() << err;
      return;
    }
    if (done_.load()) {
      return;
    }
    const int handled = signals_handled.load();
    TEST_PCHECK(tgkill(tgid, tid, SIGALRM) == 0);
    while (signals_handled.load() == handled) {
      if (done_.load()) {
        return;
      }
      absl::SleepFor(absl::Milliseconds(1));
    }
  }
}

std::unique_ptr<ScopedThread> SignalBlockedThenWake(
    std::function<void()> wake) {
  const pid_t tgid = getpid();
  const pid_t tid = gettid();
  return std::make_unique<ScopedThread>([tgid, tid, wake = std::move(wake)] {
    if (const PosixError err = WaitUntilInterruptibleSleep(tgid, tid);
        !err.ok()) {
      ADD_FAILURE() << err;
      return;
    }
    TEST_PCHECK(tgkill(tgid, tid, SIGALRM) == 0);
    absl::SleepFor(kBlockedSignalCheck);
    wake();
  });
}

}  // namespace testing
}  // namespace gvisor
