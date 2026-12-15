package executionnode

import (
	"context"
	"encoding/pem"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
)

func TestVaultRunInputsPublishAndCleanup(t *testing.T) {
	const prefix = "/v1/secret/"
	const key = "/platform-installer/inputs/project/run/credential"
	requests := make(chan struct{ method, path, token string }, 8)
	server := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		requests <- struct{ method, path, token string }{r.Method, r.URL.Path, r.Header.Get("X-Vault-Token")}
		switch r.Method {
		case http.MethodPost:
			w.WriteHeader(http.StatusBadRequest) // An existing CAS-zero entry.
		case http.MethodGet:
			_, _ = w.Write([]byte(`{"data":{"data":{"value":"test-only"}}}`))
		case http.MethodDelete:
			w.WriteHeader(http.StatusNoContent)
		}
	}))
	defer server.Close()
	ca := pem.EncodeToMemory(&pem.Block{Type: "CERTIFICATE", Bytes: server.Certificate().Raw})
	client, err := NewVaultRunInputs(server.URL, ca, "secret", "project", "run", []VaultRunInput{
		{Reference: "credential", Purpose: "SERVICE_PASSWORD"},
		{Reference: "registry-user", Purpose: "APPLICATION_REGISTRY_USERNAME"},
		{Reference: "registry-password", Purpose: "APPLICATION_REGISTRY_PASSWORD"},
		{Reference: "keystore", Purpose: "PKI_STORE_PASSWORD"},
		{Reference: "app-password", Purpose: "APPLICATION_SECRET"},
	})
	if err != nil {
		t.Fatal(err)
	}
	policies := client.Policies()
	for _, ref := range []string{"credential", "registry-user", "registry-password"} {
		if !strings.Contains(policies.Cleanup, "/metadata/platform-installer/inputs/project/run/"+ref+"\"") {
			t.Fatalf("cleanup policy misses %s", ref)
		}
	}
	for _, ref := range []string{"keystore", "app-password"} {
		if strings.Contains(policies.Cleanup, ref) || !strings.Contains(policies.Reader, "/run/"+ref+"\"") {
			t.Fatalf("incorrect permissions for %s", ref)
		}
	}
	if strings.ContainsAny(policies.Writer+policies.Reader+policies.Cleanup, "*+") ||
		strings.Contains(policies.Writer, "\"read\"") || strings.Contains(policies.Reader, "\"create\"") {
		t.Fatal("run policies grant unexpected permissions")
	}
	ctx := context.Background()
	if err := client.Publish(ctx, "credential", "test-only", "writer", "reader"); err != nil {
		t.Fatal(err)
	}
	for _, ref := range []string{"keystore", "app-password", "unknown"} {
		if err := client.DeleteTemporaryCredential(ctx, ref, "cleanup"); err == nil {
			t.Fatalf("cleanup permitted for %s", ref)
		}
	}
	if pending, err := client.Cleanup(ctx, "cleanup"); err != nil || len(pending) > 0 {
		t.Fatal("cleanup failed", pending, err)
	}
	want := []struct{ method, path, token string }{
		{http.MethodPost, prefix + "data" + key, "writer"},
		{http.MethodGet, prefix + "data" + key, "reader"},
		{http.MethodDelete, prefix + "metadata" + key, "cleanup"},
		{http.MethodDelete, prefix + "metadata/platform-installer/inputs/project/run/registry-password", "cleanup"},
		{http.MethodDelete, prefix + "metadata/platform-installer/inputs/project/run/registry-user", "cleanup"},
	}
	if len(requests) != len(want) {
		t.Fatalf("got %d requests, want %d", len(requests), len(want))
	}
	for _, expected := range want {
		if got := <-requests; got != expected {
			t.Fatalf("got %+v, want %+v", got, expected)
		}
	}
}

func TestVaultRunInputsCleanupRetriesOnlyWithApprovedScope(t *testing.T) {
	first := true
	server := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if !strings.HasSuffix(r.URL.Path, "/admin-password") {
			t.Errorf("unexpected cleanup path %s", r.URL.Path)
		}
		if first {
			first = false
			w.WriteHeader(http.StatusServiceUnavailable)
			return
		}
		w.WriteHeader(http.StatusNotFound)
	}))
	defer server.Close()
	ca := pem.EncodeToMemory(&pem.Block{Type: "CERTIFICATE", Bytes: server.Certificate().Raw})
	client, err := NewVaultRunInputs(server.URL, ca, "secret", "project", "run", []VaultRunInput{
		{Reference: "admin-password", Purpose: "SERVICE_PASSWORD"},
		{Reference: "pkcs12", Purpose: "PKI_STORE_PASSWORD"},
	})
	if err != nil {
		t.Fatal(err)
	}
	if pending, err := client.Cleanup(context.Background(), "cleanup"); err == nil || len(pending) != 1 || pending[0] != "admin-password" {
		t.Fatalf("unexpected first cleanup result: %v, %v", pending, err)
	}
	if pending, err := client.Cleanup(context.Background(), "cleanup"); err != nil || len(pending) != 0 {
		t.Fatalf("unexpected retry result: %v, %v", pending, err)
	}
}
