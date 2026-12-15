package executionnode

import (
	"context"
	"encoding/json"
	"encoding/pem"
	"errors"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
)

func TestVaultApplyContinuationAndTerminalCleanup(t *testing.T) {
	requests := make(chan string, 8)
	server := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		requests <- r.Method + " " + r.URL.Path
		switch {
		case r.Method == http.MethodPost:
			w.WriteHeader(http.StatusOK)
		case r.Method == http.MethodGet && r.Header.Get("X-Vault-Token") == "reader":
			_, _ = w.Write([]byte(`{"data":{"data":{"value":"fixture-value"}}}`))
		case r.Method == http.MethodDelete && r.Header.Get("X-Vault-Token") == "cleanup":
			w.WriteHeader(http.StatusNoContent)
		default:
			w.WriteHeader(http.StatusForbidden)
		}
	}))
	defer server.Close()
	ca := pem.EncodeToMemory(&pem.Block{Type: "CERTIFICATE", Bytes: server.Certificate().Raw})
	fingerprint := "sha256:" + strings.Repeat("a", 64)
	binding := VaultApplyBinding{RunID: "run", ProjectIdentity: "project", ProviderDeployment: "vault",
		ProjectRevision: fingerprint, PlanFingerprint: fingerprint, ExecutionManifestDigest: fingerprint}
	wireBinding, err := json.Marshal(binding)
	if err != nil {
		t.Fatal(err)
	}
	var echo map[string]any
	if err := json.Unmarshal(wireBinding, &echo); err != nil {
		t.Fatal(err)
	}
	approved := []VaultRunInput{
		{Reference: "registry-password", Purpose: "APPLICATION_REGISTRY_PASSWORD"},
		{Reference: "pki-password", Purpose: "PKI_STORE_PASSWORD"},
	}
	reply := map[string]any{"status": "WAITING", "binding": echo, "endpoint": server.URL, "caPEM": string(ca),
		"mount": "secret", "requirements": []string{"pki-password", "registry-password"}}
	client, err := vaultInputsFromBarrier(reply, binding, approved)
	if err != nil {
		t.Fatal(err)
	}
	reply["requirements"] = []string{"pki-password", "unapproved-password"}
	if _, err := vaultInputsFromBarrier(reply, binding, approved); err == nil {
		t.Fatal("barrier added a requirement outside the approved plan")
	}
	reply["requirements"] = []string{"pki-password", "registry-password"}
	echo["providerDeployment"] = "other"
	if _, err := vaultInputsFromBarrier(reply, binding, approved); err == nil {
		t.Fatal("barrier provided an unrelated Vault identity")
	}
	authority := &VaultRunAuthority{vault: client, reader: vaultRunToken{ClientToken: "reader"},
		writer: vaultRunToken{ClientToken: "writer"}, cleanup: vaultRunToken{ClientToken: "cleanup"}}
	values := map[string]string{"registry-password": "fixture-value", "pki-password": "fixture-value"}
	propagated := false
	ctx := context.Background()
	if err := authority.ContinueApply(ctx, binding, values, func(_ context.Context, continuation VaultApplyContinuation) error {
		propagated = true
		raw, _ := json.Marshal(continuation)
		if continuation.Binding != binding || len(continuation.References) != 2 || continuation.ReaderToken != "reader" ||
			strings.Contains(string(raw), "fixture-value") || len(requests) != 4 {
			t.Error("continuation must follow confirmed publication and carry references only")
		}
		return nil
	}); err != nil || !propagated {
		t.Fatalf("continuation not sent: %v", err)
	}
	active := func(context.Context, VaultApplyBinding) error { return errors.New("VAULT_APPLY_STILL_ACTIVE") }
	if _, err := authority.FinalizeApply(ctx, "admin", binding, active); err == nil || len(requests) != 4 {
		t.Fatal("cleanup attempted while the run was active")
	}
	stopped := func(context.Context, VaultApplyBinding) error { return nil }
	if _, err := authority.FinalizeApply(ctx, "admin", binding, stopped); err != nil {
		t.Fatal(err)
	}
	if len(requests) != 5 {
		t.Fatal("expected exactly one deletion")
	}
	for len(requests) > 1 {
		<-requests
	}
	if got := <-requests; got != "DELETE /v1/secret/metadata/platform-installer/inputs/project/run/registry-password" {
		t.Fatalf("incorrect cleanup request: %s", got)
	}
}
func TestVaultApplyPlanProjectsExistingAdminRequirement(t *testing.T) {
	plan := DeploymentPlan{RequiredCredentials: []RequiredCredential{
		{RequirementRef: "registry-password", Purpose: "APPLICATION_REGISTRY_PASSWORD"},
	}}
	row := map[string]any{
		"providerDeployment": "existing-vault", "adminReference": "", "requiresExistingAdmin": true,
		"inputs": []any{map[string]any{"reference": "registry-password", "purpose": "APPLICATION_REGISTRY_PASSWORD"}},
	}
	if err := plan.bindVaultApply([]any{row}); err != nil || len(plan.vaultApply) != 1 || !plan.vaultApply[0].RequiresExistingAdmin {
		t.Fatalf("existing Vault requirement was lost: %v", err)
	}
	row["requiresExistingAdmin"] = false
	if err := plan.bindVaultApply([]any{row}); err != nil || plan.vaultApply[0].RequiresExistingAdmin {
		t.Fatalf("fresh Vault unexpectedly requires an administrator token: %v", err)
	}
	row["requiresExistingAdmin"] = "true"
	if err := plan.bindVaultApply([]any{row}); err == nil {
		t.Fatal("invalid administrator requirement accepted")
	}
}
