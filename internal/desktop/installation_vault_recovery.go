package desktop

import (
	"bytes"
	"encoding/json"
	"errors"
	"io"
	"strings"

	"platform-installer/internal/executionnode"
	"platform-installer/internal/runtimesecret"
	"platform-installer/internal/secretfiles"
)

type localVaultApply struct {
	Binding    executionnode.VaultApplyBinding        `json:"binding"`
	Providers  []executionnode.VaultApplyProvider     `json:"providers"`
	Ciphertext []byte                                 `json:"ciphertext,omitempty"`
	Attempt    *executionnode.ExecutionStartV2Request `json:"attempt,omitempty"`
	Cleanup    map[string]bool                        `json:"cleanup,omitempty"`
}

type vaultRecoveryValues struct {
	Binding   executionnode.VaultApplyBinding `json:"binding"`
	HostKey   string                          `json:"hostKey"`
	PlanID    string                          `json:"planId"`
	Providers []vaultRecoveryProvider         `json:"providers"`
}

type vaultRecoveryProvider struct {
	Deployment string            `json:"deployment"`
	Values     map[string][]byte `json:"values"`
	Admin      []byte            `json:"admin,omitempty"`
}

func (v *localVaultApply) valid(record localRunRecord) bool {
	if v.Binding.ProjectIdentity != record.ProjectID || v.Binding.ProjectRevision != record.ProjectRevision ||
		v.Binding.RunID != "" || v.Binding.ProviderDeployment != "" ||
		!strings.HasPrefix(v.Binding.PlanFingerprint, "sha256:") ||
		!strings.HasPrefix(v.Binding.ExecutionManifestDigest, "sha256:") ||
		len(v.Ciphertext) > secretfiles.MaxEncryptedBytes || len(v.Providers) < 1 || len(v.Providers) > 16 {
		return false
	}
	return v.Attempt == nil || (v.Attempt.ProjectIdentity == record.ProjectID &&
		v.Attempt.ProjectRevision == record.ProjectRevision && v.Attempt.PlanFingerprint == v.Binding.PlanFingerprint &&
		v.Attempt.ExecutionManifestDigest == v.Binding.ExecutionManifestDigest)
}

func (a *App) encryptVaultRecovery(binding runtimesecret.Binding, record localRunRecord, state *installationVaultApply) (*localVaultApply, error) {
	recovery := &localVaultApply{Binding: state.binding, Providers: state.plan.VaultApplyProviders()}
	payload := vaultRecoveryValues{Binding: state.binding, HostKey: record.HostKeyFingerprint, PlanID: record.PlanID}
	for _, provider := range recovery.Providers {
		item := state.inputs[provider.ProviderDeployment]
		payload.Providers = append(payload.Providers, vaultRecoveryProvider{
			Deployment: provider.ProviderDeployment, Values: item.values, Admin: item.admin,
		})
	}
	raw, err := json.Marshal(payload)
	defer clear(raw)
	if err != nil {
		return nil, secretfiles.ErrFile
	}
	err = a.secrets.WithOutputEncryptionPassword(binding, func(password []byte) error {
		recovery.Ciphertext, err = secretfiles.Encrypt(password, raw)
		return err
	})
	if err != nil {
		return nil, err
	}
	return recovery, nil
}

func (a *App) decryptVaultRecovery(record localRunRecord, binding runtimesecret.Binding) (*installationVaultApply, error) {
	recovery := record.Vault
	result := &installationVaultApply{binding: recovery.Binding, inputs: make(map[string]*installationVaultInput),
		copyRemoved: len(recovery.Ciphertext) == 0}
	for _, spec := range recovery.Providers {
		result.inputs[spec.ProviderDeployment] = &installationVaultInput{
			provider: spec, cleanup: recovery.Cleanup[spec.ProviderDeployment],
		}
	}
	if len(recovery.Ciphertext) == 0 {
		_ = a.secrets.WithTargetCredential(binding, func(credential runtimesecret.TargetCredential) error {
			for _, item := range result.inputs {
				item.setAdminFromCredential(credential)
			}
			return nil
		})
		return result, nil
	}
	err := a.secrets.WithOutputEncryptionPassword(binding, func(password []byte) error {
		raw, err := secretfiles.Decrypt(password, recovery.Ciphertext, secretfiles.MaxEncryptedBytes)
		if err != nil {
			return err
		}
		defer clear(raw)
		decoder := json.NewDecoder(bytes.NewReader(raw))
		decoder.DisallowUnknownFields()
		var payload vaultRecoveryValues
		decoded := decoder.Decode(&payload)
		defer func() {
			for _, entry := range payload.Providers {
				clear(entry.Admin)
				for _, value := range entry.Values {
					clear(value)
				}
			}
		}()
		var extra any
		if decoded != nil || !errors.Is(decoder.Decode(&extra), io.EOF) ||
			payload.Binding != recovery.Binding || payload.HostKey != record.HostKeyFingerprint ||
			payload.PlanID != record.PlanID || len(payload.Providers) != len(result.inputs) {
			return secretfiles.ErrFile
		}
		for _, entry := range payload.Providers {
			item := result.inputs[entry.Deployment]
			if item == nil || item.values != nil || len(entry.Values) != len(item.provider.Inputs) {
				return secretfiles.ErrFile
			}
			item.values = make(map[string][]byte, len(entry.Values))
			item.admin = bytes.Clone(entry.Admin)
			for _, input := range item.provider.Inputs {
				if len(entry.Values[input.Reference]) == 0 {
					return secretfiles.ErrFile
				}
				item.values[input.Reference] = bytes.Clone(entry.Values[input.Reference])
			}
		}
		return nil
	})
	if err != nil {
		result.clear()
		return nil, err
	}
	return result, nil
}

func (a *App) refreshVaultCleanupAdmin(binding runtimesecret.Binding, item *installationVaultInput) {
	a.secrets.WithPendingVaultAdminToken(binding, item.provider.ProviderDeployment, func(token []byte) {
		if !bytes.Equal(item.admin, token) {
			clear(item.admin)
			item.admin = bytes.Clone(token)
		}
	})
}

func (a *App) updateVaultRecovery(captured installationStartContext, runID string, update func(*localVaultApply)) error {
	a.editMu.Lock()
	defer a.editMu.Unlock()
	return withLocalRunRecordLock(a.localRunRecordRoot, captured.root, captured.projectID, func(record *localRunRecord) error {
		if record == nil || record.RunID != runID || record.Vault == nil ||
			record.Vault.Binding != captured.vault.binding || record.NodeID != captured.nodeID {
			return errors.New("LOCAL_RUN_RECORD_CHANGED")
		}
		update(record.Vault)
		return writeLocalRunRecord(a.localRunRecordRoot, *record)
	})
}
