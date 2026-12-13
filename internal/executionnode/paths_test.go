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

func TestMissingExecutionPathsAreCreatedOnlyDuringPreparation(t *testing.T) {
	runner := &recordingRunner{}
	tr := OpenSSHTransport{Identity: fixedIdentity{}, Runner: runner, Paths: appconfig.ExecutionNodePaths{
		TemporaryRoot: "/volume/storage/work/tmp", DataRoot: "/volume/data/platform-installer",
	}}
	if _, err := tr.InspectExecutionNode(context.Background(), testNode()); err != nil {
		t.Fatal(err)
	}
	probe := runner.calls[0].input
	for _, mutation := range []string{"mkdir", "chown", "chmod", "install -d"} {
		if strings.Contains(probe, mutation) {
			t.Fatalf("inspection attempted %s", mutation)
		}
	}
	for _, check := range []string{`[ ! -L "$dir" ]`, `if [ -e "$dir" ]; then`, `while [ ! -d "$space_dir" ]`, `df -Pk "$space_dir"`} {
		if !strings.Contains(probe, check) {
			t.Fatalf("missing inspection guard %q", check)
		}
	}
	setup := tr.workspaceSetup()
	for _, parent := range []string{"/volume/storage/work", "/volume/data"} {
		if !strings.Contains(setup, "ensure_parents "+shellLiteral(parent)) {
			t.Fatalf("missing parent setup for %s", parent)
		}
	}
	if !strings.Contains(setup, `if [ ! -e "$parent" ]; then
      sudo -n mkdir -m 0755 -- "$parent"
      sudo -n chown -h -- "$uid:0" "$parent"`) {
		t.Fatal("only newly created parents should be assigned to the SSH user")
	}
}

func TestConfiguredPathOwnersAreIndependentOfRuntimeOwnership(t *testing.T) {
	tr := OpenSSHTransport{Paths: appconfig.ExecutionNodePaths{TemporaryRoot: "/tmp", DataRoot: "/data/platform-installer"}}
	checks := tr.pathChecks()
	if strings.Contains(checks, "stat -c %u") || !strings.Contains(checks, "stat -c %a /tmp") ||
		!strings.Contains(checks, "0$mode & 022") || !strings.Contains(checks, "! -L") {
		t.Fatal("configured paths must check permissions and links independently of UID")
	}
	for _, script := range []string{tr.workspaceSetup(), tr.fixedPaths(prepareBundleStageScript), tr.fixedPaths(runtimePreparationCommon)} {
		if strings.Contains(script, "stat -c %u /tmp") || strings.Contains(script, "stat -c %u /data") {
			t.Fatal("configured path owner checked during preparation")
		}
	}
	if !strings.Contains(runtimePreparationCommon, `[ "$directory" != "${root%/runtime}" ]`) ||
		!strings.Contains(runtimePreparationCommon, `stat -c %u "$directory"`) {
		t.Fatal("only the configured root is exempt from runtime directory ownership checks")
	}
}
