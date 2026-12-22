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
#include <sys/syscall.h>
#include <sys/timerfd.h>
#include <sys/types.h>
#include <syscall.h>
#include <time.h>
#include <unistd.h>

#include <memory>

#include "gmock/gmock.h"
#include "gtest/gtest.h"
#include "absl/functional/function_ref.h"
#include "absl/memory/memory.h"
#include "absl/strings/str_cat.h"
#include "absl/time/clock.h"
#include "absl/time/time.h"
#include "test/util/cleanup.h"
#include "test/util/file_descriptor.h"
#include "test/util/logging.h"
#include "test/util/posix_error.h"
#include "test/util/save_util.h"
#include "test/util/test_util.h"
#include "test/util/thread_util.h"

namespace gvisor {
namespace testing {

static volatile int timer_fired = 0;
static void SigAlarmHandler(int, siginfo_t*, void*) { timer_fired = 1; }

BasePollTest::BasePollTest() {
  // Register our SIGALRM handler, but save the original so we can restore in
  // the destructor.
  struct sigaction sa = {};
  sa.sa_sigaction = SigAlarmHandler;
  sigfillset(&sa.sa_mask);
  TEST_PCHECK(sigaction(SIGALRM, &sa, &original_alarm_sa_) == 0);
}

BasePollTest::~BasePollTest() {
  ClearTimer();
  TEST_PCHECK(sigaction(SIGALRM, &original_alarm_sa_, nullptr) == 0);
}

void BasePollTest::SetTimer(absl::Duration duration) {
  pid_t tgid = getpid();
  pid_t tid = gettid();
  ClearTimer();

  // Create a new timer thread.
  timer_ = std::make_unique<TimerThread>(absl::Now() + duration, tgid, tid);
}

bool BasePollTest::TimerFired() const { return timer_fired; }

void BasePollTest::ClearTimer() {
  timer_.reset();
  timer_fired = 0;
}

void TimerExpiresAtTimeoutTest(
    absl::FunctionRef<int(int fd, absl::Duration timeout)> wait) {
  constexpr int kIterations = 25;
  constexpr absl::Duration kTimeout = absl::Milliseconds(1);
  const DisableSave ds;  // Timing-related.
  const Cleanup unpin = ASSERT_NO_ERRNO_AND_VALUE(PinToCurrentCPU());
  for (const clockid_t clock :
       {CLOCK_MONOTONIC, CLOCK_BOOTTIME, CLOCK_REALTIME}) {
    SCOPED_TRACE(clock == CLOCK_MONOTONIC  ? "CLOCK_MONOTONIC"
                 : clock == CLOCK_BOOTTIME ? "CLOCK_BOOTTIME"
                                           : "CLOCK_REALTIME");
    const int fd = timerfd_create(clock, 0);
    ASSERT_THAT(fd, SyscallSucceeds());
    const FileDescriptor tfd(fd);
    for (int i = 0; i < kIterations; i++) {
      SCOPED_TRACE(absl::StrCat("iteration ", i));
      // Use a relative expiration time on CLOCK_MONOTONIC and
      // CLOCK_BOOTTIME, and an absolute expiration time on CLOCK_REALTIME.
      int flags = 0;
      struct itimerspec its = {.it_value = absl::ToTimespec(kTimeout)};
      if (clock == CLOCK_REALTIME) {
        struct timespec now;
        ASSERT_THAT(clock_gettime(clock, &now), SyscallSucceeds());
        flags = TFD_TIMER_ABSTIME;
        its.it_value = absl::ToTimespec(absl::TimeFromTimespec(now) + kTimeout);
      }
      ASSERT_THAT(timerfd_settime(tfd.get(), flags, &its, nullptr),
                  SyscallSucceeds());
      int ret;
      ASSERT_THAT(ret = wait(tfd.get(), kTimeout), SyscallSucceeds());
      if (ret == 0 && clock == CLOCK_REALTIME) {
        // CLOCK_REALTIME can go backwards, or advance slower than the clock
        // of the timeout. Then the timer can be due after the timeout.
        struct timespec now;
        ASSERT_THAT(clock_gettime(clock, &now), SyscallSucceeds());
        if (absl::TimeFromTimespec(now) <
            absl::TimeFromTimespec(its.it_value)) {
          continue;
        }
        ASSERT_THAT(ret = wait(tfd.get(), absl::ZeroDuration()),
                    SyscallSucceeds());
      }
      ASSERT_EQ(ret, 1);
    }
  }
}

}  // namespace testing
}  // namespace gvisor
