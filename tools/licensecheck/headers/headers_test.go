// Copyright 2026 The gVisor Authors.
//
// Licensed under the Apache License, Version 2.0 (the "License");
// you may not use this file except in compliance with the License.
// You may obtain a copy of the License at
//
//     https://www.apache.org/licenses/LICENSE-2.0
//
// Unless required by applicable law or agreed to in writing, software
// distributed under the License is distributed on an "AS IS" BASIS,
// WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
// See the License for the specific language governing permissions and
// limitations under the License.

package headers

import (
	"bufio"
	"flag"
	"io"
	"os"
	"path"
	"regexp"
	"strconv"
	"strings"
	"testing"

	"github.com/bazelbuild/rules_go/go/runfiles"
)

var manifest = flag.String("manifest", "", "runfiles path of the tracked source manifest")

const (
	apache = `Licensed under the Apache License, Version 2.0 (the "License");
you may not use this file except in compliance with the License.
You may obtain a copy of the License at
http://www.apache.org/licenses/LICENSE-2.0
Unless required by applicable law or agreed to in writing, software
distributed under the License is distributed on an "AS IS" BASIS,
WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
See the License for the specific language governing permissions and
limitations under the License.`

	bsd = `Use of this source code is governed by a BSD-style
license that can be found in the LICENSE file or at
https://developers.google.com/open-source/licenses/bsd.`

	mit = `Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:
The above copyright notice and this permission notice shall be included in
all copies or substantial portions of the Software.
THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN
THE SOFTWARE.`
)

var (
	copyright     = regexp.MustCompile(`(?m)^Copyright (?:[0-9]{4}(?:-[0-9]{4})? )?The [A-Za-z0-9_.-]+(?: [A-Za-z0-9_.-]+)* Authors\.`)
	comment       = regexp.MustCompile(`^\s*(?://+|#+|/\*+|\*+/|\*+|;+)\s*`)
	generated     = regexp.MustCompile(`(?i)DO NOT EDIT|@generated`)
	licenseNotice = regexp.MustCompile(`(?i)copyright|licen[cs]e|SPDX`)
)

func TestLicenseHeaders(t *testing.T) {
	runfile, err := runfiles.Rlocation(*manifest)
	if err != nil {
		t.Fatal(err)
	}
	data, err := os.ReadFile(runfile)
	if err != nil {
		t.Fatal(err)
	}
	names, ok := strings.CutSuffix(string(data), "\x00")
	if !ok || names == "" {
		t.Fatal("expected a nonempty, NUL-terminated source manifest")
	}
	for i, name := range strings.Split(names, "\x00") {
		source, err := runfiles.Rlocation(path.Join(path.Dir(*manifest), "sources", strconv.Itoa(i)))
		if err != nil {
			t.Error(err)
			continue
		}
		header, err := readHeader(source)
		if err != nil {
			t.Error(err)
			continue
		}
		if generated.MatchString(header) || validHeader(name, header) {
			continue
		}
		if licenseNotice.MatchString(header) {
			t.Errorf("%s: invalid license header", name)
		} else {
			t.Errorf("%s: missing license header", name)
		}
	}
}

func readHeader(path string) (string, error) {
	f, err := os.Open(path)
	if err != nil {
		return "", err
	}
	defer f.Close()

	var header strings.Builder
	reader := bufio.NewReader(f)
	for range 40 {
		line, err := reader.ReadString('\n')
		if err != nil && err != io.EOF {
			return "", err
		}
		line = strings.Join(strings.Fields(comment.ReplaceAllString(line, "")), " ")
		if line != "" {
			header.WriteString(strings.Replace(line, "https://www.apache.org", "http://www.apache.org", 1))
			header.WriteByte('\n')
		}
		if err == io.EOF {
			break
		}
	}
	return header.String(), nil
}

func validHeader(name, header string) bool {
	if copyright.MatchString(header) {
		if strings.Contains(header, apache) {
			return true
		}
		if strings.HasPrefix(name, "pkg/hostarch/") ||
			strings.HasPrefix(name, "pkg/safecopy/") ||
			strings.HasPrefix(name, "pkg/sentry/time/") ||
			strings.HasPrefix(name, "pkg/sync/") {
			return strings.Contains(header, bsd)
		}
	}
	return name == "pkg/safecopy/memcpy_amd64.s" &&
		strings.Contains(header, mit) &&
		strings.Contains(header, "Lucent Technologies Inc.") &&
		strings.Contains(header, "Vita Nuova Holdings Limited") &&
		strings.Contains(header, "The Go Authors.")
}
