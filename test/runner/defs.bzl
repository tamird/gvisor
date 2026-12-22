"""Defines a rule for syscall test targets."""

load("@bazel_skylib//rules:native_binary.bzl", "native_test")
load("//tools:defs.bzl", "default_platform", "kcfi_executable", "platform_capabilities", "platforms", "save_restore_platforms", "test_requirements", "with_test_requirements", "without_race")

# The memory, in MiB, of a race variant's test VM. The race detector keeps
# shadow memory and history for the memory that Go code uses, so a sandbox
# needs more memory than the default VM of a small or medium test has.
_RACE_MEMORY_MIB = 2048

# The default timeout of each test size.
_SIZE_TIMEOUTS = {
    "small": "short",
    "medium": "moderate",
    "large": "long",
    "enormous": "eternal",
}

# The timeout of a race variant for each timeout of its test: the next longer
# timeout, or eternal. The race flavor of runsc also has the lockdep checker,
# which makes system call tests slower still. On ARM64, a sendfile_test
# variant takes up to 620 seconds, about twice the 300-second moderate timeout.
_RACE_TIMEOUTS = {
    "short": "moderate",
    "moderate": "long",
    "long": "eternal",
    "eternal": "eternal",
}

# Maps platform names to a GVISOR_PLATFORM_SUPPORT environment variable consumed by platform_util.cc
_platform_support_env_vars = {
    platform: ",".join(sorted([
        ("%s:%s" % (capability, "TRUE" if supported else "FALSE"))
        for capability, supported in support.items()
    ]))
    for platform, support in platform_capabilities.items()
}

def _syscall_test(
        test,
        platform,
        use_tmpfs,
        tags,
        debug,
        network = "none",
        limit_ephemeral_ports = False,
        file_access = "exclusive",
        overlay = False,
        add_host_uds = False,
        add_host_connector = False,
        add_host_fifo = False,
        add_host_tty = False,
        iouring = False,
        container = None,
        one_sandbox = True,
        fusefs = False,
        directfs = False,
        leak_check = False,
        save = False,
        save_resume = False,
        nftables = False,
        kvm_use_cpu_nums = True,
        in_sandbox_cgroup = "v1",
        requires_atime = False,
        add_host_random = False,
        requirements = None,
        race_detector = True,
        size = "medium",
        timeout = None,
        args = [],
        **kwargs):
    limit_ephemeral_ports = limit_ephemeral_ports and (network == "host" or platform == "native")
    if limit_ephemeral_ports:
        container = True

    # Prepend "runsc" to non-native platform names.
    full_platform = platform if platform == "native" else "runsc_" + platform

    # Name the test appropriately.
    name = test.split(":")[1] + "_" + full_platform
    if file_access == "shared":
        name += "_shared"
    if overlay:
        name += "_overlay"
    if network != "none":
        name += "_" + network + "net"
    if fusefs:
        name += "_fuse"
    if directfs:
        name += "_directfs"
    if save:
        name += "_save"
    if save_resume:
        name += "_save_resume"
    if nftables:
        name += "_nftables"

    # Apply all tags.
    if tags == None:
        tags = []

    # Add the full_platform and file access in a tag to make it easier to run
    # all the tests on a specific flavor. Use --test_tag_filters=runsc_systrap,file_shared.
    tags = list(tags)
    tags += [full_platform, "file_" + file_access]

    if save or save_resume:
        tags.append("allsave")
        if platform in save_restore_platforms:
            if save:
                tags.append("save_restore")
            if save_resume:
                tags.append("save_resume")

    # Hash this target into one of 15 buckets. This can be used to
    # randomly split targets between different workflows.
    hash15 = hash(native.package_name() + name) % 15
    tags.append("hash15:" + str(hash15))
    tags.append("hash15")

    # Disable off-host networking.
    tags.append("requires-net:loopback")
    tags.append("requires-net:ipv4")
    tags.append("block-network")

    # The race detector instruments runsc, so only tests that run in gVisor
    # can run with it. Tests that restore a sandbox are too slow with it: on
    # ARM64, mmap_test takes 44 of the 60 minutes of the eternal timeout.
    race_variant = race_detector and platform != "native" and not save

    if container == None:
        # Containerize in the following cases:
        #  - "container" is explicitly specified as a tag
        #  - Running tests natively
        #  - Running tests with host networking
        container = "container" in tags or network == "host"

    if platform == "native":
        # The "native" platform supports everything.
        platform_support = ",".join(sorted([
            ("%s:TRUE" % key)
            for key in platform_capabilities[default_platform].keys()
        ]))
    else:
        platform_support = _platform_support_env_vars.get(platform, "")

    runner_args = [
        # Arguments are passed directly to runner binary.
        "--platform=" + platform,
        "--platform-support=" + platform_support,
        "--network=" + network,
        "--use-tmpfs=" + str(use_tmpfs),
        "--fusefs=" + str(fusefs),
        "--file-access=" + file_access,
        "--overlay=" + str(overlay),
        "--add-host-uds=" + str(add_host_uds),
        "--add-host-connector=" + str(add_host_connector),
        "--add-host-fifo=" + str(add_host_fifo),
        "--add-host-random=" + str(add_host_random),
        "--add-host-tty=" + str(add_host_tty),
        "--strace=" + str(debug),
        "--debug=" + str(debug),
        "--container=" + str(container),
        "--one-sandbox=" + str(one_sandbox),
        "--iouring=" + str(iouring),
        "--directfs=" + str(directfs),
        "--leak-check=" + str(leak_check),
        "--save=" + str(save),
        "--save-resume=" + str(save_resume),
        "--nftables=" + str(nftables),
        "--kvm-use-cpu-nums=" + str(kvm_use_cpu_nums),
    ]

    if in_sandbox_cgroup:
        runner_args.append("--in-sandbox-cgroup=" + in_sandbox_cgroup)

    if limit_ephemeral_ports:
        runner_args.append("--limit-ephemeral-ports")

    # Trace points are platform agnostic, so enable them for ptrace only.
    if platform == "ptrace":
        runner_args.append("--trace")

    # Run the test binary built through kcfi_transition. All variants of a test
    # share one kcfi_executable target.
    kcfi_name = test.split(":")[1] + "_kcfi"
    if not native.existing_rule(kcfi_name):
        kcfi_executable(
            name = kcfi_name,
            binary = test,
            testonly = True,
        )
    kcfi_test = ":" + kcfi_name

    # setup_container takes the runner and the test binary, then the runner's
    # arguments.
    runner = Label("//test/runner:runner")
    setup_container = Label("//test/runner/setup_container")
    launch_args = ["--syscall-test", "$(rootpath %s)" % runner, "$(rootpath %s)" % kcfi_test]

    # Native always uses a host directory; FUSE variants use guest tmpfs.
    if requires_atime and (platform == "native" or not use_tmpfs):
        launch_args.append("--require-atime")
    launch_args += runner_args + args

    # Native, ptrace and systrap tests create namespaces.
    privileged = platform in ("native", "ptrace", "systrap")
    requirements = requirements or test_requirements()
    native_test(
        name = name,
        src = setup_container,
        out = name,
        args = launch_args,
        data = [runner, kcfi_test, Label("//:release")],
        tags = tags if race_variant else without_race(tags),
        size = size,
        timeout = timeout,
        **with_test_requirements(kwargs, requirements = requirements, privileged = privileged),
    )

    if not race_variant:
        return

    # The race variant runs runsc built with the Go race detector, from
    # //:release-race. With --release, the runner uses it in place of RUNTIME
    # and GVISOR_SIDECAR_BINARIES_DIR, so that the variant cannot run another
    # runsc.
    race_release = Label("//:release-race")
    race_requirements = test_requirements(
        cpus = requirements.cpus,
        memory_mib = max(_RACE_MEMORY_MIB, requirements.memory_mib or 0),
    )
    native_test(
        name = name + "_race",
        src = setup_container,
        out = name + "_race",
        # The runfiles path of race_release.
        args = launch_args + ["--release=release-race"],
        data = [runner, kcfi_test, race_release],
        tags = tags + ["race"],
        size = size,
        timeout = _RACE_TIMEOUTS[timeout or _SIZE_TIMEOUTS[size]],
        **with_test_requirements(kwargs, requirements = race_requirements, privileged = privileged),
    )

def all_platforms():
    """All platforms returns a list of all platforms."""
    available = dict(platforms.items())
    available[default_platform] = platforms.get(default_platform, [])
    return available.items()

def syscall_test_variants(
        test,
        use_tmpfs = False,
        add_fusefs = False,
        add_overlay = False,
        add_host_uds = False,
        add_host_connector = False,
        add_host_fifo = False,
        add_host_tty = False,
        add_hostinet = False,
        add_directfs = True,
        one_sandbox = True,
        iouring = False,
        allow_native = True,  # buildifier: disable=unused-variable
        leak_check = True,
        debug = True,
        container = None,
        tags = None,
        save = False,
        save_resume = False,
        size = "medium",
        timeout = None,
        overlay = False,
        nftables = False,
        kvm_use_cpu_nums = False,
        in_sandbox_cgroup = "v1",
        race_detector = True,
        limit_ephemeral_ports = False,
        requires_atime = False,
        add_host_random = False,
        requirements = None,
        args = [],
        **kwargs):
    """Generates syscall tests for all variants.

    Args:
      test: the test target.
      use_tmpfs: use tmpfs in the defined tests.
      add_fusefs: add a fusefs test.
      add_overlay: add an overlay test.
      add_host_uds: setup bound UDS on the host.
      add_host_connector: setup host threads to connect to bound UDS created by sandbox.
      add_host_fifo: setup FIFO files on the host.
      add_host_tty: setup host TTY at /dev/tty.
      add_hostinet: add a hostinet test.
      add_directfs: add a directfs test.
      one_sandbox: runs each unit test in a new sandbox instance.
      iouring: enable IO_URING support.
      allow_native: generate a native test variant.
      debug: enable debug output.
      container: Run the test in a container. If None, determined from other information.
      tags: starting test tags.
      leak_check: enables leak check.
      save: save restore test.
      size: test size.
      timeout: timeout for the test.
      save_resume: save resume test.
      overlay: add overlayfs test variants.
      nftables: if nftables is true, enable nftables.
      kvm_use_cpu_nums: use cpu numbers in kvm platform.
      in_sandbox_cgroup: cgroup version to use inside the sandbox.
      race_detector: add a `_race` variant of each test that runs in gVisor
        and does not restore. It runs runsc built with the Go race detector.
        If False, the tests must not run with the race detector. See
        without_race.
      limit_ephemeral_ports: limit the ephemeral port range in the test's
        network namespace.
      requires_atime: the test needs host atime updates.
      add_host_random: bind the host random device at /dev/random.
      requirements: the result of test_requirements.
      args: more runner arguments.
      **kwargs: more test rule arguments.
    """
    for platform, platform_tags in all_platforms():
        # Add directfs to the default platform variant.
        directfs = add_directfs and platform == default_platform
        _syscall_test(
            test = test,
            platform = platform,
            use_tmpfs = use_tmpfs,
            add_host_uds = add_host_uds,
            add_host_connector = add_host_connector,
            add_host_fifo = add_host_fifo,
            add_host_tty = add_host_tty,
            tags = platform_tags + tags,
            iouring = iouring,
            directfs = directfs,
            debug = debug,
            container = container,
            one_sandbox = one_sandbox,
            leak_check = leak_check,
            save = save,
            save_resume = save_resume,
            size = size,
            timeout = timeout,
            overlay = overlay,
            nftables = nftables,
            kvm_use_cpu_nums = kvm_use_cpu_nums,
            in_sandbox_cgroup = in_sandbox_cgroup,
            race_detector = race_detector,
            limit_ephemeral_ports = limit_ephemeral_ports,
            requires_atime = requires_atime,
            add_host_random = add_host_random,
            requirements = requirements,
            args = args,
            **kwargs,
        )

    if add_overlay:
        _syscall_test(
            test = test,
            platform = default_platform,
            use_tmpfs = use_tmpfs,
            add_host_uds = add_host_uds,
            add_host_connector = add_host_connector,
            add_host_fifo = add_host_fifo,
            add_host_tty = add_host_tty,
            tags = platforms.get(default_platform, []) + tags,
            debug = debug,
            iouring = iouring,
            container = container,
            one_sandbox = one_sandbox,
            overlay = True,
            leak_check = leak_check,
            save = save,
            save_resume = save_resume,
            size = size,
            timeout = timeout,
            nftables = nftables,
            kvm_use_cpu_nums = kvm_use_cpu_nums,
            in_sandbox_cgroup = in_sandbox_cgroup,
            race_detector = race_detector,
            limit_ephemeral_ports = limit_ephemeral_ports,
            requires_atime = requires_atime,
            add_host_random = add_host_random,
            requirements = requirements,
            args = args,
            **kwargs,
        )

    # Connected host sockets do not survive restore, so the save tests are
    # skipped and only the save_resume tests are generated.
    if add_hostinet and not save:
        _syscall_test(
            test = test,
            platform = default_platform,
            use_tmpfs = use_tmpfs,
            network = "host",
            add_host_uds = add_host_uds,
            add_host_connector = add_host_connector,
            add_host_fifo = add_host_fifo,
            add_host_tty = add_host_tty,
            tags = platforms.get(default_platform, []) + tags,
            debug = debug,
            iouring = iouring,
            container = container,
            one_sandbox = one_sandbox,
            leak_check = leak_check,
            save = save,
            save_resume = save_resume,
            size = size,
            timeout = timeout,
            nftables = nftables,
            kvm_use_cpu_nums = kvm_use_cpu_nums,
            in_sandbox_cgroup = in_sandbox_cgroup,
            race_detector = race_detector,
            limit_ephemeral_ports = limit_ephemeral_ports,
            requires_atime = requires_atime,
            add_host_random = add_host_random,
            requirements = requirements,
            args = args,
            **kwargs,
        )
    if not use_tmpfs:
        # Also test shared gofer access.
        _syscall_test(
            test = test,
            platform = default_platform,
            use_tmpfs = use_tmpfs,
            add_host_uds = add_host_uds,
            add_host_connector = add_host_connector,
            add_host_fifo = add_host_fifo,
            add_host_tty = add_host_tty,
            tags = platforms.get(default_platform, []) + tags,
            iouring = iouring,
            debug = debug,
            container = container,
            one_sandbox = one_sandbox,
            file_access = "shared",
            leak_check = leak_check,
            save = save,
            save_resume = save_resume,
            size = size,
            timeout = timeout,
            nftables = nftables,
            kvm_use_cpu_nums = kvm_use_cpu_nums,
            in_sandbox_cgroup = in_sandbox_cgroup,
            race_detector = race_detector,
            limit_ephemeral_ports = limit_ephemeral_ports,
            requires_atime = requires_atime,
            add_host_random = add_host_random,
            requirements = requirements,
            args = args,
            **kwargs,
        )
    if add_fusefs:
        _syscall_test(
            test = test,
            platform = default_platform,
            use_tmpfs = True,
            fusefs = True,
            add_host_uds = add_host_uds,
            add_host_connector = add_host_connector,
            add_host_fifo = add_host_fifo,
            add_host_tty = add_host_tty,
            tags = platforms.get(default_platform, []) + tags,
            debug = debug,
            container = container,
            one_sandbox = one_sandbox,
            leak_check = leak_check,
            save = save,
            save_resume = save_resume,
            size = size,
            timeout = timeout,
            nftables = nftables,
            kvm_use_cpu_nums = kvm_use_cpu_nums,
            in_sandbox_cgroup = in_sandbox_cgroup,
            race_detector = race_detector,
            limit_ephemeral_ports = limit_ephemeral_ports,
            requires_atime = requires_atime,
            add_host_random = add_host_random,
            requirements = requirements,
            args = args,
            **kwargs,
        )

def syscall_test(
        test,
        use_tmpfs = False,
        add_fusefs = False,
        add_overlay = False,
        add_host_uds = False,
        add_host_connector = False,
        add_host_fifo = False,
        add_host_tty = False,
        add_hostinet = False,
        add_directfs = True,
        one_sandbox = True,
        iouring = False,
        allow_native = True,  # buildifier: disable=unused-variable
        leak_check = True,
        debug = None,
        container = None,
        tags = None,
        save = None,
        size = "medium",
        timeout = None,
        overlay = False,
        nftables = False,
        perf = False,
        kvm_use_cpu_nums = False,
        in_sandbox_cgroup = "v1",
        race_detector = True,
        limit_ephemeral_ports = False,
        requires_atime = False,
        add_host_random = False,
        requirements = None,
        args = [],
        **kwargs):
    """syscall_test is a macro that will create targets for all platforms.

    Args:
      test: the test target.
      use_tmpfs: use tmpfs in the defined tests.
      add_fusefs: add a fusefs test.
      add_overlay: add an overlay test.
      add_host_uds: setup bound UDS on the host.
      add_host_connector: setup host threads to connect to bound UDS created by sandbox.
      add_host_fifo: setup FIFO files on the host.
      add_host_tty: setup host TTY at /dev/tty.
      add_hostinet: add a hostinet test.
      add_directfs: add a directfs test.
      one_sandbox: runs each unit test in a new sandbox instance.
      iouring: enable IO_URING support.
      allow_native: generate a native test variant.
      debug: enable debug output.
      container: Run the test in a container. If None, determined from other information.
      tags: starting test tags.
      leak_check: enables leak check.
      save: enables save/restore and save/resume test variants.
      size: test size.
      timeout: timeout of the tests that do not save.
      overlay: add overlayfs test variants.
      nftables: if nftables is true, enable nftables.
      perf: test is a benchmark.
      kvm_use_cpu_nums: use cpu numbers in kvm platform.
      in_sandbox_cgroup: cgroup version to use inside the sandbox.
      race_detector: add a `_race` variant of each test that runs in gVisor
        and does not restore. It runs runsc built with the Go race detector.
        If False, or if perf is True, the tests must not run with the race
        detector. See without_race.
      limit_ephemeral_ports: limit the ephemeral port range in the test's
        network namespace.
      requires_atime: the test needs host atime updates.
      add_host_random: bind the host random device at /dev/random.
      requirements: the result of test_requirements.
      args: more runner arguments.
      **kwargs: more test rule arguments.
    """
    if not tags:
        tags = []

    # Debug logs and save/save_resume test variants are disabled by default for
    # benchmarks and enabled by default otherwise.
    if debug == None:
        debug = not perf
    if save == None:
        # add_host_tty is not compatible with save/resume
        save = not perf and not add_host_tty
    if perf:
        tags.append("perf")

        # The race detector distorts benchmark results.
        race_detector = False

    if allow_native:
        _syscall_test(
            test = test,
            platform = "native",
            use_tmpfs = False,
            add_host_uds = add_host_uds,
            add_host_connector = add_host_connector,
            add_host_fifo = add_host_fifo,
            add_host_tty = add_host_tty,
            tags = tags,
            iouring = iouring,
            debug = debug,
            container = container,
            one_sandbox = one_sandbox,
            timeout = timeout,
            kvm_use_cpu_nums = kvm_use_cpu_nums,
            in_sandbox_cgroup = in_sandbox_cgroup,
            race_detector = race_detector,
            limit_ephemeral_ports = limit_ephemeral_ports,
            requires_atime = requires_atime,
            add_host_random = add_host_random,
            requirements = requirements,
            args = args,
            **kwargs,
        )

    syscall_test_variants(
        test,
        use_tmpfs,
        add_fusefs,
        add_overlay,
        add_host_uds,
        add_host_connector,
        add_host_fifo,
        add_host_tty,
        add_hostinet,
        add_directfs,
        one_sandbox,
        iouring,
        allow_native,
        leak_check,
        debug,
        container,
        tags,
        False,  # save, generate all tests without save variant.
        False,  # save_resume, generate all tests without save_resume variant.
        size,
        timeout,
        overlay = overlay,
        nftables = nftables,
        kvm_use_cpu_nums = kvm_use_cpu_nums,
        in_sandbox_cgroup = in_sandbox_cgroup,
        race_detector = race_detector,
        limit_ephemeral_ports = limit_ephemeral_ports,
        requires_atime = requires_atime,
        add_host_random = add_host_random,
        requirements = requirements,
        args = args,
        **kwargs,
    )

    # Add save and save_resume variants to all other variants generated above.
    if save:
        # Saving the sandbox needs at least a large worker. Keep a higher
        # estimate when the test itself needs more memory.
        save_size = "enormous" if size == "enormous" else "large"

        syscall_test_variants(
            test,
            use_tmpfs,
            add_fusefs,
            add_overlay,
            add_host_uds,
            add_host_connector,
            add_host_fifo,
            add_host_tty,
            add_hostinet,
            add_directfs,
            one_sandbox,
            iouring,
            allow_native,
            leak_check,
            debug,
            container,
            tags,
            True,  # save, generate all tests with save variant.
            False,  # save_resume, generate all tests without save_resume variant.
            save_size,
            "long",  # timeout, use long timeout for S/R tests.
            nftables = nftables,
            kvm_use_cpu_nums = kvm_use_cpu_nums,
            in_sandbox_cgroup = in_sandbox_cgroup,
            race_detector = race_detector,
            limit_ephemeral_ports = limit_ephemeral_ports,
            requires_atime = requires_atime,
            add_host_random = add_host_random,
            requirements = requirements,
            args = args,
            **kwargs,
        )

        # Add save resume variant to all other variants generated above.
        syscall_test_variants(
            test,
            use_tmpfs,
            add_fusefs,
            add_overlay,
            add_host_uds,
            add_host_connector,
            add_host_fifo,
            add_host_tty,
            add_hostinet,
            add_directfs,
            one_sandbox,
            iouring,
            allow_native,
            leak_check,
            debug,
            container,
            tags,
            False,  # save, generate all tests without save variant.
            True,  # save_resume, generate all tests with save_resume variant.
            save_size,
            "long",  # timeout, use long timeout for S/R tests.
            nftables = nftables,
            kvm_use_cpu_nums = kvm_use_cpu_nums,
            in_sandbox_cgroup = in_sandbox_cgroup,
            race_detector = race_detector,
            limit_ephemeral_ports = limit_ephemeral_ports,
            requires_atime = requires_atime,
            add_host_random = add_host_random,
            requirements = requirements,
            args = args,
            **kwargs,
        )
