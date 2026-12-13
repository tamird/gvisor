# gVisor device executor pilot

Use a dedicated BuildBuddy organization for the pilot. Link only the
`tamird/gvisor` fork through the BuildBuddy GitHub App. Leave default workflows
disabled. The two actions in `buildbuddy.yaml` are manual. Select a reviewed
fork commit in the Workflows UI. The pilot cache and executor keys must be
separate from upstream and release CI. BuildBuddy documents
[cache and executor key permissions](https://www.buildbuddy.io/docs/guide-auth/).

The Terraform module starts at zero workers. Both profiles share a private
subnet. Terraform creates outbound NAT with the first worker and removes it
when the worker map is empty. Enable one profile at a time to check registration
before starting both.
Startup verifies the BuildBuddy executor against its pinned checksum and
installs crun. Set `executor_payload.image` to the private image that contains
`executor.bin` in an ISO9660 filesystem and `executor_payload.sha256` to the
digest of that binary. The startup script loads the reviewed OCI AppArmor
policy from `oci.apparmor` and verifies enforcement before registering. Use
`projects/ubuntu-os-cloud/global/images/ubuntu-2404-noble-amd64-v20261205`
as the pinned Ubuntu 24.04 KVM boot image candidate. The first worker
admission must verify its Python, AppArmor, and iptables support.
For G2, use the pinned Ubuntu 24.04 image
`projects/ubuntu-os-cloud/global/images/ubuntu-2404-noble-amd64-v20261210`.
Startup installs the Ubuntu NVIDIA module for the running kernel and
pins the userspace driver to the nvproxy ABI. It checks the L4 and
generates the CDI specification before registering the executor. A managed
Bazel action compiles vectorAdd from a pinned CUDA test image. Give each
worker service account access to its own numbered executor-key secret version.

Dispatch **Device pilot** first. Match the two TestRunner executions in
BuildBuddy to the registered `gvisor-kvm` and `gvisor-gpu` workers. Check the
fresh pass for each test. Apply with an empty worker map even if the run fails
or a VM reaches its deadline. Verify the Spot instances, boot disks, and NAT
router are gone. Check the executor payload disks as well. A Spot admission
failure ends the attempt.

Dispatch **Bazel matrix** after that admission check passes. It runs AMD64 and
ARM64 wildcard suites and the two explicit device tests with shared remote
caching. Record uncovered Buildkite lanes separately until their test targets
own their setup and worker requirements.
