package desktop

import (
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"time"

	"platform-installer/internal/installer"
	"platform-installer/internal/runtimesecret"
	"platform-installer/internal/secretfiles"
)

func passwordFieldID(parts ...string) string {
	data, _ := json.Marshal(parts)
	h := sha256.Sum256(data)
	return hex.EncodeToString(h[:])
}

func (a *App) passwordFieldsLocked() runtimesecret.PasswordFields {
	fields := runtimesecret.PasswordFields{Applications: map[string]string{}, Services: map[string]runtimesecret.RuntimeSecretInput{}}
	m := a.current.Managed
	for id, dep := range m.Deployments {
		descriptors, err := a.pendingRuntimeSecretDescriptorsLocked(id)
		if err != nil {
			continue
		}
		for _, d := range descriptors {
			if d.Purpose != "SERVICE_PASSWORD" {
				continue
			}
			dest := runtimesecret.RuntimeSecretInput{ServiceDeployment: id, Purpose: d.Purpose}
			if d.DeploymentBound {
				dest.Setting = d.Setting
			} else {
				dest.RequirementRef = d.RequirementRef
			}
			user := ""
			for _, setting := range dep.Configuration {
				if setting.Setting == d.Setting {
					user, _ = secretObject(setting.Value)["username"].(string)
				}
			}
			fields.Services[passwordFieldID("service", id, dep.ServiceType, d.Setting, d.RequirementRef, user)] = dest
		}
	}
	for library, value := range m.ApplicationLibraries {
		ref, _ := value["libraryRef"].(string)
		slots := secretObject(m.ApplicationPackages["library:"+ref].Definition["slots"])
		names := []string{""}
		for name := range slots {
			names = append(names, name)
		}
		for _, slot := range names {
			items, _ := a.savedApplicationSecretsLocked(PendingApplicationSecretContext{ApplicationLibrary: library, ApplicationSlot: slot})
			app, _ := secretObject(slots[slot])["applicationRef"].(string)
			for _, item := range items {
				fields.Applications[passwordFieldID("app", ref, app, item.key, item.account, item.field)] = item.key
			}
		}
		for name, raw := range secretObject(value["registry_credentials"]) {
			for _, field := range []string{"username", "password"} {
				source := secretObject(secretObject(secretObject(raw)[field])["source"])
				key, _ := source["ref"].(string)
				if source["kind"] == "runtime_secret_ref" && applicationSecretID.MatchString(key) {
					fields.Applications[passwordFieldID("registry", library, ref, name, field, key)] = key
				}
			}
		}
	}
	return fields
}

func (a *App) SaveProjectPasswords(revision string, input OutputEncryptionPasswordInput) string {
	if input.Password != input.Confirm {
		return "PASSWORD_INVALID"
	}
	return a.projectPasswords(revision, input.Password, true)
}

func (a *App) LoadProjectPasswords(revision, password string) string {
	return a.projectPasswords(revision, password, false)
}

func (a *App) projectPasswords(revision, value string, save bool) string {
	a.editMu.Lock()
	defer a.editMu.Unlock()
	if value == "" || len(value) > secretfiles.MaxPasswordBytes {
		return "PASSWORD_INVALID"
	}
	if a.activeInstallationTrustLocked() || a.startOutcomeUnknown || a.runtimeUpdateInFlight {
		return "BUSY"
	}
	binding, err := a.credentialBindingLocked()
	if err != nil || a.current.Managed == nil || a.activeSession != "" || revision == "" || revision != a.current.Managed.ProjectRevision {
		return "STALE"
	}
	if current, err := a.projectRevision(binding.Root); err != nil || current != revision {
		return "STALE"
	}
	password := []byte(value)
	defer clear(password)
	fields := a.passwordFieldsLocked()
	if save {
		data, err := a.secrets.EncryptPasswords(binding, fields, password)
		if errors.Is(err, runtimesecret.ErrNoPasswords) {
			return "EMPTY"
		}
		if errors.Is(err, runtimesecret.ErrPasswordFields) {
			return "UNKNOWN_FIELDS"
		}
		if err != nil {
			return "ENCRYPT_FAILED"
		}
		ctx, cancel := a.operationContext(10 * time.Second)
		defer cancel()
		if installer.WritePasswordFile(ctx, binding.Root, revision, data) != nil {
			return "WRITE_FAILED"
		}
		return "SAVED"
	}
	data, err := installer.ReadPasswordFile(binding.Root)
	if err != nil {
		return "READ_FAILED"
	}
	err = a.secrets.RestorePasswords(binding, fields, password, data)
	if errors.Is(err, runtimesecret.ErrPasswordFields) {
		return "INCOMPATIBLE"
	}
	if err != nil {
		return "DECRYPT_FAILED"
	}
	a.runtimeSecretEvidence = nil
	a.installationPlanID = ""
	a.installationGeneration++
	return "LOADED"
}
