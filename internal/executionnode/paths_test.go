package executionnode

import (
	"context"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"platform-installer/internal/appconfig"
	"platform-installer/internal/executionbundle"
)

func TestCustomExecutionPaths(t *testing.T) {
	runner := &recordingRunner{}
	tr := OpenSSHTransport{Identity: fixedIdentity{}, Runner: runner, Paths: appconfig.ExecutionNodePaths{TemporaryRoot: "/volume/tmp", DataRoot: "/volume/installer"}}
	ctx := context.Background()
	bundle := executionbundle.ManifestInfo{Root: t.TempDir()}
	if err := os.WriteFile(filepath.Join(bundle.Root, "manifest.yaml"), []byte("fixture"), 0600); err != nil {
		t.Fatal(err)
	}
	stage, fast, err := tr.StageBundle(ctx, testNode(), bundle)
	if err != nil || fast || !strings.HasPrefix(stage, "/volume/tmp/platform-installer-bootstrap-") {
		t.Fatalf("stage %q fast %v: %v", stage, fast, err)
	}
	if (OpenSSHTransport{}).validBundleStage(stage) || tr.validBundleStage(stage+"/..") {
		t.Fatal("invalid stage accepted")
	}
	if err := tr.DiscardStagedRuntime(ctx, testNode(), stage); err != nil {
		t.Fatal(err)
	}
	for _, call := range runner.calls {
		if call.name == "ssh" && (!strings.Contains(call.input, "/volume/tmp/") || strings.Contains(call.input, "/var/tmp")) {
			t.Fatal("wrong temporary directory", call.input)
		}
	}
	boot, activate := tr.runtimePreparationScripts(bundle)
	for _, script := range []string{boot, activate, tr.workspaceSetup(), tr.fixedPaths(runtimeCandidateCleanupScript), tr.fixedPaths(runtimeProtocolLauncher)} {
		if strings.Contains(script, "/var/tmp") || strings.Contains(script, "/var/lib/platform-installer") || !strings.Contains(script, "/volume/installer") {
			t.Fatal("incorrect execution directory")
		}
	}
}
