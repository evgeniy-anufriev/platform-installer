package executionnode

import (
	"context"
	"fmt"
	"strings"
	"testing"
)

func TestPreparationOutputAcceptsOnlyMonotonicMarkers(t *testing.T) {
	var got []string
	ctx := WithPreparationProgress(context.Background(), func(phase string, n int) {
		got = append(got, fmt.Sprintf("%s:%d", phase, n))
	})
	output := &preparationOutput{ctx: ctx, last: -1}
	for _, line := range []string{"PI_ACTIVATE\nPI_VERIFY=0\nPI_VER", "IFY=42\nPI_VERIFY=30\n",
		"PI_VERIFY=101\nPI_VERIFY=53junk\nPI_VERIFY=100\nPI_ACTIVATE\n"} {
		_, _ = output.Write([]byte(line))
	}
	if strings.Join(got, ",") != "VERIFY:0,VERIFY:42,VERIFY:100,ACTIVATE:100" {
		t.Fatal(got)
	}
}
