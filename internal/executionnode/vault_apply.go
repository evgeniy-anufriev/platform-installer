package executionnode

import (
	"context"
	"encoding/json"
	"errors"
	"slices"
	"sort"
)

// DescribeVaultApply binds the trusted node's active barrier to the approved
// descriptors before the workstation can authorize a write to Vault.
func (t OpenSSHTransport) DescribeVaultApply(ctx context.Context, node Node, binding VaultApplyBinding, approved []VaultRunInput) (*VaultRunInputs, error) {
	reply, err := t.runtimeProtocol(ctx, node, map[string]any{
		"apiVersion": "platform.installer/vault-apply-continuation/v1alpha1",
		"operation":  "DescribeVaultApply",
		"runId":      binding.RunID,
		"binding":    binding,
	})
	if err != nil {
		return nil, err
	}
	return vaultInputsFromBarrier(reply, binding, approved)
}

func vaultInputsFromBarrier(reply map[string]any, binding VaultApplyBinding, approved []VaultRunInput) (*VaultRunInputs, error) {
	return vaultInputsFromDescription(reply, binding, approved, "WAITING")
}

func vaultInputsFromDescription(reply map[string]any, binding VaultApplyBinding, approved []VaultRunInput, status string) (*VaultRunInputs, error) {
	invalid := errors.New("VAULT_APPLY_DESCRIPTION_INVALID")
	if !closedKeys(reply, "status", "binding", "mount", "endpoint", "caPEM", "requirements") {
		return nil, invalid
	}
	echo, ok := reply["binding"].(map[string]any)
	if !ok || !vaultBindingMatches(echo, binding) {
		return nil, invalid
	}
	var response struct {
		Status       string
		Mount        string
		Endpoint     string
		CAPEM        string
		Requirements []string
	}
	data, err := json.Marshal(reply)
	if err != nil || len(data) >= 64*1024 || json.Unmarshal(data, &response) != nil || response.Status != status {
		return nil, invalid
	}
	want := make([]string, len(approved))
	for i, input := range approved {
		want[i] = input.Reference
	}
	slices.Sort(want)
	if !slices.Equal(want, response.Requirements) {
		return nil, invalid
	}
	return NewVaultRunInputs(response.Endpoint, []byte(response.CAPEM), response.Mount, binding.ProjectIdentity, binding.RunID, approved)
}

func (t OpenSSHTransport) RecoverVaultApplyCleanup(ctx context.Context, node Node, binding VaultApplyBinding, approved []VaultRunInput, admin string) error {
	reply, err := t.runtimeProtocol(ctx, node, map[string]any{
		"apiVersion": "platform.installer/vault-apply-continuation/v1alpha1",
		"operation":  "DescribeVaultApplyCleanup", "runId": binding.RunID, "binding": binding,
	})
	if err != nil {
		return err
	}
	purposes, ok := reply["purposes"].(map[string]any)
	if !ok || len(purposes) != len(approved) {
		return errors.New("VAULT_APPLY_DESCRIPTION_INVALID")
	}
	for _, spec := range approved {
		if purposes[spec.Reference] != spec.Purpose {
			return errors.New("VAULT_APPLY_DESCRIPTION_INVALID")
		}
	}
	delete(reply, "purposes")
	inputs, err := vaultInputsFromDescription(reply, binding, approved, "STOPPED")
	if err != nil {
		return err
	}
	if _, err := inputs.Cleanup(ctx, admin); err != nil {
		return err
	}
	return inputs.removeApplyPolicies(ctx, admin, binding)
}

func vaultBindingMatches(echo map[string]any, binding VaultApplyBinding) bool {
	return closedKeys(echo, "runId", "projectIdentity", "projectRevision", "planFingerprint", "executionManifestDigest", "providerDeployment") &&
		echo["runId"] == binding.RunID && echo["projectIdentity"] == binding.ProjectIdentity &&
		echo["projectRevision"] == binding.ProjectRevision && echo["planFingerprint"] == binding.PlanFingerprint &&
		echo["executionManifestDigest"] == binding.ExecutionManifestDigest && echo["providerDeployment"] == binding.ProviderDeployment
}

func (t OpenSSHTransport) ContinueVaultApply(ctx context.Context, node Node, continuation VaultApplyContinuation) error {
	payload, err := json.Marshal(continuation)
	defer clear(payload)
	if err != nil || len(payload) >= 64*1024 || len(continuation.ReaderToken) > 4096 {
		return errors.New("VAULT_APPLY_CONTINUATION_INVALID")
	}
	reply, err := t.runtimeProtocol(ctx, node, map[string]any{
		"apiVersion":   "platform.installer/vault-apply-continuation/v1alpha1",
		"operation":    "ContinueVaultApply",
		"runId":        continuation.Binding.RunID,
		"continuation": continuation,
	})
	if err != nil {
		return err
	}
	if !closedKeys(reply, "runId", "status") || reply["runId"] != continuation.Binding.RunID || reply["status"] != "ACCEPTED" {
		return errors.New("VAULT_APPLY_CONTINUATION_RESPONSE_INVALID")
	}
	return nil
}

func (t OpenSSHTransport) VaultApplyAccepted(ctx context.Context, node Node, binding VaultApplyBinding) (bool, error) {
	reply, err := t.runtimeProtocol(ctx, node, map[string]any{
		"apiVersion": "platform.installer/vault-apply-continuation/v1alpha1",
		"operation":  "GetVaultApplyAcceptance", "runId": binding.RunID, "binding": binding,
	})
	if err != nil {
		return false, err
	}
	echo, ok := reply["binding"].(map[string]any)
	status, _ := reply["status"].(string)
	if !ok || !closedKeys(reply, "binding", "status") || !vaultBindingMatches(echo, binding) ||
		(status != "ACCEPTED" && status != "PENDING") {
		return false, errors.New("VAULT_APPLY_CONTINUATION_RESPONSE_INVALID")
	}
	return status == "ACCEPTED", nil
}

func (t OpenSSHTransport) ResolveVaultApplyStart(ctx context.Context, node Node, attempt ExecutionStartV2Request) (string, error) {
	if !validExecutionStartV2Request(attempt) {
		return "", errors.New("EXECUTION_START_INPUT_INVALID")
	}
	reply, err := t.runtimeProtocol(ctx, node, map[string]any{
		"apiVersion": "platform.installer/vault-apply-continuation/v1alpha1",
		"operation":  "ResolveVaultApplyStart", "attempt": startRequestBody(attempt),
	})
	if err != nil {
		return "", err
	}
	runID, ok := reply["runId"].(string)
	if !ok || !closedKeys(reply, "status", "startAttemptId", "runId") || reply["startAttemptId"] != attempt.StartAttemptID ||
		!(reply["status"] == "PENDING" && runID == "" || reply["status"] == "COMMITTED" && validRuntimeToken(runID)) {
		return "", errors.New("EXECUTION_START_RESPONSE_INVALID")
	}
	return runID, nil
}

// VaultApplyContinuation carries references and a scoped reader credential.
// It must only be sent over the trusted execution protocol, never in events.
type VaultApplyContinuation struct {
	Binding     VaultApplyBinding `json:"binding"`
	References  map[string]string `json:"references"`
	ReaderToken string            `json:"readerToken"`
}

// ContinueApply publishes exactly the approved values before sending Core a
// continuation. Repeating it is safe while the same authority is valid.
func (a *VaultRunAuthority) ContinueApply(ctx context.Context, binding VaultApplyBinding, values map[string]string, deliver func(context.Context, VaultApplyContinuation) error) error {
	if deliver == nil || !a.vault.matchesBinding(binding) || a.ReaderToken() == "" || len(values) != len(a.vault.inputs) {
		return errors.New("VAULT_APPLY_INPUTS_INVALID")
	}
	if a.binding != nil && *a.binding != binding {
		return errors.New("VAULT_APPLY_BINDING_CHANGED")
	}
	refs := make([]string, 0, len(values))
	for reference := range values {
		if a.vault.inputs[reference] == "" || !validVaultInputValue(values[reference]) {
			return errors.New("VAULT_APPLY_INPUTS_INVALID")
		}
		refs = append(refs, reference)
	}
	sort.Strings(refs)
	a.binding = &binding
	sources := make(map[string]string, len(refs))
	for _, ref := range refs {
		if err := a.Publish(ctx, ref, values[ref]); err != nil {
			return err
		}
		sources[ref] = a.vault.mount + "/data/" + a.vault.prefix + ref
	}
	return deliver(ctx, VaultApplyContinuation{Binding: binding, References: sources, ReaderToken: a.ReaderToken()})
}

// FinalizeApply requires the controller unit to have stopped. The run can
// already have a terminal event while Core still has files or a child process.
func (a *VaultRunAuthority) FinalizeApply(ctx context.Context, admin string, binding VaultApplyBinding, verifyStopped func(context.Context, VaultApplyBinding) error) ([]string, error) {
	if a.binding == nil || *a.binding != binding || verifyStopped == nil {
		return nil, errors.New("VAULT_APPLY_STILL_ACTIVE")
	}
	if err := verifyStopped(ctx, binding); err != nil {
		return nil, err
	}
	if !a.cleaned {
		pending, err := a.Cleanup(ctx)
		if err != nil {
			return pending, err
		}
		a.cleaned = true
	}
	return nil, a.Revoke(ctx, admin)
}

func (t OpenSSHTransport) CheckVaultApplyStopped(ctx context.Context, node Node, binding VaultApplyBinding) error {
	reply, err := t.runtimeProtocol(ctx, node, map[string]any{
		"apiVersion": "platform.installer/vault-apply-continuation/v1alpha1",
		"operation":  "CheckVaultApplyStopped",
		"runId":      binding.RunID,
		"binding":    binding,
	})
	if err != nil {
		return err
	}
	echo, ok := reply["binding"].(map[string]any)
	if !ok || !closedKeys(reply, "binding", "status") || reply["status"] != "STOPPED" ||
		!vaultBindingMatches(echo, binding) {
		return errors.New("VAULT_APPLY_STOP_RESPONSE_INVALID")
	}
	return nil
}
