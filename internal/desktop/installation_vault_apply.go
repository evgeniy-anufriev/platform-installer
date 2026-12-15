package desktop

import (
	"bytes"
	"context"
	"errors"

	"platform-installer/internal/executionnode"
	"platform-installer/internal/runtimesecret"
	"platform-installer/internal/secretfiles"
	"platform-installer/internal/secretoutputwire"
)

type installationVaultInput struct {
	provider executionnode.VaultApplyProvider
	values   map[string][]byte
	admin    []byte
	session  *executionnode.VaultApplySession
	pending  bool
	cleanup  bool
	accepted bool
}

type installationVaultApply struct {
	plan        executionnode.DeploymentPlan
	binding     executionnode.VaultApplyBinding
	inputs      map[string]*installationVaultInput
	copyRemoved bool
}

func (a *App) captureVaultApply(binding runtimesecret.Binding, plan executionnode.DeploymentPlan) (*installationVaultApply, error) {
	providers := plan.VaultApplyProviders()
	if len(providers) == 0 {
		return nil, nil
	}
	result := &installationVaultApply{plan: plan, binding: plan.VaultBinding("", ""), inputs: make(map[string]*installationVaultInput, len(providers))}
	err := a.secrets.WithTargetCredential(binding, func(credential runtimesecret.TargetCredential) error {
		for _, provider := range providers {
			item := &installationVaultInput{provider: provider, values: make(map[string][]byte, len(provider.Inputs))}
			result.inputs[provider.ProviderDeployment] = item
			for _, input := range provider.Inputs {
				value := credential.RuntimeSecretValues[input.Reference]
				if input.Purpose == "PKI_STORE_PASSWORD" {
					value = credential.PKIStorePassword
				}
				if len(value) == 0 {
					return errors.New("VAULT_APPLY_INPUTS_INVALID")
				}
				item.values[input.Reference] = bytes.Clone(value)
			}
			item.setAdminFromCredential(credential)
			if provider.RequiresExistingAdmin {
				a.refreshVaultCleanupAdmin(binding, item)
				if len(item.admin) == 0 {
					return errors.New("VAULT_APPLY_EXISTING_ADMIN_REQUIRED")
				}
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

func (item *installationVaultInput) setAdminFromCredential(credential runtimesecret.TargetCredential) {
	if item.provider.AdminReference != "" {
		item.admin = bytes.Clone(credential.RuntimeSecretValues[item.provider.AdminReference])
	}
	if len(item.admin) != 0 {
		return
	}
	for _, input := range credential.RuntimeSecretInputs {
		if input.Purpose == "SERVICE_ADMIN_TOKEN" && input.ServiceDeployment == item.provider.ProviderDeployment {
			item.admin = bytes.Clone(input.Value)
			return
		}
	}
}

func (v *installationVaultApply) clear() {
	if v == nil {
		return
	}
	for _, item := range v.inputs {
		item.clearValues()
		clear(item.admin)
		item.admin = nil
	}
}

func (item *installationVaultInput) clearValues() {
	for ref, value := range item.values {
		clear(value)
		delete(item.values, ref)
	}
}

func (v *installationVaultApply) observe(event executionnode.ExecutionEvent) {
	if v != nil && event.EventType == "DIAGNOSTIC" && event.SafeMessage == "diagnostic: VAULT_APPLY_INPUTS_REQUIRED" {
		if item := v.inputs[event.ServiceDeployment]; item != nil && len(item.values) != 0 {
			item.pending = true
		}
	}
}

func (item *installationVaultInput) bindingFor(v *installationVaultApply, runID string) executionnode.VaultApplyBinding {
	scope := v.binding
	scope.RunID, scope.ProviderDeployment = runID, item.provider.ProviderDeployment
	return scope
}

func (v *installationVaultApply) advance(ctx context.Context, a *App, binding *executionNodeBinding, captured installationStartContext, runID string) {
	if v == nil {
		return
	}
	client, ok := binding.reader.transport.(executionnode.VaultApplyClient)
	if !ok {
		return
	}
	for provider, item := range v.inputs {
		if !item.pending || ctx.Err() != nil {
			continue
		}
		scope := item.bindingFor(v, runID)
		if client, ok := binding.reader.transport.(interface {
			VaultApplyAccepted(context.Context, executionnode.Node, executionnode.VaultApplyBinding) (bool, error)
		}); ok {
			accepted, err := client.VaultApplyAccepted(ctx, binding.node, scope)
			if err != nil {
				continue
			}
			if accepted {
				item.pending, item.accepted = false, true
				item.clearValues()
				continue
			}
		}
		if len(item.admin) == 0 {
			token, err := freshVaultApplyToken(ctx, binding, captured, runID, provider)
			if err != nil {
				continue
			}
			item.admin = token
		}
		if item.session == nil {
			session, err := executionnode.NewVaultApplySession(client, binding.node, scope, item.provider.Inputs)
			if err != nil {
				continue
			}
			item.session = session
		}
		if !item.cleanup {
			err := a.updateVaultRecovery(captured, runID, func(record *localVaultApply) {
				if record.Cleanup == nil {
					record.Cleanup = map[string]bool{}
				}
				record.Cleanup[provider] = true
			})
			if err != nil {
				continue
			}
			item.cleanup = true
		}
		values := make(map[string]string, len(item.values))
		for key, value := range item.values {
			values[key] = string(value)
		}
		err := item.session.Continue(ctx, string(item.admin), values)
		clear(values)
		if err == nil {
			item.pending, item.accepted = false, true
			item.clearValues()
		}
	}
	if v.copyRemoved {
		return
	}
	for _, item := range v.inputs {
		if !item.accepted {
			return
		}
	}
	v.copyRemoved = a.updateVaultRecovery(captured, runID, func(record *localVaultApply) {
		record.Ciphertext = nil
	}) == nil
}

func (v *installationVaultApply) finalize(ctx context.Context, a *App, binding *executionNodeBinding, captured installationStartContext, runID string) bool {
	if v == nil {
		return true
	}
	complete := true
	for provider, item := range v.inputs {
		if !item.cleanup {
			continue
		}
		if !item.resolveCleanupAdmin(ctx, a, binding, captured, runID) {
			complete = false
			continue
		}
		var err error
		if item.session != nil {
			err = item.session.Finalize(ctx, string(item.admin))
		}
		if item.session == nil || err != nil {
			cleaner, ok := binding.reader.transport.(interface {
				RecoverVaultApplyCleanup(context.Context, executionnode.Node, executionnode.VaultApplyBinding, []executionnode.VaultRunInput, string) error
			})
			if !ok {
				complete = false
				continue
			}
			err = cleaner.RecoverVaultApplyCleanup(ctx, binding.node, item.bindingFor(v, runID), item.provider.Inputs, string(item.admin))
		}
		if err != nil || a.updateVaultRecovery(captured, runID, func(record *localVaultApply) {
			delete(record.Cleanup, provider)
		}) != nil {
			complete = false
			continue
		}
		item.cleanup = false
	}
	return complete
}

func (item *installationVaultInput) resolveCleanupAdmin(ctx context.Context, a *App, binding *executionNodeBinding, captured installationStartContext, runID string) bool {
	a.refreshVaultCleanupAdmin(runtimesecret.Binding{Root: captured.root, ID: captured.projectID}, item)
	if len(item.admin) == 0 {
		item.admin, _ = freshVaultApplyToken(ctx, binding, captured, runID, item.provider.ProviderDeployment)
	}
	return len(item.admin) != 0
}

// Read the proven current-run bootstrap package without acknowledging it.
func freshVaultApplyToken(ctx context.Context, binding *executionNodeBinding, captured installationStartContext, runID, provider string) ([]byte, error) {
	client, ok := binding.reader.transport.(secretOutputDeliveryClient)
	if !ok {
		return nil, errors.New("VAULT_APPLY_ADMIN_TOKEN_UNAVAILABLE")
	}
	var cursor *string
	for i := 0; i < 128; i++ {
		list, err := client.ListPendingSecretOutputs(ctx, binding.node, captured.runtime.BundleDigest, captured.projectID, 32, cursor)
		if err != nil {
			return nil, err
		}
		for _, item := range list.Packages {
			if item.SourceRunID != runID || item.DeploymentID != provider || item.ProjectID != captured.projectID ||
				item.RuntimeDigest != captured.runtime.BundleDigest {
				continue
			}
			frame, err := client.FetchSecretOutput(ctx, binding.node, item.RuntimeDigest, item.ProjectID, item.PackageID, item.Generation)
			if err != nil {
				return nil, err
			}
			defer clear(frame)
			expected := secretoutputwire.Binding{ProjectID: item.ProjectID, DeploymentID: provider,
				PackageID: item.PackageID, SourceRunID: runID, RuntimeDigest: item.RuntimeDigest, Generation: item.Generation}
			var token []byte
			err = secretoutputwire.Consume(bytes.NewReader(frame), expected, func(admin, _ []byte) error {
				parsed, err := secretfiles.ReadVaultInput(secretfiles.PurposeAdminToken, admin, nil)
				if err != nil {
					return err
				}
				token = parsed.Token
				return nil
			})
			if err != nil {
				clear(token)
				return nil, err
			}
			return token, nil
		}
		if list.NextCursor == nil || *list.NextCursor == "" || cursor != nil && *cursor == *list.NextCursor {
			break
		}
		cursor = list.NextCursor
	}
	return nil, errors.New("VAULT_APPLY_ADMIN_TOKEN_UNAVAILABLE")
}
