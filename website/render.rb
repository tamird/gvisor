# Copyright 2026 The gVisor Authors.
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

require "fileutils"
require "jekyll"
require "rouge"
require "time"
require "tmpdir"
require_relative "html_checks"

output, tar, node, zones, time_file, server, static_files, syscall_docs, *archives =
  ARGV.map { |path| File.expand_path(path) }
ENV["PATH"] = File.dirname(File.realpath(node))
publication_time_text = File.read(time_file).strip
if publication_time_text.empty?
  abort("Set --repo_env=WEBSITE_PUBLICATION_TIME=<RFC3339 timestamp>, or use make website-build.")
end
unless publication_time_text.match?(/(?:Z|[+-][0-9]{2}:[0-9]{2})\z/)
  abort("WEBSITE_PUBLICATION_TIME must include Z or an explicit UTC offset.")
end
Dir.mktmpdir do |tmp|
  zone = "America/Chicago"
  system(tar, "-xf", zones, "-C", tmp, zone, exception: true)
  ENV["TZ"] = ":#{File.join(tmp, zone)}"
  publication_time = Time.iso8601(publication_time_text).getlocal

  source = File.join(tmp, "input")
  root = File.join(tmp, "output")
  destination = File.join(root, "_site")
  FileUtils.mkdir_p(source)
  FileUtils.mkdir_p(destination)
  archives.each { |archive| system(tar, "-xf", archive, "-C", source, exception: true) }
  FileUtils.cp_r(Dir.children(syscall_docs).map { |entry| File.join(syscall_docs, entry) }, source)

  css = File.join(source, "_sass", "syntax.css")
  File.open(css, "w") do |file|
    Rouge::Theme.find("github").new.render { |line| file.puts(line) }
  end

  # Use relative Sass source paths.
  work = File.join(tmp, "srv", "jekyll")
  FileUtils.mkdir_p(work)
  config = Jekyll.configuration("source" => source, "destination" => destination, "future" => true, "time" => publication_time)
  Dir.chdir(work) { Jekyll::Site.new(config).process }

  system(tar, "-xf", static_files, "-C", destination, exception: true)
  check_html(destination)
  FileUtils.install(server, File.join(root, "server"), mode: 0o755)

  # The file server uses archive modification times for conditional requests.
  Dir.chdir(root) do
    entries = Dir.glob("**/*", File::FNM_DOTMATCH) - ["."]
    File.utime(publication_time, publication_time, *entries)
    IO.popen([
      tar, "-czf", output, "--uid", "0", "--gid", "0", "--uname", "root", "--gname", "root",
      "--options", "gzip:!timestamp", "--no-recursion", "--null", "-T", "-",
    ], "wb") do |input|
      entries.each { |entry| input.write("./", entry, "\0") }
    end
    abort("Could not package website files") unless $?.success?
  end
end
