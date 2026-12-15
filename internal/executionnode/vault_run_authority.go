package executionnode

import (
	"context"
	"crypto/rand"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"time"
)

// VaultApplyBinding identifies a single approved execution at its Vault barrier.
type VaultApplyBinding struct {
	RunID                   string `json:"runId"`
	ProjectIdentity         string `json:"projectIdentity"`
	ProjectRevision         string `json:"projectRevision"`
	PlanFingerprint         string `json:"planFingerprint"`
	ExecutionManifestDigest string `json:"executionManifestDigest"`
	ProviderDeployment      string `json:"providerDeployment"`
}

type vaultRunToken struct {
	ClientToken      string   `json:"client_token"`
	Accessor         string   `json:"accessor"`
	Policies         []string `json:"policies"`
	IdentityPolicies []string `json:"identity_policies"`
}

// VaultRunAuthority keeps the credentials for one approved run in memory.
// Only ReaderToken is intended for transmission to the Execution Node.
type VaultRunAuthority struct {
	vault    *VaultRunInputs
	binding  *VaultApplyBinding
	writer   vaultRunToken
	reader   vaultRunToken
	cleanup  vaultRunToken
	policies []string
	cleaned  bool
}

func (a *VaultRunAuthority) ReaderToken() string { return a.reader.ClientToken }

func (a *VaultRunAuthority) Publish(ctx context.Context, ref, value string) error {
	return a.vault.Publish(ctx, ref, value, a.writer.ClientToken, a.reader.ClientToken)
}

func (a *VaultRunAuthority) Cleanup(ctx context.Context) ([]string, error) {
	return a.vault.Cleanup(ctx, a.cleanup.ClientToken)
}

// IssueAuthority requires an existing administrative session. No source token
// is retained by the run, and the proxy cannot redirect token-bearing requests.
func (v *VaultRunInputs) IssueAuthority(ctx context.Context, admin string, ttl time.Duration) (*VaultRunAuthority, error) {
	if ttl < time.Second || ttl > 24*time.Hour {
		return nil, errors.New("VAULT_RUN_AUTHORITY_TTL_INVALID")
	}
	var nonce [16]byte
	if _, err := rand.Read(nonce[:]); err != nil {
		return nil, errors.New("VAULT_RUN_AUTHORITY_ID_FAILED")
	}
	prefix := "platform-installer-run-" + hex.EncodeToString(nonce[:])
	return v.issueAuthority(ctx, admin, ttl, prefix)
}

func vaultApplyPolicyPrefix(binding VaultApplyBinding) string {
	data, _ := json.Marshal(binding)
	sum := sha256.Sum256(data)
	return "platform-installer-run-" + hex.EncodeToString(sum[:16])
}

func (v *VaultRunInputs) removeApplyPolicies(ctx context.Context, admin string, binding VaultApplyBinding) error {
	prefix := vaultApplyPolicyPrefix(binding)
	for _, scope := range []string{"write", "read", "cleanup"} {
		if err := v.authorityRequest(ctx, http.MethodDelete, "sys/policies/acl/"+prefix+"-"+scope, admin, nil, nil); err != nil {
			return err
		}
	}
	return nil
}

func (v *VaultRunInputs) issueAuthority(ctx context.Context, admin string, ttl time.Duration, prefix string) (*VaultRunAuthority, error) {
	a := &VaultRunAuthority{vault: v}
	policies := v.Policies()
	for _, scope := range []struct {
		name   string
		rules  string
		target *vaultRunToken
	}{
		{prefix + "-write", policies.Writer, &a.writer},
		{prefix + "-read", policies.Reader, &a.reader},
		{prefix + "-cleanup", policies.Cleanup, &a.cleanup},
	} {
		if scope.rules == "" {
			continue
		}
		// Track the expected policy name even if the response is lost.
		a.policies = append(a.policies, scope.name)
		if err := v.authorityRequest(ctx, http.MethodPut, "sys/policies/acl/"+scope.name, admin,
			map[string]string{"policy": scope.rules}, nil); err != nil {
			return a, err
		}
		request := struct {
			Policies       []string `json:"policies"`
			TTL            string   `json:"ttl"`
			ExplicitMaxTTL string   `json:"explicit_max_ttl"`
			NoDefault      bool     `json:"no_default_policy"`
			Renewable      bool     `json:"renewable"`
		}{Policies: []string{scope.name}, TTL: ttl.Truncate(time.Second).String(),
			ExplicitMaxTTL: ttl.Truncate(time.Second).String(), NoDefault: true, Renewable: false}
		var reply struct {
			Auth vaultRunToken `json:"auth"`
		}
		if err := v.authorityRequest(ctx, http.MethodPost, "auth/token/create", admin, request, &reply); err != nil {
			return a, err
		}
		*scope.target = reply.Auth
		if reply.Auth.ClientToken == "" || reply.Auth.Accessor == "" || len(reply.Auth.IdentityPolicies) != 0 ||
			len(reply.Auth.Policies) != 1 || reply.Auth.Policies[0] != scope.name {
			return a, errors.New("VAULT_RUN_AUTHORITY_RESPONSE_INVALID")
		}
	}
	return a, nil
}

// Revoke can also clean a partially-issued authority. Deleting its exact
// policies removes access even when a token creation response was lost.
func (a *VaultRunAuthority) Revoke(ctx context.Context, admin string) error {
	var pending bool
	for _, tok := range []*vaultRunToken{&a.writer, &a.reader, &a.cleanup} {
		if tok.Accessor == "" {
			continue
		}
		if err := a.vault.authorityRequest(ctx, http.MethodPost, "auth/token/revoke-accessor", admin,
			map[string]string{"accessor": tok.Accessor}, nil); err != nil {
			pending = true
			continue
		}
		*tok = vaultRunToken{}
	}
	remaining := a.policies[:0]
	for _, policy := range a.policies {
		if err := a.vault.authorityRequest(ctx, http.MethodDelete, "sys/policies/acl/"+policy, admin, nil, nil); err != nil {
			remaining = append(remaining, policy)
			pending = true
		}
	}
	a.policies = remaining
	if pending {
		return errors.New("VAULT_RUN_AUTHORITY_REVOCATION_PENDING")
	}
	return nil
}

func (v *VaultRunInputs) authorityRequest(ctx context.Context, method, route, token string, input, output any) error {
	var body []byte
	if input != nil {
		var err error
		body, err = json.Marshal(input)
		if err != nil {
			return errors.New("VAULT_RUN_AUTHORITY_REQUEST_INVALID")
		}
		defer clear(body)
	}
	response, err := v.call(ctx, method, route, token, body)
	if err != nil {
		return err
	}
	defer response.Body.Close()
	if output == nil && (response.StatusCode == http.StatusOK || response.StatusCode == http.StatusNoContent ||
		(method == http.MethodDelete && response.StatusCode == http.StatusNotFound)) {
		return nil
	}
	if output != nil && response.StatusCode == http.StatusOK {
		data, err := io.ReadAll(io.LimitReader(response.Body, 64*1024+1))
		defer clear(data)
		if err == nil && len(data) <= 64*1024 && json.Unmarshal(data, output) == nil {
			return nil
		}
	}
	return errors.New("VAULT_RUN_AUTHORITY_REQUEST_FAILED")
}
