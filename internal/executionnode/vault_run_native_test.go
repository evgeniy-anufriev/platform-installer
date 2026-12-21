package executionnode

import (
	"bytes"
	"context"
	"crypto/rand"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"net"
	"os"
	"os/exec"
	"path/filepath"
	"testing"
	"time"
)

func TestVaultRunNative(t *testing.T) {
	if os.Getenv("PLATFORM_QA_VAULT_RUN") != "1" {
		t.Skip("requires an isolated local Vault development process")
	}
	vault, err := exec.LookPath("vault")
	if err != nil {
		t.Fatal(err)
	}
	addr, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	address := addr.Addr().String()
	addr.Close()
	directory := t.TempDir()
	var seed [32]byte
	if _, err := rand.Read(seed[:]); err != nil {
		t.Fatal(err)
	}
	admin := hex.EncodeToString(seed[:])
	defer clear(seed[:])
	ctx, cancel := context.WithTimeout(context.Background(), 45*time.Second)
	defer cancel()
	server := exec.CommandContext(ctx, vault, "server", "-dev", "-dev-tls", "-dev-no-store-token",
		"-dev-listen-address="+address, "-dev-tls-cert-dir="+directory)
	server.Env = append(os.Environ(), "VAULT_DEV_ROOT_TOKEN_ID="+admin, "HOME="+directory, "TMPDIR="+directory)
	if err := server.Start(); err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		_ = server.Process.Kill()
		_ = server.Wait()
	})
	var client *VaultRunInputs
	for i := 0; i < 80; i++ {
		if ca, err := os.ReadFile(filepath.Join(directory, "vault-ca.pem")); err == nil {
			client, _ = NewVaultRunInputs("https://"+address, ca, "secret", "fixture", "run", []VaultRunInput{
				{Reference: "postgres-admin", Purpose: "SERVICE_PASSWORD"},
				{Reference: "registry-password", Purpose: "APPLICATION_REGISTRY_PASSWORD"},
				{Reference: "pkcs12", Purpose: "PKI_STORE_PASSWORD"},
				{Reference: "application-password", Purpose: "APPLICATION_SECRET"},
			})
			if client != nil {
				resp, err := client.call(ctx, "GET", "sys/health", admin, nil)
				if err == nil {
					resp.Body.Close()
					if resp.StatusCode == 200 {
						break
					}
				}
				client = nil
			}
		}
		time.Sleep(100 * time.Millisecond)
	}
	if client == nil {
		t.Fatal("isolated Vault did not become ready")
	}
	authority, err := client.IssueAuthority(ctx, admin, 5*time.Minute)
	if err != nil {
		if authority != nil {
			_ = authority.Revoke(ctx, admin)
		}
		t.Fatal(err)
	}
	defer func() {
		if err := authority.Revoke(ctx, admin); err != nil {
			t.Error(err)
		}
	}()
	for _, entry := range []struct{ ref, value string }{
		{"postgres-admin", "fixture-postgres"},
		{"registry-password", "fixture-registry"}, {"registry-password", "fixture-registry"},
		{"pkcs12", "fixture-keystore"},
		{"application-password", "fixture-application"},
	} {
		if err := authority.Publish(ctx, entry.ref, entry.value); err != nil {
			t.Fatal(err)
		}
	}
	if err := authority.Publish(ctx, "registry-password", "another-value"); err == nil {
		t.Fatal("publication overwrote the approved value")
	}
	if core := os.Getenv("PLATFORM_QA_CORE_ROOT"); core != "" {
		t.Run("CoreAndAnsibleConsumeTheReferences", func(t *testing.T) {
			revision := "sha256:" + hex.EncodeToString(make([]byte, sha256.Size))
			endpoint := "https://" + address
			manifest, err := json.Marshal(map[string]any{
				"projectIdentity": "fixture",
				"projectRevision": revision,
				"vaultApply": map[string]any{"providers": map[string]any{
					"vault": map[string]any{"trust": []map[string]string{{"endpoint": endpoint, "authorityId": "fixture-ca"}}},
				}},
			})
			if err != nil {
				t.Fatal(err)
			}
			digest := sha256.Sum256(manifest)
			binding := VaultApplyBinding{RunID: "run", ProjectIdentity: "fixture", ProviderDeployment: "vault",
				ProjectRevision: revision, PlanFingerprint: revision,
				ExecutionManifestDigest: "sha256:" + hex.EncodeToString(digest[:])}
			ca, err := os.ReadFile(filepath.Join(directory, "vault-ca.pem"))
			if err != nil {
				t.Fatal(err)
			}
			values := map[string]string{"postgres-admin": "fixture-postgres", "registry-password": "fixture-registry",
				"pkcs12": "fixture-keystore", "application-password": "fixture-application"}
			err = authority.ContinueApply(ctx, binding, values, func(ctx context.Context, continuation VaultApplyContinuation) error {
				payload, err := json.Marshal(map[string]any{"manifest": json.RawMessage(manifest), "caPEM": string(ca),
					"continuation": continuation})
				if err != nil {
					return err
				}
				defer clear(payload)
				reader := exec.CommandContext(ctx, "python3", filepath.Join(core, "tests", "fixtures", "vault_apply_native_reader.py"))
				reader.Stdin = bytes.NewReader(payload)
				return reader.Run()
			})
			if err != nil {
				t.Fatal("native Core and Ansible did not consume the Vault continuation", err)
			}
		})
	}
	if pending, err := authority.Cleanup(ctx); err != nil || len(pending) != 0 {
		t.Fatal("temporary credential cleanup failed", pending, err)
	}
	for ref, want := range map[string]int{"postgres-admin": 404, "registry-password": 404, "pkcs12": 200, "application-password": 200} {
		reply, err := client.request(ctx, "GET", "data", ref, authority.ReaderToken(), nil)
		if err != nil {
			t.Fatal(err)
		}
		reply.Body.Close()
		if reply.StatusCode != want {
			t.Fatalf("%s: got status %d, want %d", ref, reply.StatusCode, want)
		}
	}
}
