package executionnode

import (
	"bytes"
	"context"
	"crypto/tls"
	"crypto/x509"
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"net/url"
	"regexp"
	"sort"
	"strings"
	"time"
	"unicode/utf8"
)

var vaultRunSegment = regexp.MustCompile(`^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}$`)
var vaultRunDigest = regexp.MustCompile(`^sha256:[a-f0-9]{64}$`)

// VaultRunInputs accesses KV v2 inputs owned by one approved execution.
type VaultRunInputs struct {
	client   *http.Client
	endpoint string
	mount    string
	prefix   string
	inputs   map[string]string
}

// VaultRunInput identifies a requirement from the approved execution manifest.
type VaultRunInput struct {
	Reference string
	Purpose   string
}

// VaultRunPolicies defines the three capabilities leased independently for a run.
type VaultRunPolicies struct {
	Writer  string
	Reader  string
	Cleanup string
}

func temporaryVaultInput(purpose string) bool {
	switch purpose {
	case "SERVICE_PASSWORD", "APPLICATION_REGISTRY_USERNAME", "APPLICATION_REGISTRY_PASSWORD":
		return true
	default:
		return false
	}
}

// Policies grants exact manifest paths. In particular, cleanup has no access to
// metadata for PKCS#12, persistent application entries, or any other run.
func (v *VaultRunInputs) Policies() VaultRunPolicies {
	refs := make([]string, 0, len(v.inputs))
	for ref := range v.inputs {
		refs = append(refs, ref)
	}
	sort.Strings(refs)
	var writer, reader, cleanup strings.Builder
	for _, ref := range refs {
		suffix := v.prefix + ref
		dataPath := v.mount + "/data/" + suffix
		writer.WriteString("path " + quoteVaultPath(dataPath) + " { capabilities = [\"create\"] }\n")
		reader.WriteString("path " + quoteVaultPath(dataPath) + " { capabilities = [\"read\"] }\n")
		if temporaryVaultInput(v.inputs[ref]) {
			metadataPath := v.mount + "/metadata/" + suffix
			cleanup.WriteString("path " + quoteVaultPath(metadataPath) + " { capabilities = [\"delete\"] }\n")
		}
	}
	return VaultRunPolicies{Writer: writer.String(), Reader: reader.String(), Cleanup: cleanup.String()}
}

// The validated path segments contain only ASCII letters, digits and ._-.
func quoteVaultPath(path string) string { return "\"" + path + "\"" }

func NewVaultRunInputs(endpoint string, caPEM []byte, mount, projectID, runID string, inputs []VaultRunInput) (*VaultRunInputs, error) {
	if len(inputs) == 0 || len(inputs) > 512 {
		return nil, errors.New("VAULT_INPUT_SCOPE_INVALID")
	}
	u, err := vaultHTTPSOrigin(endpoint)
	if err != nil {
		return nil, err
	}
	for _, value := range []string{mount, projectID, runID} {
		if !vaultRunSegment.MatchString(value) {
			return nil, errors.New("VAULT_INPUT_SCOPE_INVALID")
		}
	}
	scope := make(map[string]string, len(inputs))
	for _, input := range inputs {
		if !vaultRunSegment.MatchString(input.Reference) {
			return nil, errors.New("VAULT_INPUT_SCOPE_INVALID")
		}
		switch input.Purpose {
		case "SERVICE_PASSWORD", "APPLICATION_SECRET", "PKI_STORE_PASSWORD", "APPLICATION_REGISTRY_USERNAME", "APPLICATION_REGISTRY_PASSWORD":
		default:
			return nil, errors.New("VAULT_INPUT_SCOPE_INVALID")
		}
		if _, exists := scope[input.Reference]; exists {
			return nil, errors.New("VAULT_INPUT_SCOPE_INVALID")
		}
		scope[input.Reference] = input.Purpose
	}
	client, err := vaultHTTPClient(caPEM, 15*time.Second)
	if err != nil {
		return nil, err
	}
	return &VaultRunInputs{
		client:   client,
		endpoint: strings.TrimSuffix(u.String(), "/"),
		mount:    mount,
		prefix:   "platform-installer/inputs/" + projectID + "/" + runID + "/",
		inputs:   scope,
	}, nil
}

func vaultHTTPSOrigin(endpoint string) (*url.URL, error) {
	u, err := url.Parse(endpoint)
	if err != nil || u.Scheme != "https" || u.Hostname() == "" || u.User != nil ||
		(u.Path != "" && u.Path != "/") || u.RawQuery != "" || u.ForceQuery || u.Fragment != "" || u.Opaque != "" {
		return nil, errors.New("VAULT_INPUT_ENDPOINT_INVALID")
	}
	return u, nil
}

func vaultHTTPClient(caPEM []byte, timeout time.Duration) (*http.Client, error) {
	roots := x509.NewCertPool()
	if !roots.AppendCertsFromPEM(caPEM) {
		return nil, errors.New("VAULT_INPUT_CA_INVALID")
	}
	return &http.Client{
		Timeout: timeout,
		Transport: &http.Transport{
			TLSClientConfig: &tls.Config{RootCAs: roots, MinVersion: tls.VersionTLS12},
			IdleConnTimeout: 30 * time.Second,
		},
		CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse },
	}, nil
}

func (v *VaultRunInputs) request(ctx context.Context, method, operation, ref, token string, body []byte) (*http.Response, error) {
	if v.inputs[ref] == "" {
		return nil, errors.New("VAULT_INPUT_REQUEST_INVALID")
	}
	return v.call(ctx, method, v.mount+"/"+operation+"/"+v.prefix+ref, token, body)
}

func (v *VaultRunInputs) call(ctx context.Context, method, route, token string, body []byte) (*http.Response, error) {
	if token == "" || strings.ContainsAny(token, "\r\n") {
		return nil, errors.New("VAULT_INPUT_REQUEST_INVALID")
	}
	req, err := http.NewRequestWithContext(ctx, method, v.endpoint+"/v1/"+route, bytes.NewReader(body))
	if err != nil {
		return nil, errors.New("VAULT_INPUT_REQUEST_INVALID")
	}
	req.Header.Set("X-Vault-Token", token)
	if body != nil {
		req.Header.Set("Content-Type", "application/json")
	}
	response, err := v.client.Do(req)
	if err != nil {
		if ctx.Err() != nil {
			return nil, ctx.Err()
		}
		return nil, errors.New("VAULT_INPUT_REQUEST_FAILED")
	}
	return response, nil
}

// Publish creates a KV v2 entry with CAS zero. A retry succeeds only if Vault
// confirms the same value using the run's independent reader credential.
func (v *VaultRunInputs) Publish(ctx context.Context, ref, value, writer, reader string) error {
	if !validVaultInputValue(value) {
		return errors.New("VAULT_INPUT_VALUE_INVALID")
	}
	type options struct {
		CAS int `json:"cas"`
	}
	payload := struct {
		Options options           `json:"options"`
		Data    map[string]string `json:"data"`
	}{options{CAS: 0}, map[string]string{"value": value}}
	body, err := json.Marshal(payload)
	if err != nil {
		return errors.New("VAULT_INPUT_VALUE_INVALID")
	}
	defer clear(body)
	response, err := v.request(ctx, http.MethodPost, "data", ref, writer, body)
	if err != nil {
		return err
	}
	response.Body.Close()
	// KV v2 may report forbidden for create-only policy on a path already
	// present after an interrupted request. Readback still has to prove it.
	if response.StatusCode != http.StatusOK && response.StatusCode != http.StatusBadRequest && response.StatusCode != http.StatusForbidden {
		return errors.New("VAULT_INPUT_WRITE_FAILED")
	}
	confirmed, err := v.request(ctx, http.MethodGet, "data", ref, reader, nil)
	if err != nil {
		return err
	}
	defer confirmed.Body.Close()
	if confirmed.StatusCode != http.StatusOK {
		return errors.New("VAULT_INPUT_READBACK_FAILED")
	}
	var result struct {
		Data struct {
			Data map[string]string `json:"data"`
		} `json:"data"`
	}
	raw, err := io.ReadAll(io.LimitReader(confirmed.Body, 64*1024+1))
	defer clear(raw)
	if err != nil || len(raw) > 64*1024 || json.Unmarshal(raw, &result) != nil {
		return errors.New("VAULT_INPUT_READBACK_FAILED")
	}
	if len(result.Data.Data) != 1 || result.Data.Data["value"] != value {
		return errors.New("VAULT_INPUT_VALUE_CONFLICT")
	}
	return nil
}

func validVaultInputValue(value string) bool {
	return len(value) > 0 && len(value) <= 4096 && utf8.ValidString(value)
}

func (v *VaultRunInputs) matchesBinding(binding VaultApplyBinding) bool {
	return vaultRunSegment.MatchString(binding.ProjectIdentity) && vaultRunSegment.MatchString(binding.RunID) &&
		vaultRunSegment.MatchString(binding.ProviderDeployment) &&
		v.prefix == "platform-installer/inputs/"+binding.ProjectIdentity+"/"+binding.RunID+"/" &&
		vaultRunDigest.MatchString(binding.ProjectRevision) && vaultRunDigest.MatchString(binding.PlanFingerprint) &&
		vaultRunDigest.MatchString(binding.ExecutionManifestDigest)
}

// DeleteTemporaryCredential removes a run-owned infrastructure or registry
// credential. The caller must select it from the approved run and confirm its last use.
func (v *VaultRunInputs) DeleteTemporaryCredential(ctx context.Context, ref, cleanupToken string) error {
	if !temporaryVaultInput(v.inputs[ref]) {
		return errors.New("VAULT_INPUT_CLEANUP_PURPOSE_INVALID")
	}
	response, err := v.request(ctx, http.MethodDelete, "metadata", ref, cleanupToken, nil)
	if err != nil {
		return err
	}
	response.Body.Close()
	if response.StatusCode != http.StatusNoContent && response.StatusCode != http.StatusNotFound {
		return errors.New("VAULT_INPUT_CLEANUP_PENDING")
	}
	return nil
}

// Cleanup removes the approved temporary entries after the execution has stopped.
// The returned references are safe to record for retry. A partially completed
// cleanup can be retried with the same scope because deletion is idempotent.
func (v *VaultRunInputs) Cleanup(ctx context.Context, cleanupToken string) ([]string, error) {
	var candidates []string
	for ref, purpose := range v.inputs {
		if temporaryVaultInput(purpose) {
			candidates = append(candidates, ref)
		}
	}
	sort.Strings(candidates)
	var pending []string
	for _, ref := range candidates {
		if err := v.DeleteTemporaryCredential(ctx, ref, cleanupToken); err != nil {
			pending = append(pending, ref)
		}
	}
	if len(pending) > 0 {
		return pending, errors.New("VAULT_INPUT_CLEANUP_PENDING")
	}
	return nil, nil
}
