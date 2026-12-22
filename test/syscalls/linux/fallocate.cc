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

#include <errno.h>
#include <fcntl.h>
#include <linux/falloc.h>
#include <pthread.h>
#include <sched.h>
#include <signal.h>
#include <sys/eventfd.h>
#include <sys/mman.h>
#include <sys/resource.h>
#include <sys/signalfd.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/timerfd.h>
#include <syscall.h>
#include <time.h>
#include <unistd.h>

#include <atomic>
#include <cstddef>
#include <ctime>
#include <string>

#include "gmock/gmock.h"
#include "gtest/gtest.h"
#include "absl/strings/str_cat.h"
#include "absl/time/clock.h"
#include "absl/time/time.h"
#include "test/syscalls/linux/file_base.h"
#include "test/util/cleanup.h"
#include "test/util/eventfd_util.h"
#include "test/util/file_descriptor.h"
#include "test/util/fs_util.h"
#include "test/util/logging.h"
#include "test/util/multiprocess_util.h"
#include "test/util/posix_error.h"
#include "test/util/signal_util.h"
#include "test/util/socket_util.h"
#include "test/util/temp_path.h"
#include "test/util/test_util.h"
#include "test/util/thread_util.h"

namespace gvisor {
namespace testing {
namespace {

int fallocate(int fd, int mode, off_t offset, off_t len) {
  return RetryEINTR(syscall)(__NR_fallocate, fd, mode, offset, len);
}

class AllocateTest : public FileTest {
  void SetUp() override { FileTest::SetUp(); }
};

TEST_F(AllocateTest, Fallocate) {
  // Check that it starts at size zero.
  struct stat buf;
  ASSERT_THAT(fstat(test_file_fd_.get(), &buf), SyscallSucceeds());
  EXPECT_EQ(buf.st_size, 0);

  // Grow to ten bytes.
  ASSERT_THAT(fallocate(test_file_fd_.get(), 0, 0, 10), SyscallSucceeds());
  ASSERT_THAT(fstat(test_file_fd_.get(), &buf), SyscallSucceeds());
  EXPECT_EQ(buf.st_size, 10);

  // Allocate to a smaller size should be noop.
  ASSERT_THAT(fallocate(test_file_fd_.get(), 0, 0, 5), SyscallSucceeds());
  ASSERT_THAT(fstat(test_file_fd_.get(), &buf), SyscallSucceeds());
  EXPECT_EQ(buf.st_size, 10);

  // Grow again.
  ASSERT_THAT(fallocate(test_file_fd_.get(), 0, 0, 20), SyscallSucceeds());
  ASSERT_THAT(fstat(test_file_fd_.get(), &buf), SyscallSucceeds());
  EXPECT_EQ(buf.st_size, 20);

  // Grow with offset.
  ASSERT_THAT(fallocate(test_file_fd_.get(), 0, 10, 20), SyscallSucceeds());
  ASSERT_THAT(fstat(test_file_fd_.get(), &buf), SyscallSucceeds());
  EXPECT_EQ(buf.st_size, 30);

  // Grow with offset beyond EOF.
  ASSERT_THAT(fallocate(test_file_fd_.get(), 0, 39, 1), SyscallSucceeds());
  ASSERT_THAT(fstat(test_file_fd_.get(), &buf), SyscallSucceeds());
  EXPECT_EQ(buf.st_size, 40);

  // Given length 0 should fail with EINVAL.
  ASSERT_THAT(fallocate(test_file_fd_.get(), 0, 50, 0),
              SyscallFailsWithErrno(EINVAL));
  ASSERT_THAT(fstat(test_file_fd_.get(), &buf), SyscallSucceeds());
  EXPECT_EQ(buf.st_size, 40);
}

TEST_F(AllocateTest, FallocateFromNonzeroOffset) {
  struct stat buf;
  ASSERT_THAT(fstat(test_file_fd_.get(), &buf), SyscallSucceeds());
  EXPECT_EQ(buf.st_size, 0);
  // Grow file starting from offset 5 with length 1.
  ASSERT_THAT(fallocate(test_file_fd_.get(), 0, 5, 1), SyscallSucceeds());
  ASSERT_THAT(fstat(test_file_fd_.get(), &buf), SyscallSucceeds());
  EXPECT_EQ(buf.st_size, 6);
}

TEST_F(AllocateTest, FallocateTimestamps) {
  SKIP_IF(IsRunningOnGvisor() &&
          !ASSERT_NO_ERRNO_AND_VALUE(IsTmpfs(test_file_name_)));

  struct stat before;
  ASSERT_THAT(fstat(test_file_fd_.get(), &before), SyscallSucceeds());

  absl::SleepFor(absl::Milliseconds(10));

  ASSERT_THAT(fallocate(test_file_fd_.get(), 0, 0, 10), SyscallSucceeds());

  struct stat after;
  ASSERT_THAT(fstat(test_file_fd_.get(), &after), SyscallSucceeds());
  EXPECT_EQ(after.st_size, 10);

  const auto ts_gt = [](const struct timespec& a, const struct timespec& b) {
    return (a.tv_sec > b.tv_sec) ||
           (a.tv_sec == b.tv_sec && a.tv_nsec > b.tv_nsec);
  };
  EXPECT_TRUE(ts_gt(after.st_mtim, before.st_mtim));
  EXPECT_TRUE(ts_gt(after.st_ctim, before.st_ctim));
}

TEST_F(AllocateTest, FallocateKeepSize) {
  if (IsRunningOnGvisor()) {
    EXPECT_THAT(fallocate(test_file_fd_.get(), FALLOC_FL_KEEP_SIZE, 0, 10),
                SyscallFailsWithErrno(EOPNOTSUPP));
    return;
  }

  struct stat before;
  ASSERT_THAT(fstat(test_file_fd_.get(), &before), SyscallSucceeds());
  EXPECT_EQ(before.st_size, 0);

  absl::SleepFor(absl::Milliseconds(10));

  int ret = fallocate(test_file_fd_.get(), FALLOC_FL_KEEP_SIZE, 0, 10);
  if (ret != 0 && errno == EOPNOTSUPP) {
    GTEST_SKIP()
        << "FALLOC_FL_KEEP_SIZE not supported by underlying filesystem";
  }
  ASSERT_THAT(ret, SyscallSucceeds());

  struct stat after;
  ASSERT_THAT(fstat(test_file_fd_.get(), &after), SyscallSucceeds());
  EXPECT_EQ(after.st_size, 0);

  const auto ts_gt = [](const struct timespec& a, const struct timespec& b) {
    return (a.tv_sec > b.tv_sec) ||
           (a.tv_sec == b.tv_sec && a.tv_nsec > b.tv_nsec);
  };
  // Linux updates both ctime and mtime on fallocate even with
  // FALLOC_FL_KEEP_SIZE.
  EXPECT_TRUE(ts_gt(after.st_ctim, before.st_ctim));
  EXPECT_TRUE(ts_gt(after.st_mtim, before.st_mtim));
}

TEST_F(AllocateTest, FallocateInvalid) {
  // Invalid FD
  EXPECT_THAT(fallocate(-1, 0, 0, 10), SyscallFailsWithErrno(EBADF));

  // Negative offset and size.
  EXPECT_THAT(fallocate(test_file_fd_.get(), 0, -1, 10),
              SyscallFailsWithErrno(EINVAL));
  EXPECT_THAT(fallocate(test_file_fd_.get(), 0, 0, -1),
              SyscallFailsWithErrno(EINVAL));
  EXPECT_THAT(fallocate(test_file_fd_.get(), 0, -1, -1),
              SyscallFailsWithErrno(EINVAL));
}

TEST_F(AllocateTest, FallocateReadonly) {
  auto file = ASSERT_NO_ERRNO_AND_VALUE(TempPath::CreateFile());
  FileDescriptor fd = ASSERT_NO_ERRNO_AND_VALUE(Open(file.path(), O_RDONLY));
  EXPECT_THAT(fallocate(fd.get(), 0, 0, 10), SyscallFailsWithErrno(EBADF));
}

TEST_F(AllocateTest, FallocateWithOpath) {
  auto file = ASSERT_NO_ERRNO_AND_VALUE(TempPath::CreateFile());
  FileDescriptor fd = ASSERT_NO_ERRNO_AND_VALUE(Open(file.path(), O_PATH));
  EXPECT_THAT(fallocate(fd.get(), 0, 0, 10), SyscallFailsWithErrno(EBADF));
}

TEST_F(AllocateTest, FallocatePipe) {
  int pipes[2];
  EXPECT_THAT(pipe(pipes), SyscallSucceeds());
  auto cleanup = Cleanup([&pipes] {
    EXPECT_THAT(close(pipes[0]), SyscallSucceeds());
    EXPECT_THAT(close(pipes[1]), SyscallSucceeds());
  });

  EXPECT_THAT(fallocate(pipes[1], 0, 0, 10), SyscallFailsWithErrno(ESPIPE));
}

TEST_F(AllocateTest, FallocateChar) {
  const FileDescriptor fd =
      ASSERT_NO_ERRNO_AND_VALUE(Open("/dev/null", O_RDWR));
  EXPECT_THAT(fallocate(fd.get(), 0, 0, 10), SyscallFailsWithErrno(ENODEV));
}

TEST_F(AllocateTest, FallocateRlimit) {
  // Get the current rlimit and restore after test run.
  struct rlimit initial_lim;
  ASSERT_THAT(getrlimit(RLIMIT_FSIZE, &initial_lim), SyscallSucceeds());
  auto cleanup = Cleanup([&initial_lim] {
    EXPECT_THAT(setrlimit(RLIMIT_FSIZE, &initial_lim), SyscallSucceeds());
  });

  // Try growing past the file size limit.
  sigset_t new_mask;
  sigemptyset(&new_mask);
  sigaddset(&new_mask, SIGXFSZ);
  sigprocmask(SIG_BLOCK, &new_mask, nullptr);

  struct rlimit setlim = {};
  setlim.rlim_cur = 1024;
  setlim.rlim_max = RLIM_INFINITY;
  ASSERT_THAT(setrlimit(RLIMIT_FSIZE, &setlim), SyscallSucceeds());

  EXPECT_THAT(fallocate(test_file_fd_.get(), 0, 0, 1025),
              SyscallFailsWithErrno(EFBIG));

  struct timespec timelimit = {};
  timelimit.tv_sec = 10;
  EXPECT_EQ(sigtimedwait(&new_mask, nullptr, &timelimit), SIGXFSZ);
  ASSERT_THAT(sigprocmask(SIG_UNBLOCK, &new_mask, nullptr), SyscallSucceeds());
}

TEST_F(AllocateTest, FallocateOtherFDs) {
  int fd;
  ASSERT_THAT(fd = timerfd_create(CLOCK_MONOTONIC, 0), SyscallSucceeds());
  auto timer_fd = FileDescriptor(fd);
  EXPECT_THAT(fallocate(timer_fd.get(), 0, 0, 10),
              SyscallFailsWithErrno(ENODEV));

  sigset_t mask;
  sigemptyset(&mask);
  ASSERT_THAT(fd = signalfd(-1, &mask, 0), SyscallSucceeds());
  auto sfd = FileDescriptor(fd);
  EXPECT_THAT(fallocate(sfd.get(), 0, 0, 10), SyscallFailsWithErrno(ENODEV));

  auto efd =
      ASSERT_NO_ERRNO_AND_VALUE(NewEventFD(0, EFD_NONBLOCK | EFD_SEMAPHORE));
  EXPECT_THAT(fallocate(efd.get(), 0, 0, 10), SyscallFailsWithErrno(ENODEV));

  auto sockfd = ASSERT_NO_ERRNO_AND_VALUE(Socket(AF_INET, SOCK_DGRAM, 0));
  EXPECT_THAT(fallocate(sockfd.get(), 0, 0, 10), SyscallFailsWithErrno(ENODEV));

  int socks[2];
  ASSERT_THAT(socketpair(AF_UNIX, SOCK_STREAM, PF_UNIX, socks),
              SyscallSucceeds());
  auto sock0 = FileDescriptor(socks[0]);
  auto sock1 = FileDescriptor(socks[1]);
  EXPECT_THAT(fallocate(sock0.get(), 0, 0, 10), SyscallFailsWithErrno(ENODEV));

  int pipefds[2];
  ASSERT_THAT(pipe(pipefds), SyscallSucceeds());
  EXPECT_THAT(fallocate(pipefds[1], 0, 0, 10), SyscallFailsWithErrno(ESPIPE));
  close(pipefds[0]);
  close(pipefds[1]);
}

// Non-fatal signals do not interrupt fallocate(2) on tmpfs.
TEST(FallocateSignalTest, TmpfsNotInterruptedByNonFatalSignal) {
  if (!IsRunningOnGvisor()) {
    // Linux returns EINTR for any pending signal before 6.11.
    auto const version = ASSERT_NO_ERRNO_AND_VALUE(GetKernelVersion());
    SKIP_IF(version.major < 6 || (version.major == 6 && version.minor < 11));
  }

  int memfd;
  ASSERT_THAT(memfd = memfd_create("fallocate", MFD_CLOEXEC),
              SyscallSucceeds());
  FileDescriptor const fd(memfd);

  struct sigaction sa = {};
  sa.sa_handler = +[](int) {};
  auto const cleanup_sa =
      ASSERT_NO_ERRNO_AND_VALUE(ScopedSigaction(SIGUSR1, sa));
  auto const cleanup_mask =
      ASSERT_NO_ERRNO_AND_VALUE(ScopedSignalMask(SIG_UNBLOCK, SIGUSR1));

  // Send signals to this thread continuously while it calls fallocate(2).
  pid_t const tgid = getpid();
  pid_t const tid = gettid();
  std::atomic<bool> done(false);
  ScopedThread signaler([&] {
    while (!done.load()) {
      TEST_PCHECK(tgkill(tgid, tid, SIGUSR1) == 0);
    }
  });
  auto const cleanup_signaler = Cleanup([&] {
    done.store(true);
    signaler.Join();
  });

  constexpr off_t kLength = 8 << 20;
  constexpr int kIterations = 100;
  for (int i = 0; i < kIterations; i++) {
    // Do not retry on EINTR: that is the failure that this test checks for.
    ASSERT_THAT(syscall(__NR_fallocate, fd.get(), 0, 0, kLength),
                SyscallSucceeds())
        << "iteration " << i;
    ASSERT_THAT(ftruncate(fd.get(), 0), SyscallSucceeds());
  }
}

// Returns true if the thread with the given TID is in state "S" in
// /proc/self/task/[tid]/stat.
bool ThreadIsSleeping(pid_t tid) {
  auto const contents =
      GetContents(absl::StrCat("/proc/self/task/", tid, "/stat"));
  if (!contents.ok()) {
    return false;
  }
  std::string const& stat = contents.ValueOrDie();
  size_t const paren = stat.rfind(')');
  return paren != std::string::npos && paren + 2 < stat.size() &&
         stat[paren + 2] == 'S';
}

// A process-directed signal whose default action terminates the process does
// not interrupt fallocate(2) on tmpfs if another thread waits for it in
// sigtimedwait(2): that thread dequeues the signal, so the process does not
// terminate.
TEST(FallocateSignalTest, TmpfsNotInterruptedBySignalForSigtimedwait) {
  if (!IsRunningOnGvisor()) {
    // Linux returns EINTR for any pending signal before 6.11.
    auto const version = ASSERT_NO_ERRNO_AND_VALUE(GetKernelVersion());
    SKIP_IF(version.major < 6 || (version.major == 6 && version.minor < 11));
  }

  // The signal must not reach the test process if the child terminates.
  auto const ret = ASSERT_NO_ERRNO_AND_VALUE(InForkedProcess([] {
    int memfd;
    TEST_PCHECK((memfd = memfd_create("fallocate", MFD_CLOEXEC)) >= 0);
    FileDescriptor const fd(memfd);

    struct sigaction sa = {};
    sa.sa_handler = SIG_DFL;
    TEST_PCHECK(sigaction(SIGTERM, &sa, nullptr) == 0);

    // The main thread is the thread group leader, which kill(2) targets. It
    // blocks SIGTERM, and unblocks it only in sigtimedwait(2). The other
    // threads inherit this signal mask; the allocators then unblock SIGTERM.
    sigset_t set;
    sigemptyset(&set);
    sigaddset(&set, SIGTERM);
    TEST_CHECK(pthread_sigmask(SIG_BLOCK, &set, nullptr) == 0);

    pid_t const pid = getpid();
    pid_t const waiter = gettid();
    constexpr int kSignals = 1000;
    std::atomic<int> consumed(0);
    std::atomic<bool> done(false);
    std::atomic<int> eintr(0);

    auto allocate = [&] {
      TEST_CHECK(pthread_sigmask(SIG_UNBLOCK, &set, nullptr) == 0);
      while (!done.load()) {
        // Do not retry on EINTR: that is the failure that this test checks
        // for.
        if (syscall(__NR_fallocate, fd.get(), 0, 0, 4096) != 0) {
          TEST_PCHECK(errno == EINTR);
          eintr.fetch_add(1);
        }
      }
    };
    ScopedThread allocator1(allocate);
    ScopedThread allocator2(allocate);

    // Send each signal only while the main thread waits for it in
    // sigtimedwait(2). Otherwise, Linux delivers the signal to an allocator,
    // which terminates the process.
    ScopedThread sender([&] {
      for (int i = 0; i < kSignals; i++) {
        while (consumed.load() != i || !ThreadIsSleeping(waiter)) {
          sched_yield();
        }
        TEST_PCHECK(kill(pid, SIGTERM) == 0);
      }
    });

    for (int i = 0; i < kSignals; i++) {
      siginfo_t info;
      TEST_PCHECK(sigtimedwait(&set, &info, nullptr) == SIGTERM);
      consumed.store(i + 1);
    }
    sender.Join();
    done.store(true);
    allocator1.Join();
    allocator2.Join();
    TEST_CHECK_MSG(eintr.load() == 0, "fallocate failed with EINTR");
  }));
  EXPECT_EQ(ret, 0) << "status " << ret;
}

}  // namespace
}  // namespace testing
}  // namespace gvisor
