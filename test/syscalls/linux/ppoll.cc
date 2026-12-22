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

#include <poll.h>
#include <signal.h>
#include <sys/syscall.h>
#include <sys/time.h>
#include <unistd.h>

#include <cerrno>
#include <ctime>

#include "gmock/gmock.h"
#include "gtest/gtest.h"
#include "absl/time/time.h"
#include "test/syscalls/linux/base_poll_test.h"
#include "test/util/file_descriptor.h"
#include "test/util/logging.h"
#include "test/util/posix_error.h"
#include "test/util/save_util.h"
#include "test/util/signal_util.h"
#include "test/util/test_util.h"

namespace gvisor {
namespace testing {
namespace {

// Linux and glibc have a different idea of the sizeof sigset_t. When calling
// the syscall directly, use what the kernel expects.
unsigned kSigsetSize = SIGRTMAX / 8;

// Linux ppoll(2) differs from the glibc wrapper function in that Linux updates
// the timeout with the amount of time remaining. In order to test this behavior
// we need to use the syscall directly.
int syscallPpoll(struct pollfd* fds, nfds_t nfds, struct timespec* timeout_ts,
                 const sigset_t* sigmask, unsigned mask_size) {
  return syscall(SYS_ppoll, fds, nfds, timeout_ts, sigmask, mask_size);
}

class PpollTest : public BasePollTest {
 protected:
  void SetUp() override { BasePollTest::SetUp(); }
  void TearDown() override { BasePollTest::TearDown(); }
};

TEST_F(PpollTest, InvalidFds) {
  // fds is invalid because it's null, but we tell ppoll the length is non-zero.
  struct timespec timeout = {};
  sigset_t sigmask;
  TEST_PCHECK(sigemptyset(&sigmask) == 0);
  EXPECT_THAT(syscallPpoll(nullptr, 1, &timeout, &sigmask, kSigsetSize),
              SyscallFailsWithErrno(EFAULT));
  EXPECT_THAT(syscallPpoll(nullptr, -1, &timeout, &sigmask, kSigsetSize),
              SyscallFailsWithErrno(EINVAL));
}

// See that when fds is null, ppoll behaves like sleep.
TEST_F(PpollTest, NullFds) {
  struct timespec timeout = absl::ToTimespec(absl::Milliseconds(10));
  ASSERT_THAT(syscallPpoll(nullptr, 0, &timeout, nullptr, 0),
              SyscallSucceeds());
  EXPECT_EQ(timeout.tv_sec, 0);
  EXPECT_EQ(timeout.tv_nsec, 0);
}

TEST_F(PpollTest, ZeroTimeout) {
  struct timespec timeout = {};
  ASSERT_THAT(syscallPpoll(nullptr, 0, &timeout, nullptr, 0),
              SyscallSucceeds());
  EXPECT_EQ(timeout.tv_sec, 0);
  EXPECT_EQ(timeout.tv_nsec, 0);
}

TEST_F(PpollTest, NoTimeout) {
  // When there's no timeout, ppoll may never return, so send a signal.
  const AsleepSignaler signaler;
  ASSERT_THAT(syscallPpoll(nullptr, 0, nullptr, nullptr, 0),
              SyscallFailsWithErrno(EINTR));
  EXPECT_TRUE(SignalHandled());
}

TEST_F(PpollTest, InvalidTimeoutNegative) {
  struct timespec timeout = absl::ToTimespec(absl::Nanoseconds(-1));
  EXPECT_THAT(syscallPpoll(nullptr, 0, &timeout, nullptr, 0),
              SyscallFailsWithErrno(EINVAL));
}

TEST_F(PpollTest, InvalidTimeoutNotNormalized) {
  struct timespec timeout = {0, 1000000001};
  EXPECT_THAT(syscallPpoll(nullptr, 0, &timeout, nullptr, 0),
              SyscallFailsWithErrno(EINVAL));
}

TEST_F(PpollTest, InvalidMaskSize) {
  struct timespec timeout = {};
  sigset_t sigmask;
  TEST_PCHECK(sigemptyset(&sigmask) == 0);
  EXPECT_THAT(syscallPpoll(nullptr, 0, &timeout, &sigmask, 128),
              SyscallFailsWithErrno(EINVAL));
}

// Verify that signals blocked by the ppoll mask (that would otherwise be
// allowed) do not interrupt ppoll.
TEST_F(PpollTest, SignalMaskBlocksSignal) {
  // A timeout longer than the test can run.
  struct timespec timeout = absl::ToTimespec(absl::Hours(1));
  int pipe_fds[2];
  ASSERT_THAT(pipe(pipe_fds), SyscallSucceeds());
  const FileDescriptor rfd(pipe_fds[0]);
  const FileDescriptor wfd(pipe_fds[1]);

  // Call with a mask that blocks SIGALRM. Send SIGALRM while ppoll sleeps, then
  // make the pipe readable. See that ppoll returns for the pipe, not for the
  // signal, and that the signal is handled once ppoll restores the mask.
  sigset_t mask;
  ASSERT_THAT(sigprocmask(0, nullptr, &mask), SyscallSucceeds());
  TEST_PCHECK(sigaddset(&mask, SIGALRM) == 0);
  MaybeSave();
  const auto signaler = SignalBlockedThenWake([&wfd] {
    EXPECT_THAT(WriteFd(wfd.get(), "x", 1), SyscallSucceedsWithValue(1));
  });
  struct pollfd pfd = {.fd = rfd.get(), .events = POLLIN};
  ASSERT_THAT(syscallPpoll(&pfd, 1, &timeout, &mask, kSigsetSize),
              SyscallSucceedsWithValue(1));
  EXPECT_EQ(pfd.revents, POLLIN);
  EXPECT_TRUE(SignalHandled());
  EXPECT_GT(absl::DurationFromTimespec(timeout), absl::ZeroDuration());
}

// Verify that signals allowed by the ppoll mask (that would otherwise be
// blocked) interrupt ppoll.
TEST_F(PpollTest, SignalMaskAllowsSignal) {
  // A timeout longer than the test can run.
  struct timespec timeout = absl::ToTimespec(absl::Hours(1));

  sigset_t mask;
  ASSERT_THAT(sigprocmask(0, nullptr, &mask), SyscallSucceeds());

  // Block SIGALRM.
  auto cleanup =
      ASSERT_NO_ERRNO_AND_VALUE(ScopedSignalMask(SIG_BLOCK, SIGALRM));

  // Call with a mask that unblocks SIGALRM. See that ppoll is interrupted.
  MaybeSave();
  const AsleepSignaler signaler;
  ASSERT_THAT(syscallPpoll(nullptr, 0, &timeout, &mask, kSigsetSize),
              SyscallFailsWithErrno(EINTR));
  EXPECT_TRUE(SignalHandled());
  EXPECT_GT(absl::DurationFromTimespec(timeout), absl::ZeroDuration());
}

}  // namespace
}  // namespace testing
}  // namespace gvisor
