package executionnode

import (
	"context"
	"encoding/json"
	"encoding/pem"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync"
	"testing"
	"time"
)

func TestVaultRunAuthorityLeasesDistinctCapabilities(t *testing.T) {
	var tokens, revocations, removed []string
	var requests sync.Mutex
	server := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		requests.Lock()
		defer requests.Unlock()
		if r.Header.Get("X-Vault-Token") != "fixture-admin" {
			t.Error("authority request used the wrong token")
			w.WriteHeader(http.StatusForbidden)
			return
		}
		switch {
		case r.URL.Path == "/v1/auth/token/create":
			var request struct {
				Policies       []string `json:"policies"`
				ExplicitMaxTTL string   `json:"explicit_max_ttl"`
				NoDefault      bool     `json:"no_default_policy"`
				Renewable      bool     `json:"renewable"`
			}
			if json.NewDecoder(r.Body).Decode(&request) != nil || len(request.Policies) != 1 ||
				request.ExplicitMaxTTL != "10m0s" || !request.NoDefault || request.Renewable {
				t.Error("invalid token request")
				w.WriteHeader(http.StatusBadRequest)
				return
			}
			role := request.Policies[0][strings.LastIndex(request.Policies[0], "-")+1:]
			tokens = append(tokens, role)
			_ = json.NewEncoder(w).Encode(map[string]vaultRunToken{
				"auth": {ClientToken: role + "-token", Accessor: role + "-accessor", Policies: request.Policies},
			})
		case r.URL.Path == "/v1/auth/token/revoke-accessor":
			var input map[string]string
			_ = json.NewDecoder(r.Body).Decode(&input)
			revocations = append(revocations, input["accessor"])
			w.WriteHeader(http.StatusNoContent)
		case strings.HasPrefix(r.URL.Path, "/v1/sys/policies/acl/"):
			if r.Method == http.MethodDelete {
				removed = append(removed, r.URL.Path)
			}
			w.WriteHeader(http.StatusNoContent)
		default:
			w.WriteHeader(http.StatusNotFound)
		}
	}))
	defer server.Close()
	ca := pem.EncodeToMemory(&pem.Block{Type: "CERTIFICATE", Bytes: server.Certificate().Raw})
	client, err := NewVaultRunInputs(server.URL, ca, "secret", "project", "run", []VaultRunInput{
		{Reference: "registry-password", Purpose: "APPLICATION_REGISTRY_PASSWORD"},
		{Reference: "pkcs12", Purpose: "PKI_STORE_PASSWORD"},
	})
	if err != nil {
		t.Fatal(err)
	}
	ctx := context.Background()
	authority, err := client.IssueAuthority(ctx, "fixture-admin", 10*time.Minute)
	if err != nil || authority.ReaderToken() != "read-token" {
		t.Fatalf("read-only credential unavailable: %v", err)
	}
	if err := authority.Revoke(ctx, "fixture-admin"); err != nil {
		t.Fatal(err)
	}
	requests.Lock()
	defer requests.Unlock()
	if authority.ReaderToken() != "" || strings.Join(tokens, ",") != "write,read,cleanup" ||
		strings.Join(revocations, ",") != "write-accessor,read-accessor,cleanup-accessor" || len(removed) != 3 {
		t.Fatal("run capabilities were not issued and revoked independently")
	}
}
