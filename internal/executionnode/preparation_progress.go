package executionnode

import (
	"context"
	"strconv"
	"strings"
	"time"
)

type preparationProgressKey struct{}

type archiveProgressKey struct{}
type archiveSampleKey struct{}

// WithArchiveProgress reports bytes observed on the node during a packed upload.
func WithArchiveProgress(ctx context.Context, emit func(received, total int64, elapsed time.Duration)) context.Context {
	return context.WithValue(ctx, archiveProgressKey{}, emit)
}

// Use one read-only SSH connection for long transfers. SCP alone determines
// success. Failure to observe the file must never interrupt the upload.
func (t OpenSSHTransport) observeArchive(ctx context.Context, node Node, remote string, size int64) func() {
	emit, _ := ctx.Value(archiveProgressKey{}).(func(int64, int64, time.Duration))
	if emit == nil || size <= 0 {
		return func() {}
	}
	start := time.Now()
	emit(0, size, 0)
	watch, cancel := context.WithCancel(ctx)
	done := make(chan struct{})
	go func() {
		defer close(done)
		select {
		case <-watch.Done():
			return
		case <-time.After(2 * time.Second):
		}
		var last int64
		samples := context.WithValue(watch, archiveSampleKey{}, func(n int64) {
			if n >= last && n <= size && watch.Err() == nil {
				last = n
				emit(n, size, time.Since(start))
			}
		})
		const script = `set -eu
while [ -d "${1%/*}" ]; do
  bytes=0
  if [ -f "$1" ] && [ ! -L "$1" ]; then bytes=$(stat -c %s -- "$1"); fi
  printf 'PI_BYTES=%s\n' "$bytes"
  [ "$bytes" -lt "$2" ] || break
  sleep 1
done
`
		_, _ = t.sshBounded(samples, node, "sh", []string{"-s", "--", shellLiteral(remote), strconv.FormatInt(size, 10)}, []byte(script), 256<<10)
	}()
	return func() { cancel(); <-done }
}

// WithPreparationProgress scopes delivery events to one confirmed operation.
func WithPreparationProgress(ctx context.Context, emit func(string, int)) context.Context {
	return context.WithValue(ctx, preparationProgressKey{}, emit)
}

func reportPreparation(ctx context.Context, phase string, percent int) {
	if emit, ok := ctx.Value(preparationProgressKey{}).(func(string, int)); ok && ctx.Err() == nil {
		emit(phase, percent)
	}
}

// Decode only the fixed, bounded progress markers from the activation command.
// The command's exit status remains the sole authority for success.
type preparationOutput struct {
	ctx  context.Context
	line []byte
	last int
}

func (p *preparationOutput) Write(data []byte) (int, error) {
	for _, b := range data {
		if b != '\n' {
			if len(p.line) < 32 {
				p.line = append(p.line, b)
			}
			continue
		}
		line := string(p.line)
		p.line = p.line[:0]
		if sample, ok := p.ctx.Value(archiveSampleKey{}).(func(int64)); ok {
			if value, found := strings.CutPrefix(line, "PI_BYTES="); found {
				if n, err := strconv.ParseInt(value, 10, 64); err == nil && n >= 0 && strconv.FormatInt(n, 10) == value {
					sample(n)
				}
			}
		} else if value, ok := strings.CutPrefix(line, "PI_VERIFY="); ok {
			n, err := strconv.Atoi(value)
			if err == nil && n > p.last && n <= 100 && strconv.Itoa(n) == value {
				p.last = n
				reportPreparation(p.ctx, "VERIFY", n)
			}
		} else if line == "PI_ACTIVATE" && p.last == 100 {
			reportPreparation(p.ctx, "ACTIVATE", 100)
		}
	}
	return len(data), nil
}
