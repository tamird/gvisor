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

#ifndef GVISOR_TEST_SYSCALLS_BASE_POLL_TEST_H_
#define GVISOR_TEST_SYSCALLS_BASE_POLL_TEST_H_

#include <signal.h>

#include <atomic>
#include <functional>
#include <memory>

#include "gtest/gtest.h"
#include "test/util/thread_util.h"

namespace gvisor {
namespace testing {

// Base test fixture for poll, select, ppoll, and pselect tests.
//
// This fixture handles SIGALRM. The handler is saved in the constructor and
// restored in the destructor.
class BasePollTest : public ::testing::Test {
 protected:
  BasePollTest();
  ~BasePollTest() override;

  // Returns true if SIGALRM was handled.
  bool SignalHandled() const;

 private:
  // The original SIGALRM handler, to restore in destructor.
  struct sigaction original_alarm_sa_;
};

// AsleepSignaler sends SIGALRM to the thread that creates it each time that
// thread is in an interruptible sleep, until it is destroyed. After each
// signal, it waits until the signal is handled. So if the thread sleeps
// elsewhere before the call under test, for example in a libc lock, the call
// still gets a signal.
class AsleepSignaler {
 public:
  AsleepSignaler();
  ~AsleepSignaler();

  AsleepSignaler(const AsleepSignaler&) = delete;
  AsleepSignaler& operator=(const AsleepSignaler&) = delete;

 private:
  void Run(pid_t tgid, pid_t tid);

  std::atomic<bool> done_ = false;

  // Declared after done_, so that the thread starts after done_ is
  // initialized.
  ScopedThread thread_;
};

// Returns a thread that waits until the calling thread is in an interruptible
// sleep, sends SIGALRM to it, waits a short time, and then calls wake. The
// call under test must block SIGALRM, and only wake may make it return.
//
// A call that wrongly returns for the signal returns before wake, with EINTR,
// if it returns within the short time. A delay can only make such a bug less
// likely to be detected; it cannot fail a correct call.
std::unique_ptr<ScopedThread> SignalBlockedThenWake(std::function<void()> wake);

}  // namespace testing
}  // namespace gvisor

#endif  // GVISOR_TEST_SYSCALLS_BASE_POLL_TEST_H_
