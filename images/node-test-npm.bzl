"""Integrity-pinned npm tarballs for the Node runtime test image."""

def _node_test_npm_impl(ctx):
    archives = {}
    for lock in ctx.attr.locks:
        shrinkwrap = ctx.path(lock).dirname.get_child("npm-shrinkwrap.json")
        if shrinkwrap.exists:
            fail("{}: npm-shrinkwrap.json overrides the audited package lock".format(lock))
        packages = json.decode(ctx.read(lock))["packages"]
        for path, package in packages.items():
            if not path:
                continue
            if package.get("inBundle"):
                # The enclosing archive already authenticates these bytes.
                parent = path.rsplit("/node_modules/", 1)[0]
                if parent == path or not packages.get(parent, {}).get("integrity", "").startswith("sha512-"):
                    fail("{}: bundled package has no integrity-pinned parent".format(path))
                continue
            url = package.get("resolved", "")
            integrity = package.get("integrity", "")
            if not url.startswith("https://registry.npmjs.org/") or not integrity.startswith("sha512-"):
                fail("{}: expected an integrity-pinned npm registry archive".format(path))
            if url in archives and archives[url] != integrity:
                fail("{}: conflicting integrity values".format(url))
            archives[url] = integrity

    downloads = [
        ctx.download(
            url = url,
            integrity = archives[url],
            output = "archives/{}.tgz".format(index),
            block = False,
        )
        for index, url in enumerate(sorted(archives))
    ]
    for download in downloads:
        download.wait()
    ctx.file("BUILD.bazel", """
filegroup(
    name = "archives",
    srcs = glob(["archives/*.tgz"]),
    visibility = ["//visibility:public"],
)
""")
    return ctx.repo_metadata(reproducible = True)

node_test_npm = repository_rule(
    implementation = _node_test_npm_impl,
    attrs = {"locks": attr.label_list(allow_files = True, mandatory = True)},
)
