package desktop

import (
	"errors"
	"fmt"
	"sort"
	"strings"
	"time"
	"unicode"

	"platform-installer/internal/executionnode"
	"platform-installer/internal/installer"
	"platform-installer/internal/runtimesecret"
	"platform-installer/internal/secretfiles"
)

const maxInstallationPlanFindings = 64

// InstallationPlanOperation is the only UI-02B mutation response. Its plan is
// a bounded projection of a Core-owned PlanRecord, never a portable project
// document or a Start authorization. A run may retain it as display evidence.
type InstallationPlanOperation struct {
	Status string                `json:"status"`
	Plan   *InstallationPlanView `json:"plan,omitempty"`
	Error  *ProjectOpenError     `json:"error,omitempty"`
}

type InstallationPlanRequest struct {
	SkipServiceDeployments   []string                    `json:"skipServiceDeployments"`
	SkipApplicationLibraries []string                    `json:"skipApplicationLibraries"`
	SkipInfrastructureVerify bool                        `json:"skipInfrastructureVerify"`
	ExecutionMode            executionnode.ExecutionMode `json:"executionMode"`
	DeploymentOrder          []string                    `json:"deploymentOrder"`
	ApplicationLibraryOrder  []string                    `json:"applicationLibraryOrder"`
	ApplicationVaultSources  map[string]string           `json:"applicationVaultSources"`
}

type InstallationPlanView struct {
	SkipServiceDeployments                []string                                  `json:"skipServiceDeployments"`
	SkipApplicationLibraries              []string                                  `json:"skipApplicationLibraries"`
	SkipInfrastructureVerify              bool                                      `json:"skipInfrastructureVerify"`
	ExecutionMode                         executionnode.ExecutionMode               `json:"executionMode"`
	InfrastructureVerification            *executionnode.InfrastructureVerification `json:"infrastructureVerification,omitempty"`
	InfrastructureObservedAt              string                                    `json:"infrastructureObservedAt,omitempty"`
	InfrastructureCacheWarning            bool                                      `json:"infrastructureCacheWarning,omitempty"`
	ID                                    string                                    `json:"id"`
	Status                                string                                    `json:"status"`
	ProjectRevision                       string                                    `json:"projectRevision"`
	PlanFingerprint                       string                                    `json:"planFingerprint"`
	ExecutionNodeID                       string                                    `json:"executionNodeId"`
	Runtime                               InstallationRuntimeBinding                `json:"runtime"`
	ExpiresAt                             string                                    `json:"expiresAt"`
	Approved                              bool                                      `json:"approved"`
	Acknowledgements                      []InstallationAcknowledgement             `json:"acknowledgements"`
	Phases                                []InstallationPlanPhase                   `json:"phases"`
	Findings                              []InstallationPlanFinding                 `json:"findings,omitempty"`
	PKIStorePasswordRequired              bool                                      `json:"pkiStorePasswordRequired"`
	SecretOutputEncryptionRequired        bool                                      `json:"secretOutputEncryptionRequired"`
	SecretOutputEncryptionPasswordPresent bool                                      `json:"secretOutputEncryptionPasswordPresent"`
}

type InstallationRuntimeBinding struct {
	BundleDigest  string `json:"bundleDigest"`
	CoreVersion   string `json:"coreVersion"`
	CatalogDigest string `json:"catalogDigest"`
	Protocol      string `json:"protocol"`
}

type InstallationAcknowledgement struct {
	Code    string `json:"code"`
	Summary string `json:"summary"`
}

type InstallationPlanPhase struct {
	ID      string                   `json:"id"`
	Order   int                      `json:"order"`
	Actions []InstallationPlanAction `json:"actions"`
}

type InstallationPlanAction struct {
	ID                string                                 `json:"id"`
	Type              string                                 `json:"type"`
	ServiceDeployment string                                 `json:"serviceDeployment,omitempty"`
	Targets           []string                               `json:"targets"`
	DependsOn         []string                               `json:"dependsOn"`
	Mutating          bool                                   `json:"mutating"`
	Reboot            string                                 `json:"reboot"`
	Summary           string                                 `json:"summary"`
	ProgressSteps     []executionnode.DeploymentProgressStep `json:"progressSteps,omitempty"`
}

type InstallationPlanFinding struct {
	Code        string `json:"code"`
	SafeMessage string `json:"safeMessage"`
}

func (a *App) CreateInstallationPlan(deploymentOrder []string) InstallationPlanOperation {
	return a.createInstallationPlan(InstallationPlanRequest{DeploymentOrder: deploymentOrder})
}

func (a *App) CreateInstallationPlanForMode(request InstallationPlanRequest) InstallationPlanOperation {
	if request.ExecutionMode != executionnode.FullProject && request.ExecutionMode != executionnode.ApplicationLibrariesOnly && request.ExecutionMode != executionnode.InfrastructureVerifyOnly {
		return installationPlanFailure(errors.New("DEPLOYMENT_PLAN_INPUT_INVALID"))
	}
	return a.createInstallationPlan(request)
}

func (a *App) createInstallationPlan(request InstallationPlanRequest) InstallationPlanOperation {
	a.editMu.Lock()
	defer a.editMu.Unlock()
	a.reconcileEditSessionLocked()
	if a.current.Status != "OPEN" || a.current.Root == "" || a.current.Project == nil || a.current.Project.ID == "" {
		return installationPlanFailure(errors.New("PROJECT_NOT_OPEN"))
	}
	if a.activeSession != "" {
		return installationPlanFailure(errors.New("PROJECT_CHANGES_UNSAVED"))
	}
	if a.execution.context.Status != "READY" {
		return installationPlanFailure(errors.New("EXECUTION_NODE_READY_REQUIRED"))
	}
	binding, err := a.resolveSelectedExecutionNodeBindingLocked()
	if err != nil || binding.plans == nil {
		if err == nil {
			err = errors.New("EXECUTION_NODE_BINDING_REQUIRED")
		}
		return installationPlanFailure(err)
	}
	revision, err := installer.ProjectRevision(a.current.Root)
	if err != nil {
		return installationPlanFailure(errors.New("PROJECT_REVISION_UNAVAILABLE"))
	}
	// Offline image preparation and target-free Core planning can each take
	// several minutes when a bundle carries large application images.
	ctx, cancel := a.operationContext(10 * time.Minute)
	defer cancel()
	ctx = executionnode.WithImagePreparationCredentials(ctx, a.imagePreparationCredentialsLocked)
	ctx = executionnode.WithServiceSelection(executionnode.WithApplicationLibrarySelection(ctx, request.SkipApplicationLibraries), request.SkipServiceDeployments)
	var record executionnode.PlanRecord
	if request.ExecutionMode == "" {
		record, err = binding.plans.CreatePlanWithOrder(ctx, binding.node, a.current.Root, binding.reader.runtimeRelease, request.DeploymentOrder)
	} else if request.ApplicationLibraryOrder != nil {
		record, err = binding.plans.CreatePlanForModeWithLibraryOrder(ctx, binding.node, a.current.Root, binding.reader.runtimeRelease, request.DeploymentOrder, request.ApplicationLibraryOrder, request.ExecutionMode, request.ApplicationVaultSources, request.SkipInfrastructureVerify)
	} else {
		record, err = binding.plans.CreatePlanForMode(ctx, binding.node, a.current.Root, binding.reader.runtimeRelease, request.DeploymentOrder, request.ExecutionMode, request.ApplicationVaultSources, request.SkipInfrastructureVerify)
	}
	if err != nil {
		// A rejected plan (for example, a missing registry password) is not
		// evidence that the trusted Execution Node or session inputs changed.
		// Recheck the existing identity/trust guards instead of revoking them
		// for every planning failure and erasing unrelated pending secrets.
		if bindingErr := a.revalidateBindingBeforePublicationLocked(binding); bindingErr != nil {
			return installationPlanFailure(bindingErr)
		}
		return installationPlanFailure(err)
	}
	if err := a.revalidateBindingBeforePublicationLocked(binding); err != nil {
		return installationPlanFailure(err)
	}
	if !installationPlanMatches(record, a.current.Project.ID, revision, binding) {
		return installationPlanFailure(errors.New("PROJECT_REVISION_CHANGED"))
	}
	a.installationPlanID = record.ID
	view, err := installationPlanView(record, binding)
	if err != nil {
		a.installationPlanID = ""
		return installationPlanFailure(err)
	}
	if record.Plan.InfrastructureVerification != nil {
		observedAt := record.CreatedAt.UTC()
		view.InfrastructureObservedAt = observedAt.Format(time.RFC3339Nano)
		view.InfrastructureCacheWarning = cacheInfrastructurePlan(a.infrastructureVerificationRoot, a.current.Root, binding.node, record.Plan, observedAt) != nil
	}
	view.SecretOutputEncryptionRequired = a.secretOutputEncryptionRequiredLocked() || len(record.Plan.VaultApplyProviders()) != 0
	view.SecretOutputEncryptionPasswordPresent = a.secretOutputEncryptionPasswordPresentLocked()
	return InstallationPlanOperation{Status: installationPlanStateFor(record), Plan: &view}
}

func (a *App) GetInstallationPlan(planID string) InstallationPlanOperation {
	a.editMu.Lock()
	defer a.editMu.Unlock()
	return a.getInstallationPlanLocked(planID)
}

func (a *App) ApproveInstallationPlan(planID string, acknowledgements []string) InstallationPlanOperation {
	a.editMu.Lock()
	defer a.editMu.Unlock()
	if planID == "" || planID != a.installationPlanID {
		return installationPlanFailure(errors.New("INSTALLATION_PLAN_NOT_FOUND"))
	}
	binding, err := a.resolveSelectedExecutionNodeBindingLocked()
	if err != nil || binding.plans == nil {
		return installationPlanFailure(errors.New("EXECUTION_NODE_BINDING_REQUIRED"))
	}
	record, err := binding.plans.GetPlan(planID)
	if err != nil {
		a.installationPlanID = ""
		return installationPlanFailure(err)
	}
	if a.current.Status != "OPEN" || a.current.Root == "" || a.current.Project == nil {
		a.installationPlanID = ""
		return installationPlanFailure(errors.New("PLAN_STALE"))
	}
	revision, revisionErr := installer.ProjectRevision(a.current.Root)
	if revisionErr != nil || !installationPlanMatches(record, a.current.Project.ID, revision, binding) {
		a.installationPlanID = ""
		return installationPlanFailure(errors.New("PLAN_STALE"))
	}
	view, viewErr := installationPlanView(record, binding)
	if viewErr != nil {
		return installationPlanFailure(viewErr)
	}
	view.SecretOutputEncryptionRequired = a.secretOutputEncryptionRequiredLocked() || len(record.Plan.VaultApplyProviders()) != 0
	view.SecretOutputEncryptionPasswordPresent = a.secretOutputEncryptionPasswordPresentLocked()
	approvalFailure := func(err *ProjectOpenError) InstallationPlanOperation {
		return InstallationPlanOperation{Status: installationPlanStateFor(record), Plan: &view, Error: err}
	}
	if record.Plan.Status == "EXECUTABLE" {
		// Reuse confirmed pins locally; probing SSH remains an explicit server action.
		if _, err := a.approvedTargetKeysForPlanLocked(record.Plan); err != nil {
			code := projectErrorCode(err)
			return approvalFailure(&ProjectOpenError{Code: code, Message: projectErrorMessage(code)})
		}
	}
	if view.SecretOutputEncryptionRequired {
		credentialBinding, bindingErr := a.credentialBindingLocked()
		if bindingErr != nil || !a.secrets.HasOutputEncryptionPassword(credentialBinding) {
			code := "SECRET_OUTPUT_ENCRYPTION_PASSWORD_REQUIRED"
			return approvalFailure(&ProjectOpenError{Code: code, Message: projectErrorMessage(code)})
		}
	}
	missing, secretErr := a.missingInstallationSecretsLocked(record.Plan, false)
	if secretErr != nil {
		return approvalFailure(secretErr)
	}
	if len(missing) > 0 {
		return approvalFailure(missingInstallationSecretsError(missing))
	}
	if err := binding.plans.ApprovePlan(planID, append([]string(nil), acknowledgements...)); err != nil {
		code := projectErrorCode(err)
		return approvalFailure(&ProjectOpenError{Code: code, Message: projectErrorMessage(code)})
	}
	// editMu still protects this operation's checked project/runtime binding.
	// Return the checked view rather than reading every package asset again.
	record.Approved = true
	view.Approved = true
	return InstallationPlanOperation{Status: installationPlanStateFor(record), Plan: &view}
}

// missingInstallationSecretsLocked uses only the current Core plan and the
// Core-attested descriptor set. Values remain private inside the broker.
func (a *App) missingInstallationSecretsLocked(plan executionnode.DeploymentPlan, attest bool) ([]string, *ProjectOpenError) {
	passwords, requirementErr := installationPlanRuntimeSecretRequirements(plan)
	if requirementErr != nil {
		return nil, requirementErr
	}
	binding, err := a.credentialBindingLocked()
	if err != nil {
		code := projectErrorCode(err)
		return nil, &ProjectOpenError{Code: code, Message: projectErrorMessage(code)}
	}
	missing := a.secrets.MissingRequiredSecrets(binding, passwords, executionnodePlanRequiresPKIStorePassword(plan), !attest)
	if len(passwords) > 0 && (attest || len(missing) > 0) {
		currentDescriptors := a.runtimeSecretEvidenceDescriptorsLocked(plan.ProjectRevision)
		// Missing opaque references may still have deployment-bound pending
		// values. Let the existing Core descriptor path attest and bind them
		// before reporting absence, even when descriptors were cached earlier.
		if currentDescriptors == nil || len(missing) > 0 {
			descriptors := a.getRuntimeSecretDescriptorsLocked(false)
			if descriptors.Status != "READY" {
				return nil, runtimeSecretDescriptorOperationError(descriptors.Error)
			}
			currentDescriptors = a.runtimeSecretEvidenceDescriptorsLocked(plan.ProjectRevision)
		}
		known := map[string]bool{}
		for _, descriptor := range currentDescriptors {
			known[descriptor.RequirementRef+"\x00"+descriptor.Purpose] = true
		}
		for _, requirement := range plan.RequiredCredentials {
			if executionnode.RuntimeSecretValuePurpose(requirement.Purpose) && !known[requirement.RequirementRef+"\x00"+requirement.Purpose] {
				code := "RUNTIME_SECRET_DESCRIPTORS_STALE"
				return nil, &ProjectOpenError{Code: code, Message: projectErrorMessage(code)}
			}
		}
	}
	missing = a.secrets.MissingRequiredSecrets(binding, passwords, executionnodePlanRequiresPKIStorePassword(plan), !attest)
	labels := map[string]string{"pki-store-password": "Сертификаты: пароль PKCS#12"}
	for _, descriptor := range a.runtimeSecretEvidenceDescriptorsLocked(plan.ProjectRevision) {
		label := descriptor.DisplayLabel
		if descriptor.ServiceDeployment != "" {
			label = descriptor.ServiceDeployment + ": " + label
		}
		labels[descriptor.RequirementRef] = label
	}
	for i, reference := range missing {
		if label := labels[reference]; label != "" {
			missing[i] = label
		}
	}
	missing = append(missing, a.missingExistingVaultApplyAdmins(binding, plan.VaultApplyProviders(), attest)...)
	return missing, nil
}

func (a *App) missingExistingVaultApplyAdmins(binding runtimesecret.Binding, providers []executionnode.VaultApplyProvider, attest bool) []string {
	var missing []string
	for _, provider := range providers {
		if !provider.RequiresExistingAdmin {
			continue
		}
		if provider.AdminReference != "" &&
			len(a.secrets.MissingRequiredSecrets(binding, []string{provider.AdminReference}, false, !attest)) == 0 {
			continue
		}
		if !a.secrets.ServiceSecretsPresent(binding, []runtimesecret.RuntimeSecretInput{
			{ServiceDeployment: provider.ProviderDeployment, Purpose: secretfiles.PurposeAdminToken},
		}) {
			missing = append(missing, "Vault «"+provider.ProviderDeployment+"»: токен администратора")
		}
	}
	return missing
}

func (a *App) runtimeSecretEvidenceDescriptorsLocked(revision string) []RuntimeSecretDescriptorView {
	if a.runtimeSecretEvidence == nil || a.runtimeSecretEvidence.projectRevision != revision || a.current.Project == nil || a.runtimeSecretEvidence.projectID != a.current.Project.ID || a.binding == nil || a.runtimeSecretEvidence.nodeID != a.binding.node.ID || !runtimeEvidenceMatchesExpected(a.runtimeSecretEvidence.runtime, a.binding.reader.runtimeRelease) {
		return nil
	}
	result := append([]RuntimeSecretDescriptorView(nil), a.runtimeSecretEvidence.descriptors...)
	for _, item := range a.runtimeSecretEvidence.applicationInputs {
		result = append(result, RuntimeSecretDescriptorView{RequirementRef: item.RequirementRef, Purpose: item.Purpose, DisplayLabel: item.DisplayLabel, Hosts: append([]string(nil), item.Hosts...)})
	}
	return result
}

func missingInstallationSecretsError(missing []string) *ProjectOpenError {
	return &ProjectOpenError{Code: "INSTALLATION_SECRETS_MISSING", Message: "Задайте обязательные секреты перед одобрением и запуском плана: " + strings.Join(missing, "; ") + "."}
}

func (a *App) getInstallationPlanLocked(planID string) InstallationPlanOperation {
	if planID == "" || planID != a.installationPlanID {
		return installationPlanFailure(errors.New("INSTALLATION_PLAN_NOT_FOUND"))
	}
	binding, err := a.resolveSelectedExecutionNodeBindingLocked()
	if err != nil || binding.plans == nil {
		return installationPlanFailure(errors.New("EXECUTION_NODE_BINDING_REQUIRED"))
	}
	record, err := binding.plans.GetPlan(planID)
	if err != nil {
		a.installationPlanID = ""
		return installationPlanFailure(err)
	}
	if record.Consumed {
		return installationPlanFailure(errors.New("PLAN_STALE"))
	}
	revision, revisionErr := installer.ProjectRevision(a.current.Root)
	if revisionErr != nil || !installationPlanMatches(record, a.current.Project.ID, revision, binding) {
		a.installationPlanID = ""
		return installationPlanFailure(errors.New("PLAN_STALE"))
	}
	view, err := installationPlanView(record, binding)
	if err != nil {
		return installationPlanFailure(err)
	}
	view.SecretOutputEncryptionRequired = a.secretOutputEncryptionRequiredLocked() || len(record.Plan.VaultApplyProviders()) != 0
	view.SecretOutputEncryptionPasswordPresent = a.secretOutputEncryptionPasswordPresentLocked()
	return InstallationPlanOperation{Status: installationPlanStateFor(record), Plan: &view}
}

func installationPlanMatches(record executionnode.PlanRecord, projectID, revision string, binding *executionNodeBinding) bool {
	if record.ID == "" || record.ID != record.Plan.ID || record.Plan.ProjectRevision != revision || !sameRuntimeRelease(record.Plan.RuntimeRelease, binding.reader.runtimeRelease) {
		return false
	}
	return record.Plan.Status == "BLOCKED" || record.Plan.ProjectIdentity == projectID
}

func sameRuntimeRelease(left, right map[string]any) bool {
	if len(left) != len(right) {
		return false
	}
	for key, value := range left {
		if right[key] != value {
			return false
		}
	}
	return true
}

func installationPlanView(record executionnode.PlanRecord, binding *executionNodeBinding) (InstallationPlanView, error) {
	runtime, ok := installationRuntimeBinding(record.Plan.RuntimeRelease)
	if !ok || record.ID == "" || record.Plan.PlanFingerprint == "" || record.Plan.ProjectRevision == "" {
		return InstallationPlanView{}, errors.New("DEPLOYMENT_PLAN_RESPONSE_INVALID")
	}
	mode := record.Plan.ExecutionMode
	if mode == "" {
		mode = executionnode.FullProject
	}
	view := InstallationPlanView{SkipServiceDeployments: append([]string{}, record.Plan.SkipServiceDeployments...), SkipApplicationLibraries: append([]string{}, record.Plan.SkipApplicationLibraries...), SkipInfrastructureVerify: record.Plan.SkipInfrastructureVerify, ExecutionMode: mode, InfrastructureVerification: record.Plan.InfrastructureVerification, ID: record.ID, Status: record.Plan.Status, ProjectRevision: record.Plan.ProjectRevision,
		PlanFingerprint: record.Plan.PlanFingerprint, ExecutionNodeID: binding.node.ID, Runtime: runtime,
		ExpiresAt: record.ExpiresAt.UTC().Format(time.RFC3339), Approved: record.Approved,
		Acknowledgements: make([]InstallationAcknowledgement, 0, len(record.Plan.AcknowledgementDetails)),
		Phases:           make([]InstallationPlanPhase, 0, len(record.Plan.Phases)), Findings: safeInstallationPlanFindings(record.Plan.Findings),
		PKIStorePasswordRequired: executionnodePlanRequiresPKIStorePassword(record.Plan)}
	if record.Plan.InfrastructureVerification != nil {
		view.InfrastructureObservedAt = record.CreatedAt.UTC().Format(time.RFC3339Nano)
	}
	for _, acknowledgement := range record.Plan.AcknowledgementDetails {
		view.Acknowledgements = append(view.Acknowledgements, InstallationAcknowledgement{Code: acknowledgement.Code, Summary: acknowledgement.Summary})
	}
	for _, phase := range record.Plan.Phases {
		projected := InstallationPlanPhase{ID: phase.ID, Order: phase.Order, Actions: make([]InstallationPlanAction, 0, len(phase.Actions))}
		for _, action := range phase.Actions {
			projected.Actions = append(projected.Actions, InstallationPlanAction{ID: action.ID, Type: action.Type, ServiceDeployment: action.ServiceDeployment,
				Targets: append([]string{}, action.Targets...), DependsOn: append([]string{}, action.DependsOn...), Mutating: action.Mutating, Reboot: action.Reboot, Summary: action.Summary,
				ProgressSteps: append([]executionnode.DeploymentProgressStep(nil), action.ProgressSteps...)})
		}
		view.Phases = append(view.Phases, projected)
	}
	return view, nil
}

func executionnodePlanRequiresPKIStorePassword(plan executionnode.DeploymentPlan) bool {
	for _, requirement := range plan.RequiredCredentials {
		if requirement.RequirementRef == "pki-store-password" && requirement.Purpose == "PKI_STORE_PASSWORD" {
			return true
		}
	}
	return false
}

// installationPlanRuntimeSecretRequirements is intentionally derived from the
// fresh Core plan rather than the UI catalog. It is used only to bind already
// pending runtime-only values at approval and the pre-target Start gate.
func installationPlanRuntimeSecretRequirements(plan executionnode.DeploymentPlan) ([]string, *ProjectOpenError) {
	result := make([]string, 0)
	seen := map[string]struct{}{}
	for _, requirement := range plan.RequiredCredentials {
		if !executionnode.RuntimeSecretValuePurpose(requirement.Purpose) {
			continue
		}
		if !runtimeSecretDescriptorRequirement.MatchString(requirement.RequirementRef) {
			return nil, runtimeSecretDescriptorFailure("PLAN_SECRET_REQUIREMENT_REF_INVALID")
		}
		if _, duplicate := seen[requirement.RequirementRef]; duplicate {
			return nil, runtimeSecretDescriptorFailure("PLAN_SECRET_REQUIREMENT_REF_DUPLICATE")
		}
		seen[requirement.RequirementRef] = struct{}{}
		result = append(result, requirement.RequirementRef)
	}
	sort.Strings(result)
	return result, nil
}

func runtimeSecretDescriptorFailure(diagnosticCode string) *ProjectOpenError {
	code := "RUNTIME_SECRET_DESCRIPTORS_UNAVAILABLE"
	return &ProjectOpenError{Code: code, Message: projectErrorMessage(code), DiagnosticCodes: []string{diagnosticCode}}
}

func runtimeSecretDescriptorOperationError(err *ProjectOpenError) *ProjectOpenError {
	if err == nil || err.Code == "" {
		return runtimeSecretDescriptorFailure("RUNTIME_SECRET_DESCRIPTOR_RESULT_UNAVAILABLE")
	}
	return &ProjectOpenError{Code: err.Code, Message: projectErrorMessage(err.Code), DiagnosticCodes: err.DiagnosticCodes}
}

func installationRuntimeBinding(release map[string]any) (InstallationRuntimeBinding, bool) {
	bundleDigest, bundleOK := release["bundleDigest"].(string)
	coreVersion, coreOK := release["coreVersion"].(string)
	catalogDigest, catalogOK := release["catalogDigest"].(string)
	protocol, protocolOK := release["planningProtocol"].(string)
	if !bundleOK || !coreOK || !catalogOK || !protocolOK || !validPlanDigest(bundleDigest) || !validPlanDigest(catalogDigest) || len(coreVersion) == 0 || len(coreVersion) > 128 || len(protocol) == 0 || len(protocol) > 128 {
		return InstallationRuntimeBinding{}, false
	}
	return InstallationRuntimeBinding{BundleDigest: bundleDigest, CoreVersion: coreVersion, CatalogDigest: catalogDigest, Protocol: protocol}, true
}

func validPlanDigest(value string) bool {
	if len(value) != len("sha256:")+64 || len(value) < 8 || value[:7] != "sha256:" {
		return false
	}
	for _, character := range value[7:] {
		if (character < '0' || character > '9') && (character < 'a' || character > 'f') {
			return false
		}
	}
	return true
}

func safeInstallationPlanFindings(findings []executionnode.Finding) []InstallationPlanFinding {
	if len(findings) > maxInstallationPlanFindings {
		findings = findings[:maxInstallationPlanFindings]
	}
	result := make([]InstallationPlanFinding, 0, len(findings))
	for _, finding := range findings {
		if finding.Code == "" || len(finding.Code) > 128 || finding.SafeMessage == "" || len(finding.SafeMessage) > 512 {
			continue
		}
		message := finding.SafeMessage
		if strings.HasPrefix(finding.Code, "ARTIFACT_") {
			message = projectFindingMessageRU(finding.Code, message)
		}
		if strings.HasPrefix(finding.Code, "ARTIFACT_SOURCE_") &&
			safePlanArtifactDetail(finding.ServiceDeployment) && safePlanArtifactDetail(finding.ArtifactName) &&
			(finding.ArtifactVersion == "" || safePlanArtifactDetail(finding.ArtifactVersion)) {
			version := finding.ArtifactVersion
			if version == "" {
				version = "не указана"
			}
			message = fmt.Sprintf("%s Сервис «%s», артефакт «%s», версия «%s».", message, finding.ServiceDeployment, finding.ArtifactName, version)
		}
		result = append(result, InstallationPlanFinding{Code: finding.Code, SafeMessage: message})
	}
	return result
}

func safePlanArtifactDetail(value string) bool {
	return value != "" && len(value) <= 128 && strings.IndexFunc(value, unicode.IsControl) < 0
}

func installationPlanStateFor(record executionnode.PlanRecord) string {
	if record.Plan.Status == "BLOCKED" {
		return "PLAN_BLOCKED"
	}
	if record.Approved {
		return "PLAN_APPROVED"
	}
	return "PLAN_REVIEW"
}

func installationPlanFailure(err error) InstallationPlanOperation {
	code := projectErrorCode(err)
	message := projectErrorMessage(code)
	var executionError *executionnode.ExecutionError
	if errors.As(err, &executionError) {
		for _, finding := range executionError.Findings {
			if finding.Code == code && (strings.HasPrefix(code, "APPLICATION_IMAGE_") || strings.HasPrefix(code, "APPLICATION_ARTIFACT_")) {
				if safe := boundedFindingString(finding.SafeMessage, 2048); safe != "" && !strings.ContainsAny(safe, "\x00\r\n\x1b") {
					message = safe
					break
				}
			}
		}
	}
	return InstallationPlanOperation{Status: "BLOCKED", Error: &ProjectOpenError{Code: code, Message: message, DiagnosticCodes: runtimeSecretDescriptorDiagnosticCodes(err)}}
}
