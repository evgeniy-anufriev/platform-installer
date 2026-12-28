package desktop

import (
	"bytes"
	"os"
	"path/filepath"
	"testing"
	"time"

	"platform-installer/internal/installer"
	"platform-installer/internal/projectlifecycle"
	"platform-installer/internal/runtimesecret"
)

func TestProjectPasswordFileReopen(t *testing.T) {
	a, scope := pendingApplicationFixture(t)
	a.current.Managed.Deployments = map[string]installer.ManagedDeployment{
		"kafka-one": {DeploymentID: "kafka-one", ServiceType: "kafka", Mode: "kraft-standalone"},
	}
	a.current.Catalog = &projectlifecycle.ProjectCatalogView{Status: "READY", Services: []projectlifecycle.ProjectCatalogService{{
		ID: "kafka", Modes: []projectlifecycle.ProjectCatalogMode{{ID: "kraft-standalone", RequiredRuntimeSecretSettings: []string{"adminCredential"}}},
		ConfigurationSettings: []projectlifecycle.ProjectCatalogSetting{{ID: "adminCredential", EditorShape: "RUNTIME_SECRET_REFERENCE_OBJECT", RuntimeSecretRequirementRef: "kafka-admin-password", RuntimeSecretDeploymentBound: true, Label: "Kafka admin password"}},
	}}}
	if err := a.SetPendingDeploymentRuntimeSecretValues(PendingRuntimeSecretValuesInput{ServiceDeployment: "kafka-one", Values: map[string]string{"kafka-admin-password": "synthetic-service"}}); err != nil {
		t.Fatal(err)
	}
	revision := a.current.Managed.ProjectRevision
	key := a.GetPendingApplicationRuntimeSecretDescriptors(scope).ApplicationInputs[0].RequirementRef
	if err := a.SetDeploymentRuntimeSecretValues(RuntimeSecretValuesInput{PendingApplicationInput: true, ApplicationLibrary: scope.ApplicationLibrary, ApplicationSlot: scope.ApplicationSlot, ProjectRevision: revision, ApplicationRequirementRef: key, Values: map[string]string{key: "synthetic-entry"}}); err != nil {
		t.Fatal(err)
	}
	if _, err := a.SetPKIStorePassword("test-store"); err != nil {
		t.Fatal(err)
	}
	in := OutputEncryptionPasswordInput{Password: "test-encryption", Confirm: "test-encryption"}
	vault := filepath.Join(a.current.Root, "secrets", "vault", "admin-token.age")
	if err := os.MkdirAll(filepath.Dir(vault), 0700); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(vault, []byte("marker"), 0600); err != nil {
		t.Fatal(err)
	}
	for i := 0; i < 2; i++ {
		if status := a.SaveProjectPasswords(revision, in); status != "SAVED" {
			t.Fatal(status)
		}
	}
	data, err := installer.ReadPasswordFile(a.current.Root)
	if previous, readErr := os.ReadFile(vault); readErr != nil || string(previous) != "marker" {
		t.Fatal("Vault output changed")
	}
	if err != nil || !bytes.HasPrefix(data, []byte("age-encryption.org/v1")) || bytes.Contains(data, []byte("synthetic-entry")) {
		t.Fatal("ciphertext")
	}
	if now, err := installer.ProjectRevision(a.current.Root); err != nil || now != revision {
		t.Fatal("project changed")
	}
	reopened, _ := pendingApplicationFixture(t)
	reopened.current = a.current
	if _, err := reopened.SetSessionCredential(runtimesecret.Input{Username: "tester", SSHMode: runtimesecret.SSHPassword, SSHPassword: "test-session", ElevationMode: runtimesecret.ElevationNone}); err != nil {
		t.Fatal(err)
	}
	reopened.installationPlanID = "prior"
	if s := reopened.LoadProjectPasswords(revision, "incorrect"); s != "DECRYPT_FAILED" || reopened.installationPlanID != "prior" {
		t.Fatal(s)
	}
	if s := reopened.LoadProjectPasswords(revision, in.Password); s != "LOADED" || reopened.installationPlanID != "" {
		t.Fatal(s)
	}
	if !reopened.GetRuntimeSecretStatuses("applications").Applications[scope.ApplicationLibrary][scope.ApplicationSlot] {
		t.Fatal("missing application password")
	}
	if !reopened.GetRuntimeSecretStatuses("services").Services["kafka-one"] {
		t.Fatal("missing service password")
	}
	status, err := reopened.GetSessionCredentialStatus()
	if err != nil || status.Username != "tester" || status.PKIStorePasswordStatus != "PRESENT" {
		t.Fatal("session")
	}
	reopened.startInFlight = true
	if s := reopened.LoadProjectPasswords(revision, in.Password); s != "BUSY" {
		t.Fatal(s)
	}
	reopened.startInFlight = false
	reopened.current.Project.ID = "foreign"
	if s := reopened.LoadProjectPasswords(revision, in.Password); s != "INCOMPATIBLE" {
		t.Fatal(s)
	}
}

func TestPasswordFileRejectsUnsafePath(t *testing.T) {
	a, _ := pendingApplicationFixture(t)
	revision := a.current.Managed.ProjectRevision
	a.SetPKIStorePassword("test-store")
	dir := filepath.Join(a.current.Root, "secrets")
	foreign := t.TempDir()
	if err := os.Symlink(foreign, dir); err != nil {
		t.Skip("symlink unavailable")
	}
	if a.SaveProjectPasswords(revision, OutputEncryptionPasswordInput{Password: "pass", Confirm: "pass"}) == "SAVED" {
		t.Fatal("link accepted")
	}
	entries, err := os.ReadDir(foreign)
	if err != nil || len(entries) != 0 {
		t.Fatal("foreign directory modified")
	}
}

func TestServerBatchRejectsChangedPinsAndStaleContext(t *testing.T) {
	a, _, _ := installationPlanApp(t, false)
	t.Cleanup(a.secrets.Close)
	if a.BeginServerBatch() != "" {
		t.Fatal("missing credential")
	}
	if _, err := a.SetSessionCredential(runtimesecret.Input{Username: "tester", SSHMode: runtimesecret.SSHPassword, SSHPassword: "test-session", ElevationMode: runtimesecret.ElevationNone}); err != nil {
		t.Fatal(err)
	}
	id := a.BeginServerBatch()
	if id == "" {
		t.Fatal("no batch")
	}
	pin := a.approvedTargetHostKeys["node1"]
	p := &serverInformationProbe{id: "one", hostID: "node1", root: pin.root, projectID: pin.projectID, revision: pin.revision, address: pin.address, port: pin.port, keyType: pin.keyType, publicKey: pin.publicKey, fingerprint: "SHA256:approved"}
	if trusted, changed := a.batchPinLocked(p); !trusted || changed {
		t.Fatal("pin not retained")
	}
	p.publicKey = "changed"
	a.serverBatch.probes[p.id] = p
	if r := a.CheckServerBatchMember(id, p.id); r.Error == nil || r.Error.Code != "SERVER_BATCH_KEY_CHANGED" || len(a.serverBatch.probes) != 0 {
		t.Fatal("changed key")
	}
	a.serverBatch.expires = time.Now().Add(-time.Second)
	if a.serverBatchCurrentLocked(id) {
		t.Fatal("expired")
	}
	id = a.BeginServerBatch()
	a.current.Managed.ProjectRevision = "changed"
	if a.serverBatchCurrentLocked(id) {
		t.Fatal("wrong revision")
	}
	a.EndServerBatch(id)
	if a.serverBatch != nil {
		t.Fatal("not stopped")
	}
	if a.BeginServerBatch() == "" {
		t.Fatal("restart")
	}
	a.pendingServerInformation = p
	a.CloseProject()
	if a.serverBatch != nil || a.pendingServerInformation != nil {
		t.Fatal("server checks retained after close")
	}
}
