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

package compressio

import (
	"bytes"
	"compress/flate"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/base64"
	"encoding/binary"
	"errors"
	"fmt"
	"io"
	"math/rand"
	"runtime"
	"slices"
	"strings"
	"testing"
	"time"
)

type harness interface {
	Errorf(format string, v ...any)
	Fatalf(format string, v ...any)
	Logf(format string, v ...any)
}

func initTest(t harness, size int) []byte {
	// Set number of processes to number of CPUs.
	runtime.GOMAXPROCS(runtime.NumCPU())

	// Construct synthetic data. We do this by encoding random data with
	// base64. This gives a high level of entropy, but still quite a bit of
	// structure, to give reasonable compression ratios (~75%).
	var buf bytes.Buffer
	bufW := base64.NewEncoder(base64.RawStdEncoding, &buf)
	bufR := rand.New(rand.NewSource(0))
	if _, err := io.CopyN(bufW, bufR, int64(size)); err != nil {
		t.Fatalf("unable to seed random data: %v", err)
	}
	return buf.Bytes()
}

type testOpts struct {
	Name        string
	Data        []byte
	NewWriter   func(*bytes.Buffer) (io.WriteCloser, error)
	NewReader   func(*bytes.Buffer) (io.Reader, error)
	PreWrite    func()
	PostWrite   func()
	PreRead     func()
	PostRead    func()
	WriteIters  int
	ReadIters   int
	CorruptData bool
}

func doTest(t harness, opts testOpts) {
	// Compress.
	var compressed bytes.Buffer
	compressionStartTime := time.Now()
	if opts.PreWrite != nil {
		opts.PreWrite()
	}
	if opts.WriteIters <= 0 {
		opts.WriteIters = 1
	}
	for i := 0; i < opts.WriteIters; i++ {
		compressed.Reset()
		w, err := opts.NewWriter(&compressed)
		if err != nil {
			t.Errorf("%s: NewWriter got err %v, expected nil", opts.Name, err)
			return
		}
		if _, err := io.Copy(w, bytes.NewBuffer(opts.Data)); err != nil {
			t.Errorf("%s: compress got err %v, expected nil", opts.Name, err)
			return
		}
		if err := w.Close(); err != nil {
			t.Errorf("%s: got err %v, expected nil", opts.Name, err)
			return
		}
	}
	if opts.PostWrite != nil {
		opts.PostWrite()
	}
	compressionTime := time.Since(compressionStartTime)
	compressionRatio := float32(compressed.Len()) / float32(len(opts.Data))

	if compressed.Len() == 0 {
		// Data can't be corrupted if there is no data.
		opts.CorruptData = false
	}

	// Decompress.
	var decompressed bytes.Buffer
	decompressionStartTime := time.Now()
	if opts.PreRead != nil {
		opts.PreRead()
	}
	if opts.ReadIters <= 0 {
		opts.ReadIters = 1
	}
	if opts.CorruptData {
		b := compressed.Bytes()
		b[rand.Intn(len(b))]++
	}
	for i := 0; i < opts.ReadIters; i++ {
		decompressed.Reset()
		r, err := opts.NewReader(bytes.NewBuffer(compressed.Bytes()))
		if err != nil {
			if opts.CorruptData {
				continue
			}
			t.Errorf("%s: NewReader got err %v, expected nil", opts.Name, err)
			return
		}
		if _, err := io.Copy(&decompressed, r); (err != nil) != opts.CorruptData {
			t.Errorf("%s: decompress got err %v unexpectedly", opts.Name, err)
			return
		}
	}
	if opts.PostRead != nil {
		opts.PostRead()
	}
	decompressionTime := time.Since(decompressionStartTime)

	if opts.CorruptData {
		return
	}

	// Verify.
	if decompressed.Len() != len(opts.Data) {
		t.Errorf("%s: got %d bytes, expected %d", opts.Name, decompressed.Len(), len(opts.Data))
	}
	if !bytes.Equal(opts.Data, decompressed.Bytes()) {
		t.Errorf("%s: got mismatch, expected match", opts.Name)
		if len(opts.Data) < 32 { // Don't flood the logs.
			t.Errorf("got %v, expected %v", decompressed.Bytes(), opts.Data)
		}
	}

	t.Logf("%s: compression time %v, ratio %2.2f, decompression time %v",
		opts.Name, compressionTime, compressionRatio, decompressionTime)
}

var hashKey = []byte("01234567890123456789012345678901")

func TestCompress(t *testing.T) {
	var (
		data  = initTest(t, 10*1024*1024)
		data0 = data[:0]
		data1 = data[:1]
		data2 = data[:11]
		data3 = data[:16]
		data4 = data[:]
	)

	for _, data := range [][]byte{data0, data1, data2, data3, data4} {
		for _, blockSize := range []uint32{1, 4, 1024, 4 * 1024, 16 * 1024} {
			// Skip annoying tests; they just take too long.
			if blockSize <= 16 && len(data) > 16 {
				continue
			}

			for _, key := range [][]byte{nil, hashKey} {
				for _, corruptData := range []bool{false, true} {
					if key == nil && corruptData {
						// No need to test corrupt data
						// case when not doing hashing.
						continue
					}
					// Do the compress test.
					doTest(t, testOpts{
						Name: fmt.Sprintf("len(data)=%d, blockSize=%d, key=%s, corruptData=%v", len(data), blockSize, string(key), corruptData),
						Data: data,
						NewWriter: func(b *bytes.Buffer) (io.WriteCloser, error) {
							return NewWriter(b, key, blockSize, flate.BestSpeed)
						},
						NewReader: func(b *bytes.Buffer) (io.Reader, error) {
							return NewReader(io.NopCloser(b), key)
						},
						CorruptData: corruptData,
					})
				}
			}
		}

		// Do the vanilla test.
		doTest(t, testOpts{
			Name: fmt.Sprintf("len(data)=%d, vanilla flate", len(data)),
			Data: data,
			NewWriter: func(b *bytes.Buffer) (io.WriteCloser, error) {
				return flate.NewWriter(b, flate.BestSpeed)
			},
			NewReader: func(b *bytes.Buffer) (io.Reader, error) {
				return flate.NewReader(b), nil
			},
		})
	}
}

func TestReaderOwnsKey(t *testing.T) {
	doTest(t, testOpts{
		Name: "reader owns key",
		Data: bytes.Repeat([]byte{'a'}, 2*bytes.MinRead),
		NewWriter: func(b *bytes.Buffer) (io.WriteCloser, error) {
			return NewWriter(b, hashKey, bytes.MinRead, flate.BestSpeed)
		},
		NewReader: func(b *bytes.Buffer) (io.Reader, error) {
			key := bytes.Clone(hashKey)
			r, err := NewReader(io.NopCloser(b), key)
			// Lazy worker HMACs must use the same key as the stream header,
			// even if the caller reuses the constructor's key buffer.
			clear(key)
			return r, err
		},
	})
}

func TestReadErrorReleasesBuffer(t *testing.T) {
	for _, key := range [][]byte{nil, hashKey} {
		t.Run(fmt.Sprintf("hash=%t", key != nil), func(t *testing.T) {
			var compressed bytes.Buffer
			w, err := NewWriter(&compressed, key, bytes.MinRead, flate.BestSpeed)
			if err != nil {
				t.Fatal(err)
			}
			data := bytes.Repeat([]byte{'a'}, 2*bytes.MinRead)
			if _, err := w.Write(data); err != nil {
				t.Fatal(err)
			}
			if err := w.Close(); err != nil {
				t.Fatal(err)
			}
			// The first chunk can be decoding directly into data when reading
			// the second chunk's body (or hash) fails.
			compressed.Truncate(compressed.Len() - 1)
			r, err := NewReader(io.NopCloser(&compressed), key)
			if err != nil {
				t.Fatal(err)
			}
			t.Cleanup(func() {
				r.mu.Lock()
				defer r.mu.Unlock()
				r.stop()
			})
			if n, err := r.Read(data); n != 0 || err != io.ErrUnexpectedEOF {
				t.Fatalf("Read: got (%d, %v), want (0, %v)", n, err, io.ErrUnexpectedEOF)
			}
			// A Reader must release the caller's buffer even on error. Do not
			// synchronize with workers before reusing it: that hides the race.
			// Use instrumented byte accesses; clear is not race-instrumented.
			for i := range data {
				data[i]++
			}
			if n, err := r.Read(data); n != 0 || err != io.ErrUnexpectedEOF {
				t.Fatalf("Read after error: got (%d, %v), want (0, %v)", n, err, io.ErrUnexpectedEOF)
			}
			var wantVerify error
			if len(key) != 0 {
				wantVerify = io.ErrUnexpectedEOF
			}
			if err := r.Verify(); err != wantVerify {
				t.Errorf("Verify after error: got %v, want %v", err, wantVerify)
			}
		})
	}
}

// TestCompressedVerifyRejectsTruncatedHeader checks that Verify distinguishes
// a partial chunk header from a clean end to an otherwise valid empty stream.
func TestCompressedVerifyRejectsTruncatedHeader(t *testing.T) {
	var compressed bytes.Buffer
	w, err := NewWriter(&compressed, hashKey, bytes.MinRead, flate.BestSpeed)
	if err != nil {
		t.Fatal(err)
	}
	if err := w.Close(); err != nil {
		t.Fatal(err)
	}
	for headerBytes := 1; headerBytes < 4; headerBytes++ {
		t.Run(fmt.Sprintf("header-bytes=%d", headerBytes), func(t *testing.T) {
			stream := append(bytes.Clone(compressed.Bytes()), make([]byte, headerBytes)...)
			r, err := NewReader(io.NopCloser(bytes.NewReader(stream)), hashKey)
			if err != nil {
				t.Fatal(err)
			}
			if err := r.Verify(); err != io.ErrUnexpectedEOF {
				t.Fatalf("Verify: got %v, want %v", err, io.ErrUnexpectedEOF)
			}
			var buf [1]byte
			if n, err := r.Read(buf[:]); n != 0 || err != io.ErrUnexpectedEOF {
				t.Errorf("Read after Verify error: got (%d, %v), want (0, %v)", n, err, io.ErrUnexpectedEOF)
			}
		})
	}
}

type failingWriteCloser struct {
	err      error
	closeErr error
	writes   int
	closes   int
}

func (w *failingWriteCloser) Write(p []byte) (int, error) {
	w.writes++
	if w.writes == 1 {
		return len(p), nil // Accept the stream header.
	}
	return 0, w.err
}

func (w *failingWriteCloser) Close() error {
	w.closes++
	return w.closeErr
}

func TestWriteErrorReleasesBuffer(t *testing.T) {
	out := &failingWriteCloser{
		err:      errors.New("write failed"),
		closeErr: errors.New("close failed"),
	}
	w, err := NewWriter(out, nil, bytes.MinRead, flate.BestSpeed)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		w.mu.Lock()
		defer w.mu.Unlock()
		w.stop()
	})
	data := bytes.Repeat([]byte{'a'}, 2*bytes.MinRead)
	if _, err := w.Write(data); err != out.err {
		t.Fatalf("Write: got %v, want %v", err, out.err)
	}
	// As with Read, an error must not leave workers using the caller's slice.
	// Use instrumented byte accesses; clear is not race-instrumented.
	for i := range data {
		data[i]++
	}
	if n, err := w.Write(nil); n != 0 || err != out.err {
		t.Errorf("Write after error: got (%d, %v), want (0, %v)", n, err, out.err)
	}
	if err := w.Close(); err != out.err {
		t.Errorf("Close: got %v, want original write error %v", err, out.err)
	}
	if out.closes != 1 {
		t.Errorf("underlying Close called %d times, want 1", out.closes)
	}
}

func TestCloseErrorClosesWriter(t *testing.T) {
	for _, data := range [][]byte{nil, {'a'}} {
		t.Run(fmt.Sprintf("buffered=%t", len(data) != 0), func(t *testing.T) {
			out := &failingWriteCloser{
				err:      errors.New("write failed"),
				closeErr: errors.New("close failed"),
			}
			w, err := NewWriter(out, nil, bytes.MinRead, flate.BestSpeed)
			if err != nil {
				t.Fatal(err)
			}
			// A partial chunk is buffered, so the first flush is in Close.
			if _, err := w.Write(data); err != nil {
				t.Fatal(err)
			}
			want := out.closeErr
			if len(data) != 0 {
				want = out.err
			}
			if err := w.Close(); err != want {
				t.Errorf("Close: got %v, want %v", err, want)
			}
			if out.closes != 1 {
				t.Errorf("underlying Close called %d times, want 1", out.closes)
			}
		})
	}
}

// TestReadSizes reads streams with reads of many sizes. Some reads end a
// little after a chunk that Read decodes directly into the buffer. Read must
// put all of the chunk in the buffer, however little space is left after it.
// The flate decoder gives its output in steps of its 32 KiB window, so for the
// chunk sizes above 32 KiB it gives the last bytes of a chunk in a separate
// step. Chunk sizes below bytes.MinRead check small inline chunks in Writer
// and Reader.
func TestReadSizes(t *testing.T) {
	for _, chunkSize := range []int{1, 100, 511, 32<<10 + 1, 32<<10 + 200, 64<<10 + 511, 1 << 20} {
		size := 3*chunkSize + chunkSize/2 + 5000
		data := initTest(t, size)[:size]
		for _, key := range [][]byte{nil, hashKey} {
			var compressed bytes.Buffer
			w, err := NewWriter(&compressed, key, uint32(chunkSize), flate.BestSpeed)
			if err != nil {
				t.Fatal(err)
			}
			if _, err := w.Write(data); err != nil {
				t.Fatal(err)
			}
			if err := w.Close(); err != nil {
				t.Fatal(err)
			}
			for _, chunks := range []int{1, 2} {
				for _, extra := range []int{0, 1, 255, 511, 512, 4096} {
					t.Run(fmt.Sprintf("chunk=%d/hash=%t/chunks=%d/extra=%d", chunkSize, key != nil, chunks, extra), func(t *testing.T) {
						r, err := NewReader(io.NopCloser(bytes.NewReader(compressed.Bytes())), key)
						if err != nil {
							t.Fatal(err)
						}
						defer r.Close()
						got := make([]byte, chunks*chunkSize+extra)
						if _, err := io.ReadFull(r, got); err != nil {
							t.Fatalf("ReadFull: %v", err)
						}
						rest, err := io.ReadAll(r)
						if err != nil {
							t.Fatalf("ReadAll: %v", err)
						}
						if got = append(got, rest...); !bytes.Equal(got, data) {
							t.Fatalf("got %d bytes that differ from the %d bytes of data", len(got), len(data))
						}
						if err := r.Verify(); err != nil {
							t.Errorf("Verify: %v", err)
						}
					})
				}
			}
		}
	}
}

// deflate gives data as one complete flate stream.
func deflate(t *testing.T, data []byte) []byte {
	var c bytes.Buffer
	fw, err := flate.NewWriter(&c, flate.BestSpeed)
	if err != nil {
		t.Fatal(err)
	}
	if _, err := fw.Write(data); err != nil {
		t.Fatal(err)
	}
	if err := fw.Close(); err != nil {
		t.Fatal(err)
	}
	return c.Bytes()
}

// rawStream gives a stream with the given chunk size and compressed chunks.
// If key is not empty, the stream has valid hashes.
func rawStream(chunkSize uint32, key []byte, chunks ...[]byte) []byte {
	out := binary.BigEndian.AppendUint32(nil, chunkSize)
	var lastSum []byte
	if len(key) != 0 {
		h := hmac.New(sha256.New, key)
		h.Write(out)
		lastSum = h.Sum(nil)
		out = append(out, lastSum...)
	}
	for _, c := range chunks {
		size := binary.BigEndian.AppendUint32(nil, uint32(len(c)))
		out = append(out, size...)
		out = append(out, c...)
		if len(key) != 0 {
			h := hmac.New(sha256.New, key)
			h.Write(c)
			h.Write(size)
			h.Write(lastSum)
			lastSum = h.Sum(nil)
			out = append(out, lastSum...)
		}
	}
	return out
}

// readAll reads r with reads of the given sizes; the last size repeats. It
// gives the data, the buffers, and the error that stopped the reads. It
// checks that a failed Read gives no data and that the next Read gives the
// same error. It overwrites each buffer with 0xee after its Read.
func readAll(t *testing.T, r io.Reader, sizes []int) ([]byte, [][]byte, error) {
	var (
		data []byte
		bufs [][]byte
	)
	for i := 0; ; i++ {
		buf := make([]byte, sizes[min(i, len(sizes)-1)])
		n, err := r.Read(buf)
		data = append(data, buf[:n]...)
		// Writes by a worker after Read returns are races.
		for j := range buf {
			buf[j] = 0xee
		}
		bufs = append(bufs, buf)
		if err == nil {
			continue
		}
		if err != io.EOF {
			if n != 0 {
				t.Errorf("Read: got (%d, %v), want (0, %v)", n, err, err)
			}
			if n, err2 := r.Read(buf[:1]); n != 0 || err2 != err {
				t.Errorf("Read after error: got (%d, %v), want (0, %v)", n, err2, err)
			}
		}
		return data, bufs, err
	}
}

// checkBufs checks that bufs still have the values that readAll left in
// them, after other readers have used the buffers in bufPool.
func checkBufs(t *testing.T, bufs [][]byte) {
	var compressed bytes.Buffer
	w, err := NewWriter(&compressed, nil, 4096, flate.BestSpeed)
	if err != nil {
		t.Fatal(err)
	}
	if _, err := w.Write(bytes.Repeat([]byte{'z'}, 8*4096)); err != nil {
		t.Fatal(err)
	}
	if err := w.Close(); err != nil {
		t.Fatal(err)
	}
	r, err := NewReader(io.NopCloser(&compressed), nil)
	if err != nil {
		t.Fatal(err)
	}
	if _, err := io.CopyBuffer(io.Discard, r, make([]byte, 100)); err != nil {
		t.Fatal(err)
	}
	for _, buf := range bufs {
		if i := slices.IndexFunc(buf, func(c byte) bool { return c != 0xee }); i >= 0 {
			t.Fatalf("buffer of a previous Read changed at byte %d", i)
		}
	}
}

// TestReadRejectsInvalidChunks checks that Read fails on a chunk that is not
// valid, gives only data before that chunk, and does not put a buffer of the
// caller into bufPool. The reads decode chunks directly into the buffer, copy
// from buffered chunks, or leave chunks in the workers for the next Read.
func TestReadRejectsInvalidChunks(t *testing.T) {
	const chunkSize = 4096
	full := func(b byte) []byte { return bytes.Repeat([]byte{b}, chunkSize) }
	a, b := full('a'), full('b')
	ca, cb := deflate(t, a), deflate(t, b)
	ab := append(slices.Clone(a), b...)
	cc := deflate(t, []byte("c"))
	// Flush, unlike Close, does not end the flate stream.
	var truncated bytes.Buffer
	fw, err := flate.NewWriter(&truncated, flate.BestSpeed)
	if err != nil {
		t.Fatal(err)
	}
	if _, err := fw.Write(full('c')); err != nil {
		t.Fatal(err)
	}
	if err := fw.Flush(); err != nil {
		t.Fatal(err)
	}
	for _, tc := range []struct {
		name   string
		chunks [][]byte
		// want has the data that Read can give before the error.
		want []byte
		err  error
	}{
		{"short", [][]byte{ca, deflate(t, b[:1]), ca, ca, ca, ca}, append(slices.Clone(a), 'b'), errChunkSize},
		{"short by one", [][]byte{ca, deflate(t, b[:chunkSize-1]), ca, ca, ca, ca}, ab[:2*chunkSize-1], errChunkSize},
		{"empty", [][]byte{ca, deflate(t, nil), ca, ca, ca, ca}, a, errChunkSize},
		{"oversized", [][]byte{ca, cb, deflate(t, append(full('c'), 'c')), deflate(t, []byte{'d'})}, ab, errChunkSize},
		{"bomb", [][]byte{ca, cb, deflate(t, make([]byte, 16<<20))}, ab, errChunkSize},
		{"compressed too long", [][]byte{ca, cb, make([]byte, maxCompressedLen(chunkSize)+1)}, ab, errChunkSize},
		// The length check accepts this chunk.
		{"compressed longest", [][]byte{ca, cb, append(slices.Clone(cc), make([]byte, int(maxCompressedLen(chunkSize))-len(cc))...)}, ab, ErrTrailingData},
		{"trailing data", [][]byte{ca, cb, append(slices.Clone(cc), "trailing"...)}, ab, ErrTrailingData},
		{"truncated", [][]byte{ca, cb, truncated.Bytes()}, ab, io.ErrUnexpectedEOF},
	} {
		for _, key := range [][]byte{nil, hashKey} {
			stream := rawStream(chunkSize, key, tc.chunks...)
			for _, sizes := range [][]int{{3 * chunkSize}, {100}, {1, 3 * chunkSize}} {
				t.Run(fmt.Sprintf("%s/hash=%t/reads=%v", tc.name, key != nil, sizes), func(t *testing.T) {
					r, err := NewReader(io.NopCloser(bytes.NewReader(stream)), key)
					if err != nil {
						t.Fatal(err)
					}
					defer r.Close()
					got, bufs, err := readAll(t, r, sizes)
					if err != tc.err {
						t.Errorf("got error %v, want %v", err, tc.err)
					}
					if !bytes.HasPrefix(tc.want, got) {
						t.Errorf("got %d bytes that are not a prefix of the data", len(got))
					}
					checkBufs(t, bufs)
				})
			}
		}
	}
}

// TestChunkSizeLimits checks the range of chunk sizes that NewReader and
// NewWriter accept.
func TestChunkSizeLimits(t *testing.T) {
	for _, chunkSize := range []uint32{0, maxFlateChunkSize + 1} {
		if _, err := NewWriter(io.Discard, nil, chunkSize, flate.BestSpeed); err != errChunkSize {
			t.Errorf("NewWriter(chunkSize=%d): got error %v, want %v", chunkSize, err, errChunkSize)
		}
		stream := binary.BigEndian.AppendUint32(nil, chunkSize)
		if _, err := NewReader(io.NopCloser(bytes.NewReader(stream)), nil); err != errChunkSize {
			t.Errorf("NewReader(chunkSize=%d): got error %v, want %v", chunkSize, err, errChunkSize)
		}
	}
	var compressed bytes.Buffer
	w, err := NewWriter(&compressed, nil, maxFlateChunkSize, flate.BestSpeed)
	if err != nil {
		t.Fatalf("NewWriter(chunkSize=%d): %v", maxFlateChunkSize, err)
	}
	if err := w.Close(); err != nil {
		t.Fatal(err)
	}
	if _, err := NewReader(io.NopCloser(&compressed), nil); err != nil {
		t.Errorf("NewReader(chunkSize=%d): %v", maxFlateChunkSize, err)
	}
}

// TestCompressedLenBound checks that, at each compression level, Writer keeps
// chunks of data that does not compress within maxCompressedLen. Such data
// makes compress/flate write stored blocks or nearly 8 bits for each byte, so
// the test does not reach the worst case of the bound.
func TestCompressedLenBound(t *testing.T) {
	rng := rand.New(rand.NewSource(0))
	for _, chunkSize := range []int{1, 100, 64 << 10, 1 << 20} {
		random := make([]byte, 2*chunkSize+chunkSize/2)
		if _, err := rng.Read(random); err != nil {
			t.Fatal(err)
		}
		// Bytes 144 to 255 have the longest fixed Huffman codes.
		high := make([]byte, len(random))
		for i, b := range random {
			high[i] = 144 + b%112
		}
		for level := flate.HuffmanOnly; level <= flate.BestCompression; level++ {
			for name, data := range map[string][]byte{"random": random, "high": high} {
				var compressed bytes.Buffer
				w, err := NewWriter(&compressed, nil, uint32(chunkSize), level)
				if err != nil {
					t.Fatal(err)
				}
				if _, err := w.Write(data); err != nil {
					t.Fatal(err)
				}
				if err := w.Close(); err != nil {
					t.Fatal(err)
				}
				stream := compressed.Bytes()[4:]
				for len(stream) > 0 {
					l := binary.BigEndian.Uint32(stream)
					if l > maxCompressedLen(uint32(chunkSize)) {
						t.Errorf("chunk=%d/level=%d/%s: got a compressed chunk of %d bytes, want at most %d", chunkSize, level, name, l, maxCompressedLen(uint32(chunkSize)))
					}
					stream = stream[4+l:]
				}
			}
		}
	}
}

// FuzzRead compares Read on random streams with a simple decoder. The seed
// selects the stream and the sizes of the reads. Some chunks are short,
// empty, oversized, have trailing data, or have a flate stream that is
// truncated or corrupt. Read must give the data of a valid stream, and only a
// prefix of the valid data and an error for other streams. Read must not
// write to the buffer past its length.
func FuzzRead(f *testing.F) {
	for seed := range int64(200) {
		f.Add(seed)
	}
	f.Fuzz(func(t *testing.T, seed int64) {
		rng := rand.New(rand.NewSource(seed))
		chunkSize := []int{1, 7, 511, 512, 4096, 32<<10 + 100}[rng.Intn(6)]
		var (
			chunks [][]byte
			want   []byte
			valid  = true
		)
		n := rng.Intn(8)
		for i := range n {
			size := chunkSize
			switch rng.Intn(12) {
			case 0:
				size = rng.Intn(chunkSize)
			case 1:
				size = chunkSize + 1 + rng.Intn(4*chunkSize)
			}
			data := bytes.Repeat([]byte{byte(i)}, size)
			if rng.Intn(2) == 0 {
				if _, err := rng.Read(data); err != nil {
					t.Fatal(err)
				}
			}
			var c bytes.Buffer
			fw, err := flate.NewWriter(&c, rng.Intn(10))
			if err != nil {
				t.Fatal(err)
			}
			if _, err := fw.Write(data); err != nil {
				t.Fatal(err)
			}
			end := fw.Close
			if rng.Intn(20) == 0 {
				// Flush, unlike Close, does not end the flate stream.
				end = fw.Flush
			}
			if err := end(); err != nil {
				t.Fatal(err)
			}
			comp := c.Bytes()
			switch rng.Intn(30) {
			case 0:
				comp = append(comp, 0)
			case 1:
				comp = comp[:rng.Intn(len(comp))]
			case 2:
				comp[rng.Intn(len(comp))] ^= 1 << rng.Intn(8)
			}
			chunks = append(chunks, comp)

			// Decode the chunk as Read must.
			if !valid {
				continue
			}
			cr := bytes.NewReader(comp)
			d, err := io.ReadAll(io.LimitReader(flate.NewReader(cr), int64(chunkSize)+1))
			if err != nil || len(d) > chunkSize || cr.Len() != 0 {
				valid = false
				continue
			}
			want = append(want, d...)
			// Only the last chunk can be short.
			valid = len(d) == chunkSize || i == n-1
		}
		var key []byte
		if rng.Intn(2) == 0 {
			key = hashKey
		}
		stream := rawStream(uint32(chunkSize), key, chunks...)
		if len(stream) > 4 && rng.Intn(20) == 0 {
			// Cut the stream in the header or in a chunk, not
			// between chunks. Read must give a prefix of want.
			cut := 4 + rng.Intn(len(stream)-4)
			sumSize := 0
			if key != nil {
				sumSize = sha256.Size
			}
			end := 4 + sumSize
			for _, c := range chunks {
				if cut == end {
					break
				}
				end += 4 + len(c) + sumSize
			}
			if cut == end {
				cut--
			}
			stream = stream[:cut]
			valid = false
		}

		r, err := NewReader(io.NopCloser(bytes.NewReader(stream)), key)
		if err != nil {
			if valid {
				t.Fatal(err)
			}
			return
		}
		defer r.Close()
		var got []byte
		for {
			size := []int{1, chunkSize, chunkSize + 1, 3*chunkSize - 1, rng.Intn(5*chunkSize + 2), rng.Intn(5000)}[rng.Intn(6)]
			buf := make([]byte, size, size+rng.Intn(3*chunkSize))
			tail := buf[size:cap(buf)]
			for i := range tail {
				tail[i] = 0xee
			}
			n, err := r.Read(buf)
			if i := slices.IndexFunc(tail, func(c byte) bool { return c != 0xee }); i >= 0 {
				t.Fatalf("Read wrote byte %d past the length of the buffer", i)
			}
			got = append(got, buf[:n]...)
			// Writes by a worker after Read returns are races.
			for i := range buf {
				buf[i] = 0
			}
			if err == nil {
				continue
			}
			if valid && err != io.EOF {
				t.Fatalf("got error %v on a valid stream", err)
			}
			if !valid && (err == io.EOF || n != 0) {
				t.Fatalf("got (%d, %v) on an invalid stream, want an error and no data", n, err)
			}
			break
		}
		if valid && !bytes.Equal(got, want) {
			t.Fatalf("got %d bytes that differ from the %d bytes of data", len(got), len(want))
		}
		if !valid && !bytes.HasPrefix(want, got) {
			t.Fatalf("got %d bytes that are not a prefix of the %d bytes of data", len(got), len(want))
		}
		if err := r.Verify(); valid && err != nil {
			t.Errorf("Verify: %v", err)
		}
	})
}

const (
	benchDataSize = 600 * 1024 * 1024
)

func benchmark(b *testing.B, compression bool, write bool, hash bool, blockSize uint32) {
	b.StopTimer()
	b.SetBytes(benchDataSize)
	data := initTest(b, benchDataSize)
	key := hashKey
	if !hash {
		key = nil
	}
	opts := testOpts{
		Name: fmt.Sprintf("compression=%t, write=%t, hash=%t, len(data)=%d, blockSize=%d", compression, write, hash, len(data), blockSize),
		Data: data,
	}
	if compression {
		opts.NewWriter = func(b *bytes.Buffer) (io.WriteCloser, error) {
			return NewWriter(b, key, blockSize, flate.BestSpeed)
		}
		opts.NewReader = func(b *bytes.Buffer) (io.Reader, error) {
			return NewReader(io.NopCloser(b), key)
		}
	} else {
		opts.NewWriter = func(b *bytes.Buffer) (io.WriteCloser, error) {
			return NewSimpleWriter(b, key, blockSize), nil
		}
		opts.NewReader = func(b *bytes.Buffer) (io.Reader, error) {
			return NewSimpleReader(io.NopCloser(b), key), nil
		}
	}
	if write {
		opts.PreWrite = b.StartTimer
		opts.PostWrite = b.StopTimer
		opts.WriteIters = b.N
	} else {
		opts.PreRead = b.StartTimer
		opts.PostRead = b.StopTimer
		opts.ReadIters = b.N
	}
	doTest(b, opts)
}

func benchmarkName(compression bool, write bool, hash bool, blockSize uint32) string {
	var sb strings.Builder
	if compression {
		sb.WriteString("Compress")
	} else {
		sb.WriteString("NoCompress")
	}
	if write {
		sb.WriteString("Write")
	} else {
		sb.WriteString("Read")
	}
	if hash {
		sb.WriteString("Hash")
	} else {
		sb.WriteString("NoHash")
	}
	fmt.Fprintf(&sb, "%dKbBlock", blockSize/1024)
	return sb.String()
}

// BenchmarkReadFull reads a stream with io.ReadFull into a buffer of fixed
// size.
func BenchmarkReadFull(b *testing.B) {
	const (
		chunkSize = 1 << 20
		size      = 64 << 20
	)
	data := initTest(b, size)[:size]
	for _, key := range [][]byte{nil, hashKey} {
		var compressed bytes.Buffer
		w, err := NewWriter(&compressed, key, chunkSize, flate.BestSpeed)
		if err != nil {
			b.Fatal(err)
		}
		if _, err := w.Write(data); err != nil {
			b.Fatal(err)
		}
		if err := w.Close(); err != nil {
			b.Fatal(err)
		}
		for _, readSize := range []int{64 << 10, 4 << 20} {
			b.Run(fmt.Sprintf("hash=%t/read=%d", key != nil, readSize), func(b *testing.B) {
				buf := make([]byte, readSize)
				b.SetBytes(size)
				for b.Loop() {
					r, err := NewReader(io.NopCloser(bytes.NewReader(compressed.Bytes())), key)
					if err != nil {
						b.Fatal(err)
					}
					for {
						if _, err := io.ReadFull(r, buf); err == io.EOF {
							break
						} else if err != nil {
							b.Fatal(err)
						}
					}
					r.Close()
				}
			})
		}
	}
}

func BenchmarkLargeIO(b *testing.B) {
	for _, compress := range []bool{false, true} {
		for _, blockSize := range []uint32{64 * 1024, 1024 * 1024, maxFlateChunkSize} {
			for _, hash := range []bool{false, true} {
				for _, write := range []bool{false, true} {
					b.Run(benchmarkName(compress, write, hash, blockSize), func(b *testing.B) {
						benchmark(b, compress, write, hash, blockSize)
					})
				}
			}
		}
	}
}
