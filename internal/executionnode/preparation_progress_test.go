package executionnode

import (
	"context"
	"fmt"
	"strings"
	"testing"
	"time"
)

func TestArchiveSamplesAreSeparateFromActivation(t *testing.T) {
	ctx := WithPreparationProgress(context.Background(), func(string, int) {
		t.Fatal("archive observer must not report activation")
	})
	var got []int64
	ctx = context.WithValue(ctx, archiveSampleKey{}, func(n int64) { got = append(got, n) })
	output := &preparationOutput{ctx: ctx, last: -1}
	for _, line := range []string{"PI_VERIFY=100\nPI_ACTIVATE\nPI_BY", "TES=10737418240\nPI_BYTES=-1\nPI_BYTES=1x\n"} {
		_, _ = output.Write([]byte(line))
	}
	if len(got) != 1 || got[0] != 10737418240 {
		t.Fatalf("unexpected samples %v", got)
	}
}

func TestShortUploadNeedsNoExtraSSH(t *testing.T) {
	runner := &recordingRunner{}
	tr := OpenSSHTransport{Identity: fixedIdentity{}, Runner: runner}
	var starts int
	ctx := WithArchiveProgress(context.Background(), func(n, total int64, elapsed time.Duration) {
		if n == 0 && total == 1024 && elapsed == 0 {
			starts++
		}
	})
	stop := tr.observeArchive(ctx, testNode(), "/tmp/test/offline-images.tar.gz", 1024)
	stop()
	if starts != 1 || len(runner.calls) != 0 {
		t.Fatalf("starts=%d extra calls=%d", starts, len(runner.calls))
	}
}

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
