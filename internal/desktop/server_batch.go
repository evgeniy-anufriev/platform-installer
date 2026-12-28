package desktop

import (
	"crypto/rand"
	"encoding/hex"
	"time"

	"platform-installer/internal/runtimesecret"
)

// The UI holds only opaque one-use IDs. The public keys stay bound to the
// saved hosts and the SSH session through both phases of the dialog.
type serverCheckBatch struct {
	id, revision, execution string
	binding                 runtimesecret.Binding
	identity                runtimesecret.ExecutionIdentity
	probes                  map[string]*serverInformationProbe
	expires                 time.Time
	checking                bool
}

func (a *App) BeginServerBatch() string {
	a.editMu.Lock()
	defer a.editMu.Unlock()
	b, err := a.credentialBindingLocked()
	if err != nil || a.current.Managed == nil || a.activeSession != "" || a.activeInstallationTrustLocked() {
		return ""
	}
	identity, err := a.secrets.CurrentExecutionIdentity(b)
	if err != nil {
		return ""
	}
	var nonce [16]byte
	if _, err = rand.Read(nonce[:]); err != nil {
		return ""
	}
	id := hex.EncodeToString(nonce[:])
	a.serverBatch = &serverCheckBatch{id: id, binding: b, revision: a.current.Managed.ProjectRevision, execution: a.execution.context.SelectedHostID, identity: identity, expires: time.Now().Add(2 * time.Minute), probes: make(map[string]*serverInformationProbe)}
	return id
}

func (a *App) EndServerBatch(id string) {
	a.editMu.Lock()
	defer a.editMu.Unlock()
	if a.serverBatch != nil && a.serverBatch.id == id {
		a.serverBatch = nil
	}
}

func (a *App) serverBatchCurrentLocked(id string) bool {
	b := a.serverBatch
	if b == nil || id != b.id || !time.Now().Before(b.expires) || a.activeInstallationTrustLocked() || a.current.Managed == nil || a.activeSession != "" || a.current.Managed.ProjectRevision != b.revision || b.execution != a.execution.context.SelectedHostID {
		return false
	}
	binding, err := a.credentialBindingLocked()
	if err != nil || b.binding != binding {
		return false
	}
	identity, err := a.secrets.CurrentExecutionIdentity(binding)
	return err == nil && sameTransportIdentity(identity, b.identity)
}

func (a *App) batchPinLocked(p *serverInformationProbe) (trusted, changed bool) {
	for _, pin := range a.approvedTargetHostKeys {
		if pin.root == p.root && pin.projectID == p.projectID && pin.address == p.address && pin.port == p.port {
			if pin.keyType != p.keyType || pin.publicKey != p.publicKey {
				return false, true
			}
			trusted = trusted || (pin.hostID == p.hostID && pin.revision == p.revision)
		}
	}
	if b := a.binding; b != nil && b.node.Address == p.address && b.node.Port == p.port && b.node.HostKey.Fingerprint != "" {
		if b.node.HostKey.Fingerprint != p.fingerprint {
			return false, true
		}
		trusted = trusted || (p.execution && b.node.ID == p.hostID)
	}
	return trusted, false
}

func (a *App) ProbeServerBatchMember(id, hostID string) HostKeyProbeResult {
	if id == "" {
		return hostKeyProbeFailure("TARGET_HOST_KEY_APPROVAL_STALE")
	}
	return a.probeServerInformation(hostID, id)
}

func (a *App) CheckServerBatchMember(id, probeID string) ServerInformationResult {
	a.editMu.Lock()
	if !a.serverBatchCurrentLocked(id) {
		a.editMu.Unlock()
		return informationStageFailure("", "SERVER_INFORMATION_BINDING_CHANGED")
	}
	b := a.serverBatch
	p := b.probes[probeID]
	delete(b.probes, probeID)
	if p == nil || p.execution != (p.hostID == b.execution) {
		a.editMu.Unlock()
		return informationStageFailure("", "SERVER_INFORMATION_APPROVAL_STALE")
	}
	if _, changed := a.batchPinLocked(p); changed {
		a.editMu.Unlock()
		return informationStageFailure(p.hostID, "SERVER_BATCH_KEY_CHANGED")
	}
	b.checking = true
	b.expires = time.Now().Add(2 * time.Minute)
	p.expires = b.expires
	if p.execution {
		a.pendingHostKey = &pendingExecutionHostKey{id: p.id, hostID: p.hostID, address: p.address, port: p.port, keyType: p.keyType, publicKey: p.publicKey, fingerprint: p.fingerprint, credentialGeneration: p.identity.Generation, expires: p.expires}
	}
	return a.checkInformationLocked(p, probeID, id)
}
