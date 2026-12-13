package executionnode

import (
	"context"
	"strconv"
	"strings"
)

type preparationProgressKey struct{}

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
		if value, ok := strings.CutPrefix(line, "PI_VERIFY="); ok {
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
