load("//tools:defs.bzl", "go_library")

package(
    default_applicable_licenses = ["//:license"],
    licenses = ["notice"],
)

go_library(
    name = "secfuzz",
    testonly = 1,
    srcs = [
        "secfuzz.go",
        "secfuzz_covermeup.go",
        "secfuzz_nocoverageguidance.go",
    ],
    importpath = "gvisor.dev/gvisor/test/secfuzz",
    visibility = [
        "//:sandbox",
    ],
    deps = [
        "//pkg/abi/linux",
        "//pkg/abi/sentry",
        "//pkg/atomicbitops",
        "//pkg/bpf",
        "//pkg/seccomp",
        "//pkg/sync",
    ],
)

genrule(
    name = "secfuzz_covermeup",
    srcs = ["secfuzz_covermeup.tmpl.go"],
    outs = ["secfuzz_covermeup.go"],
    cmd = (
        "while IFS= read -r line; do" +
        "  if [[ $$line == *GENERATED_LINES_INSERTED_HERE_THIS_IS_A_LOAD_BEARING_COMMENT* ]]; then" +
        "    for ((i = 4095; i >= 1; i--)); do" +
        "      printf '\\tcase %d:\\n\\t\\tif covered[%d] {\\n\\t\\t\\tfuzzee.coverage[%d].Store(true)\\n\\t\\t}\\n\\t\\tfallthrough\\n' $$((i + 1)) $$i $$i;" +
        "    done;" +
        "  else" +
        "    printf '%s\\n' \"$$line\";" +
        "  fi;" +
        "done <$(execpath :secfuzz_covermeup.tmpl.go) >$@"
    ),
)
