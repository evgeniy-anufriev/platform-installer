package executionnode

import (
	"context"
	"errors"
	"time"
)

// VaultApplyClient is the trusted continuation channel. Secret values are
// sent by VaultRunAuthority directly to Vault, outside this interface.
type VaultApplyClient interface {
	DescribeVaultApply(context.Context, Node, VaultApplyBinding, []VaultRunInput) (*VaultRunInputs, error)
	ContinueVaultApply(context.Context, Node, VaultApplyContinuation) error
	CheckVaultApplyStopped(context.Context, Node, VaultApplyBinding) error
}

// VaultApplySession owns one provider's authority through terminal cleanup.
// The run observer calls it serially and supplies the administrative token
// only while issuing or revoking the restricted authority.
type VaultApplySession struct {
	client    VaultApplyClient
	node      Node
	binding   VaultApplyBinding
	inputs    []VaultRunInput
	authority *VaultRunAuthority
	issued    bool
	continued bool
	finalized bool
}

func NewVaultApplySession(client VaultApplyClient, node Node, binding VaultApplyBinding, inputs []VaultRunInput) (*VaultApplySession, error) {
	if client == nil || !vaultRunSegment.MatchString(binding.RunID) ||
		!vaultRunSegment.MatchString(binding.ProjectIdentity) || !vaultRunSegment.MatchString(binding.ProviderDeployment) ||
		!vaultRunDigest.MatchString(binding.ProjectRevision) || !vaultRunDigest.MatchString(binding.PlanFingerprint) ||
		!vaultRunDigest.MatchString(binding.ExecutionManifestDigest) || len(inputs) == 0 || len(inputs) > 512 {
		return nil, errors.New("VAULT_APPLY_SCOPE_INVALID")
	}
	return &VaultApplySession{client: client, node: node, binding: binding, inputs: append([]VaultRunInput(nil), inputs...)}, nil
}

func (s *VaultApplySession) Continue(ctx context.Context, admin string, values map[string]string) error {
	if s.finalized {
		return errors.New("VAULT_APPLY_ALREADY_FINALIZED")
	}
	if s.continued {
		return nil
	}
	if !s.issued {
		if s.authority != nil {
			// No continuation was sent with a partially issued authority.
			if err := s.authority.Revoke(ctx, admin); err != nil {
				return err
			}
			s.authority = nil
		}
		inputs, err := s.client.DescribeVaultApply(ctx, s.node, s.binding, s.inputs)
		if err != nil {
			return err
		}
		s.authority, err = inputs.issueAuthority(ctx, admin, 4*time.Hour, vaultApplyPolicyPrefix(s.binding))
		if err != nil {
			return err
		}
		s.issued = true
	}
	if err := s.authority.ContinueApply(ctx, s.binding, values, func(ctx context.Context, continuation VaultApplyContinuation) error {
		return s.client.ContinueVaultApply(ctx, s.node, continuation)
	}); err != nil {
		return err
	}
	s.continued = true
	return nil
}

func (s *VaultApplySession) Finalize(ctx context.Context, admin string) error {
	if s.finalized || s.authority == nil {
		return nil
	}
	checkStopped := func(ctx context.Context, binding VaultApplyBinding) error {
		return s.client.CheckVaultApplyStopped(ctx, s.node, binding)
	}
	if s.authority.binding == nil {
		if err := checkStopped(ctx, s.binding); err != nil {
			return err
		}
		if err := s.authority.Revoke(ctx, admin); err != nil {
			return err
		}
	} else if _, err := s.authority.FinalizeApply(ctx, admin, s.binding, checkStopped); err != nil {
		return err
	}
	s.finalized = true
	return nil
}

type VaultApplyProvider struct {
	ProviderDeployment    string
	AdminReference        string
	RequiresExistingAdmin bool
	Inputs                []VaultRunInput
}

func (p *DeploymentPlan) bindVaultApply(value any) error {
	invalid := errors.New("DEPLOYMENT_PLAN_VAULT_ROUTING_INVALID")
	raw, ok := value.([]any)
	if !ok || len(raw) == 0 || len(raw) > 16 {
		return invalid
	}
	required := make(map[string]string, len(p.RequiredCredentials))
	for _, item := range p.RequiredCredentials {
		required[item.RequirementRef] = item.Purpose
	}
	seenProviders, seenInputs := map[string]bool{}, map[string]bool{}
	providers := make([]VaultApplyProvider, 0, len(raw))
	for _, entry := range raw {
		row, ok := entry.(map[string]any)
		if !ok || (!closedKeys(row, "providerDeployment", "adminReference", "inputs", "requiresExistingAdmin") &&
			!closedKeys(row, "providerDeployment", "adminReference", "inputs")) {
			return invalid
		}
		name, _ := row["providerDeployment"].(string)
		admin, adminOK := row["adminReference"].(string)
		values, ok := row["inputs"].([]any)
		if !ok || len(values) == 0 || len(values) > 512 || !vaultRunSegment.MatchString(name) ||
			seenProviders[name] || !adminOK || (admin != "" && required[admin] != "APPLICATION_VAULT_ADMIN_TOKEN") {
			return invalid
		}
		seenProviders[name] = true
		requiresExistingAdmin := false
		if raw, present := row["requiresExistingAdmin"]; present {
			var valid bool
			requiresExistingAdmin, valid = raw.(bool)
			if !valid {
				return invalid
			}
		}
		provider := VaultApplyProvider{ProviderDeployment: name, AdminReference: admin, RequiresExistingAdmin: requiresExistingAdmin}
		for _, rawInput := range values {
			input, ok := rawInput.(map[string]any)
			if !ok || !closedKeys(input, "reference", "purpose") {
				return invalid
			}
			ref, _ := input["reference"].(string)
			purpose, _ := input["purpose"].(string)
			if !vaultRunSegment.MatchString(ref) || seenInputs[ref] || required[ref] != purpose {
				return invalid
			}
			switch purpose {
			case "SERVICE_PASSWORD", "PKI_STORE_PASSWORD", "APPLICATION_SECRET", "APPLICATION_REGISTRY_USERNAME", "APPLICATION_REGISTRY_PASSWORD":
			default:
				return invalid
			}
			seenInputs[ref] = true
			provider.Inputs = append(provider.Inputs, VaultRunInput{Reference: ref, Purpose: purpose})
		}
		providers = append(providers, provider)
	}
	p.vaultApply = providers
	return nil
}

func (p DeploymentPlan) vaultRoutes(reference string) bool {
	for _, provider := range p.vaultApply {
		for _, input := range provider.Inputs {
			if input.Reference == reference {
				return true
			}
		}
	}
	return false
}

func (p DeploymentPlan) VaultApplyProviders() []VaultApplyProvider {
	result := make([]VaultApplyProvider, len(p.vaultApply))
	for i, provider := range p.vaultApply {
		result[i] = provider
		result[i].Inputs = append([]VaultRunInput(nil), provider.Inputs...)
	}
	return result
}

func (p DeploymentPlan) VaultBinding(runID, provider string) VaultApplyBinding {
	return VaultApplyBinding{
		RunID: runID, ProjectIdentity: p.ProjectIdentity, ProjectRevision: p.ProjectRevision,
		PlanFingerprint: p.PlanFingerprint, ExecutionManifestDigest: p.executionManifestDigest,
		ProviderDeployment: provider,
	}
}
