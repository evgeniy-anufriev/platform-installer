package runtimesecret

import (
	"bytes"
	"crypto/ecdsa"
	"crypto/elliptic"
	"crypto/rand"
	"crypto/x509"
	"encoding/pem"
	"os"
	"path/filepath"
	"testing"
	"time"
)

func TestPendingApplicationPresenceDoesNotAttachOrRenewInputs(t *testing.T) {
	now := time.Now()
	broker := NewBroker(WithClock(func() time.Time { return now }), WithTTL(time.Minute))
	defer broker.Close()
	binding := Binding{Root: "project-root", ID: "project-id"}
	if err := broker.SetPendingApplicationSecretValues(binding, map[string]string{"pending-application-field": "synthetic"}); err != nil {
		t.Fatal(err)
	}
	now = now.Add(59 * time.Second)
	if !broker.PendingApplicationSecretPresence(binding, []string{"pending-application-field"})["pending-application-field"] {
		t.Fatal("pending source not reported")
	}
	if broker.PendingApplicationSecretPresence(Binding{Root: "other", ID: binding.ID}, []string{"pending-application-field"})["pending-application-field"] {
		t.Fatal("source crossed project boundary")
	}
	now = now.Add(2 * time.Second)
	if broker.PendingApplicationSecretPresence(binding, []string{"pending-application-field"})["pending-application-field"] {
		t.Fatal("presence read renewed expired input")
	}
}

func TestServiceSecretsPresentScopesAndExpiry(t *testing.T) {
	broker := NewBroker()
	defer broker.Clear()
	binding := Binding{Root: `C:\projects\one`, ID: "project-one"}
	password := RuntimeSecretInput{RequirementRef: "redis-password", Purpose: "SERVICE_PASSWORD", ServiceDeployment: "redis-one"}
	token := RuntimeSecretInput{RequirementRef: "vault-token", Purpose: "SERVICE_ADMIN_TOKEN", ServiceDeployment: "vault-one"}
	if err := broker.SetPendingRuntimeSecretValuesForRequirements(binding, []string{password.RequirementRef}, map[string]string{password.RequirementRef: "synthetic-password"}); err != nil {
		t.Fatal(err)
	}
	if !broker.ServiceSecretsPresent(binding, []RuntimeSecretInput{password}) || broker.ServiceSecretsPresent(binding, []RuntimeSecretInput{token}) {
		t.Fatal("presence must be scoped to requested service")
	}
	if err := broker.SetPendingServiceSecretInput(binding, token.ServiceDeployment, token.Purpose, []byte("synthetic-token"), nil); err != nil {
		t.Fatal(err)
	}
	if !broker.ServiceSecretsPresent(binding, []RuntimeSecretInput{password, token}) {
		t.Fatal("pending inputs not recognized")
	}
	if broker.ServiceSecretsPresent(Binding{Root: binding.Root, ID: "other"}, []RuntimeSecretInput{password}) {
		t.Fatal("presence leaked across project binding")
	}
	broker.mu.Lock()
	broker.pending.expiresAt = broker.now().Add(-time.Second)
	broker.mu.Unlock()
	if broker.ServiceSecretsPresent(binding, []RuntimeSecretInput{password, token}) {
		t.Fatal("expired inputs reported present")
	}
}

func TestDeploymentPasswordsBindOnlyToCoreAttestedReferences(t *testing.T) {
	broker := NewBroker()
	defer broker.Clear()
	binding := Binding{Root: `C:\projects\one`, ID: "project-one"}
	if _, err := broker.Set(binding, Input{Username: "installer", SSHMode: SSHPassword, SSHPassword: "synthetic-ssh"}); err != nil {
		t.Fatal(err)
	}
	for deployment, value := range map[string]string{"kafka-one": "synthetic-one", "kafka-two": "synthetic-two"} {
		if err := broker.SetPendingServiceSecretInput(binding, deployment, "SERVICE_PASSWORD", []byte(value), nil); err != nil {
			t.Fatal(err)
		}
	}
	descriptors := []RuntimeSecretInput{
		{RequirementRef: "si-one", Purpose: "SERVICE_PASSWORD", ServiceDeployment: "kafka-one", Operations: []string{"SERVICE_APPLY", "SERVICE_VERIFY"}},
		{RequirementRef: "si-two", Purpose: "SERVICE_PASSWORD", ServiceDeployment: "kafka-two", Operations: []string{"SERVICE_APPLY", "SERVICE_VERIFY"}},
	}
	if err := broker.BindPendingServiceSecretInputs(binding, descriptors[:1]); err == nil {
		t.Fatal("missing deployment descriptor accepted")
	}
	if err := broker.BindPendingServiceSecretInputs(binding, descriptors); err != nil {
		t.Fatal(err)
	}
	broker.mu.Lock()
	defer broker.mu.Unlock()
	if string(broker.lease.runtimeSecretValues["si-one"]) != "synthetic-one" || string(broker.lease.runtimeSecretValues["si-two"]) != "synthetic-two" || len(broker.lease.runtimeSecretInputs) != 0 {
		t.Fatal("deployment password binding mismatch")
	}
}

func TestBrokerSetReplaceClearAndBinding(t *testing.T) {
	broker := NewBroker()
	first := Binding{Root: `C:\projects\one`, ID: "project-one"}
	second := Binding{Root: `C:\projects\two`, ID: "project-two"}
	status, err := broker.Set(first, Input{Username: " installer ", SSHMode: SSHPassword, SSHPassword: "not-reported", ElevationMode: ElevationSudo, ElevationPassword: "also-not-reported"})
	if err != nil || status.Status != StatusPresent || status.Username != "installer" || status.SudoPasswordStatus != SudoPresent {
		t.Fatalf("unexpected safe status: %#v err=%v", status, err)
	}
	if got := broker.Status(second); got.Status != StatusMissing {
		t.Fatalf("other project status=%#v", got)
	}
	if _, err := broker.Set(first, Input{Username: "installer", SSHMode: SSHPassword, SSHPassword: "replacement", ElevationMode: ElevationNone}); err != nil {
		t.Fatalf("replace: %v", err)
	}
	broker.Clear()
	if got := broker.Status(first); got.Status != StatusMissing || got.Username != "" || got.SSHMode != "" {
		t.Fatalf("clear leaked metadata: %#v", got)
	}
}

func TestMissingRequiredSecretsDistinguishesPendingApprovalFromAttachedStart(t *testing.T) {
	broker := NewBroker()
	binding := Binding{Root: `C:\projects\one`, ID: "project-one"}
	if _, err := broker.Set(binding, Input{Username: "installer", SSHMode: SSHPassword, SSHPassword: "synthetic-ssh-password"}); err != nil {
		t.Fatal(err)
	}
	requirements := []string{"service-password"}
	if got := broker.MissingRequiredSecrets(binding, requirements, false, true); len(got) != 1 || got[0] != "service-password" {
		t.Fatalf("initial missing requirements=%v", got)
	}
	if err := broker.SetPendingRuntimeSecretValuesForRequirements(binding, requirements, map[string]string{"service-password": "synthetic-service-password"}); err != nil {
		t.Fatal(err)
	}
	if got := broker.MissingRequiredSecrets(binding, requirements, false, true); len(got) != 0 {
		t.Fatalf("pending requirement not available for approval: %v", got)
	}
	if got := broker.MissingRequiredSecrets(binding, requirements, false, false); len(got) != 1 {
		t.Fatalf("pending requirement incorrectly available for Start: %v", got)
	}
	if err := broker.PromotePendingRuntimeSecretValues(binding, requirements); err != nil {
		t.Fatal(err)
	}
	if got := broker.MissingRequiredSecrets(binding, requirements, false, false); len(got) != 0 {
		t.Fatalf("attested requirement missing for Start: %v", got)
	}
}

func TestBrokerFailedReplacementPreservesLease(t *testing.T) {
	broker := NewBroker()
	binding := Binding{Root: `C:\projects\one`, ID: "project-one"}
	if _, err := broker.Set(binding, Input{Username: "installer", SSHMode: SSHPassword, SSHPassword: "valid", ElevationMode: ElevationNone}); err != nil {
		t.Fatal(err)
	}
	if _, err := broker.Set(binding, Input{Username: "installer", SSHMode: SSHPrivateKey, ElevationMode: ElevationNone}); err == nil || err.Error() != "SESSION_CREDENTIAL_MODE_INVALID" {
		t.Fatalf("error=%v", err)
	}
	if got := broker.Status(binding); got.Status != StatusPresent || got.Username != "installer" || got.SSHMode != SSHPassword {
		t.Fatalf("valid lease was lost: %#v", got)
	}
}

func TestBrokerRejectsOversizedPasswordWithoutReplacingLease(t *testing.T) {
	broker := NewBroker()
	binding := Binding{Root: `C:\projects\one`, ID: "project-one"}
	if _, err := broker.Set(binding, Input{Username: "installer", SSHMode: SSHPassword, SSHPassword: "valid", ElevationMode: ElevationNone}); err != nil {
		t.Fatal(err)
	}
	if _, err := broker.Set(binding, Input{Username: "installer", SSHMode: SSHPassword, SSHPassword: string(make([]byte, maxPasswordBytes+1)), ElevationMode: ElevationNone}); err == nil || err.Error() != "SESSION_CREDENTIAL_TOO_LARGE" {
		t.Fatalf("error=%v", err)
	}
	if got := broker.Status(binding); got.Status != StatusPresent {
		t.Fatalf("oversized replacement removed lease: %#v", got)
	}
}

func TestBrokerExpiresWithoutStatusActivity(t *testing.T) {
	broker := NewBroker(WithTTL(10 * time.Millisecond))
	binding := Binding{Root: `C:\projects\one`, ID: "project-one"}
	if _, err := broker.Set(binding, Input{Username: "installer", SSHMode: SSHPassword, SSHPassword: "value", ElevationMode: ElevationNone}); err != nil {
		t.Fatal(err)
	}
	time.Sleep(30 * time.Millisecond)
	if got := broker.Status(binding); got.Status != StatusExpired || got.Username != "" || got.ExpiresAt != "" {
		t.Fatalf("expiry status=%#v", got)
	}
}

func TestBrokerExposesTargetCredentialOnlyToSynchronousCallback(t *testing.T) {
	broker := NewBroker()
	binding := Binding{Root: `C:\projects\one`, ID: "project-one"}
	if _, err := broker.Set(binding, Input{Username: "installer", SSHMode: SSHPassword, SSHPassword: "not-reported", ElevationMode: ElevationSudo, ElevationPassword: "also-not-reported"}); err != nil {
		t.Fatal(err)
	}
	var observed TargetCredential
	if err := broker.WithTargetCredential(binding, func(value TargetCredential) error {
		if value.Username != "installer" || value.SSHMode != SSHPassword || string(value.SSHSecret) != "not-reported" || string(value.SudoSecret) != "also-not-reported" {
			t.Fatalf("unexpected callback value: %#v", value)
		}
		observed = value
		return nil
	}); err != nil {
		t.Fatal(err)
	}
	if observed.SSHSecret[0] != 0 || observed.SudoSecret[0] != 0 {
		t.Fatal("callback copies were not zeroed")
	}
	if err := broker.WithTargetCredential(Binding{Root: "other", ID: "other"}, func(TargetCredential) error { return nil }); err == nil || err.Error() != "SESSION_CREDENTIAL_UNAVAILABLE" {
		t.Fatalf("binding error=%v", err)
	}
}

func TestBrokerReplacesOnlyAcknowledgedRuntimeSecretSubset(t *testing.T) {
	broker := NewBroker()
	binding := Binding{Root: `C:\projects\one`, ID: "project-one"}
	if _, err := broker.Set(binding, Input{Username: "installer", SSHMode: SSHPassword, SSHPassword: "transport-only", ElevationMode: ElevationNone}); err != nil {
		t.Fatal(err)
	}
	if err := broker.SetRuntimeSecretValuesForRequirements(binding, []string{"service-a-password"}, map[string]string{"service-a-password": "first"}); err != nil {
		t.Fatal(err)
	}
	if err := broker.SetRuntimeSecretValuesForRequirements(binding, []string{"service-b-password"}, map[string]string{"service-b-password": "second"}); err != nil {
		t.Fatal(err)
	}
	if err := broker.SetRuntimeSecretValuesForRequirements(binding, []string{"service-a-password"}, map[string]string{"service-a-password": "replacement"}); err != nil {
		t.Fatal(err)
	}
	if err := broker.WithTargetCredential(binding, func(value TargetCredential) error {
		if len(value.RuntimeSecretValues) != 2 || string(value.RuntimeSecretValues["service-a-password"]) != "replacement" || string(value.RuntimeSecretValues["service-b-password"]) != "second" {
			t.Fatalf("unexpected scoped secret set")
		}
		return nil
	}); err != nil {
		t.Fatal(err)
	}
	broker.ClearRuntimeSecretValues(binding)
	if err := broker.WithTargetCredential(binding, func(value TargetCredential) error {
		if len(value.RuntimeSecretValues) != 0 {
			t.Fatal("runtime secrets were not cleared")
		}
		return nil
	}); err != nil {
		t.Fatal(err)
	}
}

func TestBrokerBindsTypedServiceInputsToCoreDescriptors(t *testing.T) {
	broker := NewBroker()
	binding := Binding{Root: `C:\projects\vault`, ID: "project-vault"}
	if err := broker.SetPendingServiceSecretInput(binding, "vault-ha", "SERVICE_ADMIN_TOKEN", []byte("admin-token"), nil); err != nil {
		t.Fatal("pending admin token rejected")
	}
	if err := broker.SetPendingServiceSecretInput(binding, "vault-ha", "SERVICE_UNSEAL_SHARES", nil, [][]byte{[]byte("share-a"), []byte("share-b")}); err != nil {
		t.Fatal("pending shares rejected")
	}
	if _, err := broker.Set(binding, Input{Username: "operator", SSHMode: SSHPassword, SSHPassword: "transport", ElevationMode: ElevationNone}); err != nil {
		t.Fatal("session setup failed")
	}
	descriptors := []RuntimeSecretInput{
		{RequirementRef: "si-aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", Purpose: "SERVICE_ADMIN_TOKEN", ServiceDeployment: "vault-ha", Operations: []string{"SERVICE_APPLY", "SERVICE_VERIFY"}},
		{RequirementRef: "si-bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb", Purpose: "SERVICE_UNSEAL_SHARES", ServiceDeployment: "vault-ha", Operations: []string{"SERVICE_APPLY"}},
	}
	applicationToken := RuntimeSecretInput{RequirementRef: "application-token", Purpose: "APPLICATION_VAULT_ADMIN_TOKEN", ServiceDeployment: "vault-ha"}
	foreignToken := RuntimeSecretInput{RequirementRef: "foreign-token", Purpose: "APPLICATION_VAULT_ADMIN_TOKEN", ServiceDeployment: "other-vault"}
	if err := broker.BindPendingServiceSecretInputs(binding, descriptors, applicationToken, foreignToken); err != nil {
		t.Fatal("Core descriptor binding failed")
	}
	if err := broker.WithTargetCredential(binding, func(value TargetCredential) error {
		if string(value.RuntimeSecretValues[applicationToken.RequirementRef]) != "admin-token" || len(value.RuntimeSecretValues[foreignToken.RequirementRef]) != 0 {
			t.Fatal("application token must reuse only the exact infrastructure deployment input")
		}
		if len(value.RuntimeSecretInputs) != 2 {
			t.Fatal("typed inputs missing")
		}
		for _, input := range value.RuntimeSecretInputs {
			switch input.Purpose {
			case "SERVICE_ADMIN_TOKEN":
				if input.RequirementRef != descriptors[0].RequirementRef || string(input.Value) != "admin-token" {
					t.Fatal("admin token not bound to Core ref")
				}
			case "SERVICE_UNSEAL_SHARES":
				if input.RequirementRef != descriptors[1].RequirementRef || len(input.Shares) != 2 || string(input.Shares[1]) != "share-b" {
					t.Fatal("shares not bound to Core ref")
				}
			default:
				t.Fatal("unexpected typed input purpose")
			}
		}
		return nil
	}); err != nil {
		t.Fatal("credential callback failed")
	}
	if err := broker.BindPendingServiceSecretInputs(binding, []RuntimeSecretInput{descriptors[0]}); err == nil || err.Error() != "RUNTIME_SECRET_DESCRIPTORS_STALE" {
		t.Fatal("missing current descriptor did not fail closed")
	}
}

func TestBrokerHoldsPendingServiceSecretsUntilCurrentCoreDescriptorsAndTargetCredentialExist(t *testing.T) {
	broker := NewBroker()
	binding := Binding{Root: `C:\projects\one`, ID: "project-one"}
	if err := broker.SetPendingRuntimeSecretValuesForRequirements(binding, []string{"redis-password"}, map[string]string{"redis-password": "not-reported"}); err != nil {
		t.Fatal(err)
	}
	if err := broker.PromotePendingRuntimeSecretValues(binding, []string{"redis-password"}); err != nil {
		t.Fatal(err)
	}
	if _, err := broker.Set(binding, Input{Username: "installer", SSHMode: SSHPassword, SSHPassword: "transport-only", ElevationMode: ElevationNone}); err != nil {
		t.Fatal(err)
	}
	if err := broker.PromotePendingRuntimeSecretValues(binding, []string{"other-password"}); err == nil || err.Error() != "RUNTIME_SECRET_DESCRIPTORS_STALE" {
		t.Fatalf("stale core descriptors error=%v", err)
	}
	if err := broker.PromotePendingRuntimeSecretValues(binding, []string{"redis-password"}); err != nil {
		t.Fatal(err)
	}
	if err := broker.WithTargetCredential(binding, func(value TargetCredential) error {
		if string(value.RuntimeSecretValues["redis-password"]) != "not-reported" || len(value.RuntimeSecretValues) != 1 {
			t.Fatalf("unexpected promoted values")
		}
		return nil
	}); err != nil {
		t.Fatal(err)
	}
	broker.ClearRuntimeSecretValues(binding)
	if err := broker.PromotePendingRuntimeSecretValues(binding, []string{"redis-password"}); err != nil {
		t.Fatal(err)
	}
	if err := broker.WithTargetCredential(binding, func(value TargetCredential) error {
		if len(value.RuntimeSecretValues) != 0 {
			t.Fatal("cleared pending values were retained")
		}
		return nil
	}); err != nil {
		t.Fatal(err)
	}
}

func TestOutputEncryptionPasswordIsProjectBoundTransientAndClearedAfterUse(t *testing.T) {
	now := time.Now()
	broker := NewBroker(WithClock(func() time.Time { return now }))
	binding := Binding{Root: t.TempDir(), ID: "project-output"}
	secret := []byte("age-password-test")
	if err := broker.SetOutputEncryptionPassword(binding, secret); err != nil {
		t.Fatal(err)
	}
	var borrowed []byte
	if err := broker.WithOutputEncryptionPassword(binding, func(value []byte) error {
		borrowed = value
		if string(value) != string(secret) {
			t.Fatal("password mismatch")
		}
		return nil
	}); err != nil {
		t.Fatal(err)
	}
	if !bytes.Equal(borrowed, make([]byte, len(borrowed))) {
		t.Fatal("borrowed password was not zeroed")
	}
	if err := broker.WithOutputEncryptionPassword(Binding{Root: binding.Root, ID: "other"}, func([]byte) error { t.Fatal("cross-project password access"); return nil }); err == nil {
		t.Fatal("cross-project password access accepted")
	}
	now = now.Add(6*time.Hour - time.Second)
	if err := broker.WithOutputEncryptionPassword(binding, func([]byte) error { return nil }); err != nil {
		t.Fatalf("output password expired before six-hour TTL: %v", err)
	}
	now = now.Add(time.Second)
	if err := broker.WithOutputEncryptionPassword(binding, func([]byte) error { t.Fatal("expired password access"); return nil }); err == nil {
		t.Fatal("expired password accepted")
	}
	broker.Clear()
}

func TestBrokerDefaultCredentialAndSecretTTLIsSixHours(t *testing.T) {
	now := time.Now()
	broker := NewBroker(WithClock(func() time.Time { return now }))
	if broker.ttl != 6*time.Hour {
		t.Fatalf("broker TTL=%s, want 6h", broker.ttl)
	}
	binding := Binding{Root: t.TempDir(), ID: "project-ttl"}
	if _, err := broker.Set(binding, Input{Username: "installer", SSHMode: SSHPassword, SSHPassword: "test-only", ElevationMode: ElevationNone}); err != nil {
		t.Fatal(err)
	}
	if _, err := broker.SetPKIStorePassword(binding, "test-only"); err != nil {
		t.Fatal(err)
	}
	if err := broker.SetRuntimeSecretValues(binding, map[string]string{"redis-password": "test-only"}); err != nil {
		t.Fatal(err)
	}
	now = now.Add(6*time.Hour - time.Second)
	if err := broker.WithTargetCredential(binding, func(value TargetCredential) error {
		if len(value.PKIStorePassword) == 0 || len(value.RuntimeSecretValues["redis-password"]) == 0 {
			t.Fatal("session secrets expired before six hours")
		}
		return nil
	}); err != nil {
		t.Fatal(err)
	}
	now = now.Add(time.Second)
	if err := broker.WithTargetCredential(binding, func(TargetCredential) error { t.Fatal("expired credential access"); return nil }); err == nil {
		t.Fatal("credential remained accessible at six hours")
	}
}

func TestBrokerStoresBoundedPKIStorePasswordOnlyInMemory(t *testing.T) {
	broker := NewBroker()
	binding := Binding{Root: `C:\projects\one`, ID: "project-one"}
	if _, err := broker.Set(binding, Input{Username: "installer", SSHMode: SSHPassword, SSHPassword: "transport-only", ElevationMode: ElevationNone}); err != nil {
		t.Fatal(err)
	}
	if _, err := broker.SetPKIStorePassword(binding, string(make([]byte, maxPKIStorePasswordBytes))); err != nil {
		t.Fatal(err)
	}
	if status := broker.Status(binding); status.PKIStorePasswordStatus != PKIStorePasswordPresent {
		t.Fatalf("status=%#v", status)
	}
	var observed TargetCredential
	if err := broker.WithTargetCredential(binding, func(value TargetCredential) error { observed = value; return nil }); err != nil {
		t.Fatal(err)
	}
	if len(observed.PKIStorePassword) != maxPKIStorePasswordBytes || observed.PKIStorePassword[0] != 0 {
		t.Fatal("PKI callback value was not zeroed")
	}
	if _, err := broker.SetPKIStorePassword(binding, ""); err == nil || err.Error() != "PKI_STORE_PASSWORD_INPUT_INVALID" {
		t.Fatalf("empty error=%v", err)
	}
	if _, err := broker.SetPKIStorePassword(binding, string(make([]byte, maxPKIStorePasswordBytes+1))); err == nil || err.Error() != "PKI_STORE_PASSWORD_INPUT_INVALID" {
		t.Fatalf("oversize error=%v", err)
	}
}

func TestPKIPasswordSharesProjectSecretLifecycle(t *testing.T) {
	now := time.Now()
	broker := NewBroker(WithClock(func() time.Time { return now }))
	defer broker.Clear()
	binding := Binding{Root: t.TempDir(), ID: "project-pki"}
	input := Input{Username: "installer", SSHMode: SSHPassword, SSHPassword: "synthetic-ssh", ElevationMode: ElevationNone}
	if status, err := broker.SetPKIStorePassword(binding, "synthetic-pki"); err != nil || status.PKIStorePasswordStatus != PKIStorePasswordPresent {
		t.Fatal("project input must be accepted before SSH", err)
	}
	requirement := RuntimeSecretInput{ServiceDeployment: "vault", Purpose: "SERVICE_ADMIN_TOKEN"}
	if err := broker.SetPendingServiceSecretInput(binding, "vault", requirement.Purpose, []byte("synthetic-token"), nil); err != nil {
		t.Fatal(err)
	}
	expiry := broker.pending.expiresAt
	if err := broker.SetPendingRuntimeSecretValuesForRequirements(binding, []string{"service-password"}, map[string]string{"service-password": "synthetic-service"}); err != nil {
		t.Fatal(err)
	}
	if broker.Status(binding).PKIStorePasswordStatus != PKIStorePasswordPresent {
		t.Fatal("service password update lost PKCS input")
	}
	for _, password := range []string{"synthetic-ssh", "synthetic-replacement"} {
		input.SSHPassword = password
		status, err := broker.Set(binding, input)
		if err != nil || status.PKIStorePasswordStatus != PKIStorePasswordPresent || !broker.ServiceSecretsPresent(binding, []RuntimeSecretInput{requirement}) {
			t.Fatal("SSH replacement lost project inputs", err)
		}
		if err := broker.WithTargetCredential(binding, func(value TargetCredential) error {
			if string(value.PKIStorePassword) != "synthetic-pki" {
				t.Fatal("execution payload missing PKCS password")
			}
			return nil
		}); err != nil {
			t.Fatal(err)
		}
	}
	broker.ClearAttachedRuntimeSecretValues(binding)
	if broker.Status(binding).PKIStorePasswordStatus != PKIStorePasswordPresent {
		t.Fatal("descriptor invalidation lost pending PKCS input")
	}
	now = expiry.Add(-time.Minute)
	if _, err := broker.Set(binding, input); err != nil {
		t.Fatal(err)
	}
	now = expiry
	if broker.Status(binding).Status != StatusPresent || broker.Status(binding).PKIStorePasswordStatus != PKIStorePasswordMissing || broker.ServiceSecretsPresent(binding, []RuntimeSecretInput{requirement}) {
		t.Fatal("transport renewal extended project input lifetime")
	}
	if err := broker.WithTargetCredential(binding, func(value TargetCredential) error {
		if len(value.PKIStorePassword) != 0 {
			t.Fatal("expired PKCS password dispatched")
		}
		return nil
	}); err != nil {
		t.Fatal(err)
	}
}

func TestPKIPasswordProjectSecretClearingAndIsolation(t *testing.T) {
	for _, action := range []string{"clear", "project", "runtime_inputs"} {
		t.Run(action, func(t *testing.T) {
			broker := NewBroker()
			defer broker.Clear()
			binding := Binding{Root: t.TempDir(), ID: "project-pki"}
			if _, err := broker.SetPKIStorePassword(binding, "synthetic-pki"); err != nil {
				t.Fatal(err)
			}
			stored := broker.pending.pkiStorePassword
			switch action {
			case "clear":
				broker.Clear()
			case "runtime_inputs":
				broker.ClearRuntimeSecretValues(binding)
			case "project":
				other := Binding{Root: t.TempDir(), ID: "other"}
				if broker.Status(other).PKIStorePasswordStatus != PKIStorePasswordMissing {
					t.Fatal("cross-project presence")
				}
				if _, err := broker.Set(other, Input{Username: "installer", SSHMode: SSHPassword, SSHPassword: "synthetic-ssh", ElevationMode: ElevationNone}); err != nil {
					t.Fatal(err)
				}
			}
			if broker.Status(binding).PKIStorePasswordStatus != PKIStorePasswordMissing {
				t.Fatal("PKCS input survived clearing")
			}
			for _, value := range stored {
				if value != 0 {
					t.Fatal("cleared PKCS bytes were not wiped")
				}
			}
		})
	}
}

func TestBrokerReadsRegularUnencryptedPEMKeyOnly(t *testing.T) {
	key, err := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	if err != nil {
		t.Fatal(err)
	}
	der, err := x509.MarshalPKCS8PrivateKey(key)
	if err != nil {
		t.Fatal(err)
	}
	path := filepath.Join(t.TempDir(), "session-key.pem")
	if err := os.WriteFile(path, pem.EncodeToMemory(&pem.Block{Type: "PRIVATE KEY", Bytes: der}), 0600); err != nil {
		t.Fatal(err)
	}
	now := time.Now()
	broker := NewBroker(WithClock(func() time.Time { return now }))
	defer broker.Clear()
	binding := Binding{Root: `C:\projects\one`, ID: "project-one"}
	if got, err := broker.Set(binding, Input{Username: "installer", SSHMode: SSHPrivateKey, PrivateKeyPath: path, ElevationMode: ElevationNone}); err != nil || got.SSHMode != SSHPrivateKey {
		t.Fatalf("key status=%#v err=%v", got, err)
	}
	identity, err := broker.CurrentExecutionIdentity(binding)
	if err != nil || identity.Path != path || identity.Username != "installer" || identity.FileInfo == nil || identity.Generation == 0 {
		t.Fatalf("private identity metadata unavailable: %v", err)
	}
	if identity.Digest == [32]byte{} {
		t.Fatal("missing identity digest")
	}
	if _, err := broker.CurrentExecutionIdentity(Binding{Root: "other", ID: "other"}); err == nil {
		t.Fatal("cross-project identity accepted")
	}
	if _, err := broker.Set(binding, Input{Username: "installer", SSHMode: SSHPrivateKey, PrivateKeyPath: t.TempDir(), ElevationMode: ElevationNone}); err == nil || err.Error() != "SESSION_PRIVATE_KEY_NOT_REGULAR" {
		t.Fatalf("directory error=%v", err)
	}
	now = now.Add(6*time.Hour - time.Second)
	if _, err := broker.CurrentExecutionIdentity(binding); err != nil {
		t.Fatalf("private key expired before six hours: %v", err)
	}
	now = now.Add(time.Second)
	if _, err := broker.CurrentExecutionIdentity(binding); err == nil {
		t.Fatal("private key remained accessible at six hours")
	}
	if _, err := broker.Set(binding, Input{Username: "installer", SSHMode: SSHPassword, SSHPassword: "runtime-only"}); err != nil {
		t.Fatal(err)
	}
	if identity, err := broker.CurrentExecutionIdentity(binding); err != nil || identity.Mode != SSHPassword || identity.Path != "" || identity.FileInfo != nil {
		t.Fatal("password identity unavailable or retained key metadata")
	}
}

func TestPendingRuntimeSecretsDefaultExpiryIsSixHours(t *testing.T) {
	now := time.Now()
	broker := NewBroker(WithClock(func() time.Time { return now }))
	defer broker.Clear()
	binding := Binding{Root: t.TempDir(), ID: "pending-ttl"}
	password := RuntimeSecretInput{RequirementRef: "service-password", Purpose: "SERVICE_PASSWORD", ServiceDeployment: "service-one"}
	token := RuntimeSecretInput{RequirementRef: "service-token", Purpose: "SERVICE_ADMIN_TOKEN", ServiceDeployment: "service-one"}
	if err := broker.SetPendingRuntimeSecretValuesForRequirements(binding, []string{password.RequirementRef}, map[string]string{password.RequirementRef: "synthetic-password"}); err != nil {
		t.Fatal(err)
	}
	if err := broker.SetPendingServiceSecretInput(binding, token.ServiceDeployment, token.Purpose, []byte("synthetic-token"), nil); err != nil {
		t.Fatal(err)
	}
	now = now.Add(6*time.Hour - time.Second)
	if !broker.ServiceSecretsPresent(binding, []RuntimeSecretInput{password, token}) {
		t.Fatal("pending secrets expired before six hours")
	}
	now = now.Add(time.Second)
	if broker.ServiceSecretsPresent(binding, []RuntimeSecretInput{password}) || broker.ServiceSecretsPresent(binding, []RuntimeSecretInput{token}) {
		t.Fatal("pending secrets remained present at six hours")
	}
}

func TestBrokerRunIdentityHoldSurvivesOrdinaryExpiryWithoutRetainingOtherSecrets(t *testing.T) {
	key, err := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	if err != nil {
		t.Fatal(err)
	}
	der, err := x509.MarshalPKCS8PrivateKey(key)
	if err != nil {
		t.Fatal(err)
	}
	path := filepath.Join(t.TempDir(), "run-key.pem")
	if err := os.WriteFile(path, pem.EncodeToMemory(&pem.Block{Type: "PRIVATE KEY", Bytes: der}), 0600); err != nil {
		t.Fatal(err)
	}
	now := time.Now()
	broker := NewBroker(WithTTL(time.Hour), WithClock(func() time.Time { return now }))
	binding := Binding{Root: `C:\projects\one`, ID: "project-one"}
	if _, err := broker.Set(binding, Input{Username: "installer", SSHMode: SSHPrivateKey, PrivateKeyPath: path, ElevationMode: ElevationNone}); err != nil {
		t.Fatal(err)
	}
	if _, err := broker.SetPKIStorePassword(binding, "pki-only-until-expiry"); err != nil {
		t.Fatal(err)
	}
	identity, err := broker.CurrentExecutionIdentity(binding)
	if err != nil {
		t.Fatal(err)
	}
	if err := broker.ReserveExecutionIdentityForStart(binding, "plan-1", identity); err != nil {
		t.Fatalf("reserve active identity: %v", err)
	}
	if err := broker.ConfirmExecutionIdentityRun(binding, "plan-1", "installer-run-1"); err != nil {
		t.Fatalf("confirm active identity: %v", err)
	}

	now = now.Add(2 * time.Hour)
	broker.mu.Lock()
	broker.expireLocked(identity.Generation)
	broker.mu.Unlock()
	got, err := broker.CurrentExecutionIdentity(binding)
	if err != nil || !sameExecutionIdentity(got, identity) {
		t.Fatalf("held execution identity=%#v err=%v", got, err)
	}
	if status := broker.Status(binding); status.Status != StatusExpired || status.SudoPasswordStatus != SudoNotProvided || status.PKIStorePasswordStatus != PKIStorePasswordMissing {
		t.Fatalf("ordinary lease did not expire independently: %#v", status)
	}
	if err := broker.WithTargetCredential(binding, func(TargetCredential) error { return nil }); err == nil || err.Error() != "SESSION_CREDENTIAL_UNAVAILABLE" {
		t.Fatalf("expired general credentials remained available: %v", err)
	}
	if _, err := broker.Set(binding, Input{Username: "new-user", SSHMode: SSHPassword, SSHPassword: "new-session"}); err == nil || err.Error() != "INSTALLATION_RUN_ACTIVE" {
		t.Fatalf("credential replacement during run returned %v", err)
	}
	if _, err := broker.CurrentExecutionIdentity(Binding{Root: `C:\projects\two`, ID: "other-project"}); err == nil {
		t.Fatal("run identity hold crossed project binding")
	}

	broker.ReleaseExecutionIdentityForRun("installer-run-1")
	if _, err := broker.CurrentExecutionIdentity(binding); err == nil {
		t.Fatal("released run identity remained available")
	}
	if broker.runHold != nil {
		t.Fatalf("run hold metadata was not removed: %#v", broker.runHold)
	}
}

func TestBrokerRunIdentityHoldRejectsReplacedCredentialGeneration(t *testing.T) {
	key, err := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	if err != nil {
		t.Fatal(err)
	}
	der, err := x509.MarshalPKCS8PrivateKey(key)
	if err != nil {
		t.Fatal(err)
	}
	path := filepath.Join(t.TempDir(), "run-key.pem")
	if err := os.WriteFile(path, pem.EncodeToMemory(&pem.Block{Type: "PRIVATE KEY", Bytes: der}), 0600); err != nil {
		t.Fatal(err)
	}
	binding := Binding{Root: `C:\projects\one`, ID: "project-one"}
	broker := NewBroker()
	if _, err := broker.Set(binding, Input{Username: "installer", SSHMode: SSHPrivateKey, PrivateKeyPath: path, ElevationMode: ElevationNone}); err != nil {
		t.Fatal(err)
	}
	identity, err := broker.CurrentExecutionIdentity(binding)
	if err != nil {
		t.Fatal(err)
	}
	if _, err := broker.Set(binding, Input{Username: "replacement", SSHMode: SSHPrivateKey, PrivateKeyPath: path, ElevationMode: ElevationNone}); err != nil {
		t.Fatal(err)
	}
	if err := broker.ReserveExecutionIdentityForStart(binding, "plan-stale", identity); err == nil || err.Error() != "EXECUTION_RUN_IDENTITY_STALE" {
		t.Fatalf("stale credential generation was accepted: %v", err)
	}
}

func TestBrokerStartingIdentityReservationCanRetrySamePlanAndRejectsOtherPlan(t *testing.T) {
	key, err := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	if err != nil {
		t.Fatal(err)
	}
	der, err := x509.MarshalPKCS8PrivateKey(key)
	if err != nil {
		t.Fatal(err)
	}
	path := filepath.Join(t.TempDir(), "run-key.pem")
	if err := os.WriteFile(path, pem.EncodeToMemory(&pem.Block{Type: "PRIVATE KEY", Bytes: der}), 0600); err != nil {
		t.Fatal(err)
	}
	binding := Binding{Root: `C:\projects\one`, ID: "project-one"}
	broker := NewBroker()
	if _, err := broker.Set(binding, Input{Username: "installer", SSHMode: SSHPrivateKey, PrivateKeyPath: path, ElevationMode: ElevationNone}); err != nil {
		t.Fatal(err)
	}
	identity, err := broker.CurrentExecutionIdentity(binding)
	if err != nil {
		t.Fatal(err)
	}
	if err := broker.ReserveExecutionIdentityForStart(binding, "plan-1", identity); err != nil {
		t.Fatal(err)
	}
	if _, err := broker.Set(Binding{Root: `C:\projects\other`, ID: "project-other"}, Input{Username: "replacement", SSHMode: SSHPassword, SSHPassword: "session"}); err == nil || err.Error() != "INSTALLATION_RUN_ACTIVE" {
		t.Fatalf("credential replacement during STARTING returned %v", err)
	}
	if err := broker.ReserveExecutionIdentityForStart(binding, "plan-1", identity); err != nil {
		t.Fatalf("same-plan retry did not reuse STARTING slot: %v", err)
	}
	if err := broker.ReserveExecutionIdentityForStart(binding, "plan-2", identity); err == nil || err.Error() != "INSTALLATION_RUN_ACTIVE" {
		t.Fatalf("different plan entered occupied slot: %v", err)
	}
	if err := broker.ConfirmExecutionIdentityRun(binding, "plan-1", "run-1"); err != nil {
		t.Fatal(err)
	}
	if err := broker.ReserveExecutionIdentityForStart(binding, "plan-1", identity); err == nil || err.Error() != "INSTALLATION_RUN_ACTIVE" {
		t.Fatalf("RUNNING slot was reused for Start: %v", err)
	}
	broker.ReleaseExecutionIdentityForRun("run-1")
}
