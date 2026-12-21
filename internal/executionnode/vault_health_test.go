package executionnode

import (
	"context"
	"encoding/pem"
	"fmt"
	"net/http"
	"net/http/httptest"
	"testing"
	"time"
)

func TestProjectVaultHealthUsesPinnedUnauthenticatedHTTPS(t *testing.T) {
	ready := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodGet || r.URL.Path != "/v1/sys/health" || r.Header.Get("X-Vault-Token") != "" {
			t.Error("unexpected Vault health request")
			w.WriteHeader(http.StatusBadRequest)
			return
		}
		fmt.Fprint(w, `{"initialized":true,"sealed":false,"standby":false}`)
	}))
	defer ready.Close()
	ca := string(pem.EncodeToMemory(&pem.Block{Type: "CERTIFICATE", Bytes: ready.Certificate().Raw}))
	for _, test := range []struct {
		name      string
		providers map[string][]vaultHealthTarget
		want      string
	}{
		{"no trust yet", map[string][]vaultHealthTarget{"vault": nil}, "UNKNOWN"},
		{"verified active node", map[string][]vaultHealthTarget{"vault": {{Endpoint: ready.URL, CAPEM: ca}}}, "CONNECTED"},
		{"untrusted endpoint", map[string][]vaultHealthTarget{"vault": {{Endpoint: ready.URL}}}, "UNKNOWN"},
	} {
		t.Run(test.name, func(t *testing.T) {
			if got := checkProjectVaultHealth(context.Background(), test.providers); got != test.want {
				t.Fatalf("status = %q, want %q", got, test.want)
			}
		})
	}
}

func TestVaultEndpointHealthDistinguishesSealedFromUnavailable(t *testing.T) {
	for _, test := range []struct {
		name string
		code int
		body string
		want string
	}{
		{"sealed", http.StatusServiceUnavailable, `{"initialized":true,"sealed":true,"standby":true}`, "ERROR"},
		{"empty 503", http.StatusServiceUnavailable, "", "UNKNOWN"},
		{"proxy 503", http.StatusServiceUnavailable, "<html>Unavailable</html>", "UNKNOWN"},
		{"uninitialized", http.StatusNotImplemented, `{"initialized":false,"sealed":true}`, "UNKNOWN"},
		{"standby", http.StatusTooManyRequests, `{"initialized":true,"sealed":false,"standby":true}`, "UNKNOWN"},
	} {
		t.Run(test.name, func(t *testing.T) {
			server := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
				w.WriteHeader(test.code)
				fmt.Fprint(w, test.body)
			}))
			defer server.Close()
			ca := pem.EncodeToMemory(&pem.Block{Type: "CERTIFICATE", Bytes: server.Certificate().Raw})
			providers := map[string][]vaultHealthTarget{"vault": {{Endpoint: server.URL, CAPEM: string(ca)}}}
			if got := checkProjectVaultHealth(context.Background(), providers); got != test.want {
				t.Fatalf("status = %q, want %q", got, test.want)
			}
		})
	}
}

func TestProjectVaultHealthIsUnknownWhenRequestTimesOut(t *testing.T) {
	server := httptest.NewTLSServer(http.HandlerFunc(func(_ http.ResponseWriter, request *http.Request) {
		<-request.Context().Done()
	}))
	defer server.Close()
	ca := pem.EncodeToMemory(&pem.Block{Type: "CERTIFICATE", Bytes: server.Certificate().Raw})
	providers := map[string][]vaultHealthTarget{"vault": {{Endpoint: server.URL, CAPEM: string(ca)}}}
	ctx, cancel := context.WithTimeout(context.Background(), 100*time.Millisecond)
	defer cancel()
	if got := checkProjectVaultHealth(ctx, providers); got != "UNKNOWN" {
		t.Fatalf("status = %q, want UNKNOWN", got)
	}
}
