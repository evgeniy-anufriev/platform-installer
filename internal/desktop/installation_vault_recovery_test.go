package desktop

import (
	"bytes"
	"context"
	"encoding/json"
	"os"
	"strings"
	"testing"
	"time"

	"platform-installer/internal/executionnode"
	"platform-installer/internal/runtimesecret"
	"platform-installer/internal/secretfiles"
)

func TestVaultRecoveryRestoresLocalValuesWithOriginalPassword(t *testing.T) {
	root, record := testLocalRunRecord(t)
	record.RunID, record.State = "installer-0123456789abcdef", "RUNNING"
	binding := runtimesecret.Binding{Root: record.ProjectRoot, ID: record.ProjectID}
	scope := executionnode.VaultApplyBinding{ProjectIdentity: record.ProjectID, ProjectRevision: record.ProjectRevision,
		PlanFingerprint: "sha256:plan", ExecutionManifestDigest: "sha256:manifest"}
	value := []byte("fixture-registry-password-opaque-value")
	password := []byte("fixture-recovery-passphrase")
	body, err := json.Marshal(vaultRecoveryValues{Binding: scope, HostKey: record.HostKeyFingerprint, PlanID: record.PlanID,
		Providers: []vaultRecoveryProvider{{Deployment: "primary", Values: map[string][]byte{"registry-password": value}}}})
	if err != nil {
		t.Fatal(err)
	}
	ciphertext, err := secretfiles.Encrypt(password, body)
	if err != nil {
		t.Fatal(err)
	}
	record.Vault = &localVaultApply{Binding: scope, Ciphertext: ciphertext, Providers: []executionnode.VaultApplyProvider{
		{ProviderDeployment: "primary", Inputs: []executionnode.VaultRunInput{{Reference: "registry-password", Purpose: "APPLICATION_REGISTRY_PASSWORD"}}},
	}}
	if err := compareAndWriteLocalRunRecord(root, record, nil); err != nil {
		t.Fatal(err)
	}
	path, _ := localRunRecordPath(root, record.ProjectRoot, record.ProjectID)
	saved, err := os.ReadFile(path)
	if err != nil || bytes.Contains(saved, password) || bytes.Contains(saved, value) {
		t.Fatal("local run record exposed plaintext or could not be read")
	}
	reopened, err := readLocalRunRecord(root, record.ProjectRoot, record.ProjectID)
	if err != nil || reopened == nil {
		t.Fatal("local run record unavailable on reopen")
	}
	app := &App{secrets: runtimesecret.NewBroker(), localRunRecordRoot: root}
	defer app.secrets.Close()
	if err := app.secrets.SetOutputEncryptionPassword(binding, []byte("wrong-fixture-passphrase")); err != nil {
		t.Fatal(err)
	}
	if _, err := app.decryptVaultRecovery(*reopened, binding); err == nil {
		t.Fatal("wrong encryption password accepted")
	}
	if err := app.secrets.SetOutputEncryptionPassword(binding, password); err != nil {
		t.Fatal(err)
	}
	state, err := app.decryptVaultRecovery(*reopened, binding)
	if err != nil {
		t.Fatal(err)
	}
	defer state.clear()
	if !bytes.Equal(state.inputs["primary"].values["registry-password"], value) {
		t.Fatal("the previous run's value was not recovered")
	}
	captured := installationStartContext{root: record.ProjectRoot, projectID: record.ProjectID, nodeID: record.NodeID, vault: state}
	if err := app.updateVaultRecovery(captured, "installer-aabb", func(v *localVaultApply) {
		v.Ciphertext = nil
	}); err == nil {
		t.Fatal("a stale run cleared the recovery copy")
	}
	if err := app.updateVaultRecovery(captured, record.RunID, func(v *localVaultApply) {
		v.Ciphertext = nil
		v.Cleanup = map[string]bool{"primary": true}
	}); err != nil {
		t.Fatal(err)
	}
	cleaned, err := readLocalRunRecord(root, record.ProjectRoot, record.ProjectID)
	if err != nil || cleaned == nil || len(cleaned.Vault.Ciphertext) != 0 || !cleaned.Vault.Cleanup["primary"] {
		t.Fatal("successful delivery did not retain only cleanup metadata")
	}
}

func TestExistingVaultApplyRequiresTokenForItsOwnDeployment(t *testing.T) {
	binding := runtimesecret.Binding{Root: t.TempDir(), ID: "project-a"}
	app := &App{secrets: runtimesecret.NewBroker()}
	defer app.secrets.Close()
	providers := []executionnode.VaultApplyProvider{
		{ProviderDeployment: "fresh"},
		{ProviderDeployment: "existing", RequiresExistingAdmin: true},
	}
	for _, attest := range []bool{false, true} {
		if missing := app.missingExistingVaultApplyAdmins(binding, providers, attest); len(missing) != 1 || !strings.Contains(missing[0], "existing") {
			t.Fatalf("wrong requirements for an existing Vault: %v", missing)
		}
	}
	if err := app.secrets.SetPendingServiceSecretInput(binding, "fresh", "SERVICE_ADMIN_TOKEN", []byte("fixture-fresh-token"), nil); err != nil {
		t.Fatal(err)
	}
	if missing := app.missingExistingVaultApplyAdmins(binding, providers, true); len(missing) != 1 {
		t.Fatal("a different Vault's token satisfied the requirement")
	}
	if err := app.secrets.SetPendingServiceSecretInput(binding, "existing", "SERVICE_ADMIN_TOKEN", []byte("fixture-existing-token"), nil); err != nil {
		t.Fatal(err)
	}
	if missing := app.missingExistingVaultApplyAdmins(binding, providers, true); len(missing) != 0 {
		t.Fatalf("the locally imported token was not accepted: %v", missing)
	}
}

type recoveredVaultCleanupCall struct {
	binding executionnode.VaultApplyBinding
	inputs  []executionnode.VaultRunInput
	admin   string
}

type recoveredVaultCleanupClient struct {
	*orphanRecoveryClientStub
	calls chan recoveredVaultCleanupCall
}

func (c *recoveredVaultCleanupClient) RecoverVaultApplyCleanup(_ context.Context, _ executionnode.Node,
	binding executionnode.VaultApplyBinding, inputs []executionnode.VaultRunInput, admin string) error {
	select {
	case c.calls <- recoveredVaultCleanupCall{binding: binding, inputs: inputs, admin: admin}:
	default:
	}
	return nil
}

func TestVaultRecoveryAttachesImportedAdminForPendingCleanup(t *testing.T) {
	app, client, record := recoveredObservationFixture(t)
	client.run.State = "SUCCEEDED"
	cleaner := &recoveredVaultCleanupClient{orphanRecoveryClientStub: client, calls: make(chan recoveredVaultCleanupCall, 1)}
	app.binding.reader.transport = cleaner
	app.binding.reader.runtimeRelease = map[string]any{"bundleDigest": "sha256:" + strings.Repeat("a", 64),
		"catalogDigest": "sha256:" + strings.Repeat("b", 64), "coreVersion": "test-core",
		"planningProtocol": "platform.installer/execution-runtime/v1alpha1"}
	vaultBinding := executionnode.VaultApplyBinding{ProjectIdentity: record.ProjectID, ProjectRevision: record.ProjectRevision,
		PlanFingerprint: "sha256:plan", ExecutionManifestDigest: "sha256:manifest"}
	record.Vault = &localVaultApply{Binding: vaultBinding, Cleanup: map[string]bool{"primary": true},
		Providers: []executionnode.VaultApplyProvider{{ProviderDeployment: "primary", Inputs: []executionnode.VaultRunInput{
			{Reference: "registry-password", Purpose: "APPLICATION_REGISTRY_PASSWORD"},
		}}}}
	if err := writeLocalRunRecord(app.localRunRecordRoot, record); err != nil {
		t.Fatal(err)
	}
	found := app.InspectOrphanRun()
	if found.Status != "FOUND" || found.VaultRecoveryPasswordRequired {
		t.Fatalf("cleanup-only record requires application recovery: %+v", found)
	}
	binding := runtimesecret.Binding{Root: app.current.Root, ID: record.ProjectID}
	if err := app.secrets.SetPendingServiceSecretInput(binding, "other-vault", "SERVICE_ADMIN_TOKEN", []byte("unrelated-fixture"), nil); err != nil {
		t.Fatal(err)
	}
	blocked := app.AttachOrphanRun(found.RecoveryID)
	if blocked.Error == nil || blocked.Error.Code != "VAULT_APPLY_CLEANUP_ADMIN_REQUIRED" {
		t.Fatalf("missing required admin was not surfaced: %+v", blocked)
	}
	if err := app.secrets.SetPendingServiceSecretInput(binding, "primary", "SERVICE_ADMIN_TOKEN", []byte("fixture-admin-typed-input"), nil); err != nil {
		t.Fatal(err)
	}
	attached := app.AttachOrphanRun(found.RecoveryID)
	if attached.Run == nil || attached.Run.RunID != record.RunID || !attached.Reconnected {
		t.Fatalf("cleanup did not reattach the same run: %+v", attached)
	}
	select {
	case call := <-cleaner.calls:
		if call.binding.RunID != record.RunID || call.binding.ProviderDeployment != "primary" ||
			len(call.inputs) != 1 || call.inputs[0].Reference != "registry-password" || call.admin != "fixture-admin-typed-input" {
			t.Fatal("cleanup did not receive the exact run scope and imported admin")
		}
	case <-time.After(5 * time.Second):
		t.Fatal("reattached observer never attempted cleanup")
	}
	deadline := time.Now().Add(5 * time.Second)
	for {
		cleaned, err := readLocalRunRecord(app.localRunRecordRoot, record.ProjectRoot, record.ProjectID)
		if err == nil && cleaned != nil && cleaned.State == "TERMINAL" && cleaned.Vault == nil {
			break
		}
		if time.Now().After(deadline) {
			t.Fatal("cleanup succeeded but recovery metadata was retained")
		}
		time.Sleep(10 * time.Millisecond)
	}
}
