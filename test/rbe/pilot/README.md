# gVisor device executor pilot

Use a dedicated BuildBuddy organization for the pilot. Link only the
`tamird/gvisor` fork through the BuildBuddy GitHub App. Leave default workflows
disabled. The two actions in `buildbuddy.yaml` are manual. Select a reviewed
fork commit in the Workflows UI. The pilot cache and executor keys must be
separate from upstream and release CI. BuildBuddy documents
[cache and executor key permissions](https://www.buildbuddy.io/docs/guide-auth/).

The Terraform module starts at zero workers. For an approved project and subnet,
enable one profile at a time to check registration before starting both.
Startup installs the checksum-pinned BuildBuddy executor and crun. Use images
with Python 3.11 or newer, a default route, and iptables with host NAT support.
The GPU VM provides an L4-compatible driver and the NVIDIA CDI tools. A managed
Bazel action compiles vectorAdd from a pinned CUDA test image. Give each
worker service account access to its own numbered executor-key secret version.

Dispatch **Device pilot** first. Match the two TestRunner executions in
BuildBuddy to the registered `gvisor-kvm` and `gvisor-gpu` workers. Check the
fresh pass for each test and verify both Spot instances and their disks are
deleted. Provision workers only for an approved run. A Spot admission
failure ends the attempt.

Dispatch **Bazel matrix** after that admission check passes. It runs AMD64 and
ARM64 wildcard suites and the two explicit device tests with shared remote
caching. Record uncovered Buildkite lanes separately until their test targets
own their setup and worker requirements.
