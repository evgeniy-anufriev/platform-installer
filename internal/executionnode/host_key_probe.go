package executionnode

import (
	"context"
	"encoding/base64"
	"errors"
	"fmt"
	"io"
	"net"
	"os/exec"
	"regexp"
	"strconv"
	"time"

	"golang.org/x/crypto/ssh"

	"platform-installer/internal/commandwindow"
)

var probeHostName = regexp.MustCompile(`^[A-Za-z0-9][A-Za-z0-9.-]{0,252}$`)
var errProbeFailed = errors.New("TARGET_HOST_KEY_PROBE_FAILED")

func probeEndpoint(address string, port uint16) (string, error) {
	if port == 0 || (net.ParseIP(address) == nil && !probeHostName.MatchString(address)) {
		return "", errProbeFailed
	}
	return net.JoinHostPort(address, strconv.Itoa(int(port))), nil
}

// ProbeServerHostKey contacts the saved endpoint directly for server information
// or Execution Node trust. It does not authenticate or change any trusted key.
func ProbeServerHostKey(ctx context.Context, address string, port uint16) ([]byte, error) {
	endpoint, err := probeEndpoint(address, port)
	if err != nil {
		return nil, err
	}
	ctx, cancel := context.WithTimeout(ctx, 5*time.Second)
	defer cancel()
	conn, err := (&net.Dialer{}).DialContext(ctx, "tcp", endpoint)
	if err != nil {
		return nil, errProbeFailed
	}
	return readHostKey(ctx, conn, address, port)
}

// ProbeTargetHostKey keeps the existing hop through the pinned Execution Node.
// Only that hop uses credentials. Forwarding failure must never fall back to
// connecting to the target from the workstation.
func (t OpenSSHTransport) ProbeTargetHostKey(ctx context.Context, node Node, address string, port uint16) ([]byte, error) {
	endpoint, err := probeEndpoint(address, port)
	if err != nil || t.Runner != nil {
		return nil, errProbeFailed
	}
	ctx, cancel := context.WithTimeout(ctx, 9*time.Second)
	defer cancel()
	identity, err := t.identityFile(node.CredentialRef)
	if err != nil {
		return nil, errProbeFailed
	}
	release, err := t.acquireCommandGuard(ctx)
	if err != nil {
		return nil, errProbeFailed
	}
	defer release()
	args := append(t.base(node, identity), "-W", endpoint, node.User+"@"+node.Address)
	cmd := exec.CommandContext(ctx, "ssh", args...)
	commandwindow.Configure(cmd)
	// Own the stdin copy so that early rejection of the node's key lets
	// cmd.Wait return immediately, even while the handshake waits for a banner.
	stdin, err := cmd.StdinPipe()
	if err != nil {
		return nil, errProbeFailed
	}
	defer stdin.Close()
	client, bridge := net.Pipe()
	cmd.Stdout = bridge
	cmd.WaitDelay = time.Second
	copied := make(chan struct{})
	go func() {
		defer close(copied)
		_, _ = io.Copy(stdin, bridge)
	}()
	done := make(chan struct{})
	go func() {
		defer close(done)
		defer bridge.Close()
		// The handshake below deliberately closes the stream before authentication.
		_ = (osRunner{password: t.Password}).execute(ctx, cmd)
	}()
	result, err := readHostKey(ctx, client, address, port)
	cancel()
	bridge.Close()
	<-done
	<-copied
	return result, err
}

// readHostKey owns conn. Abort the exchange at the verified host-key callback,
// before any user authentication. Only our deliberate stop returns a candidate
// for the existing fingerprint display and explicit approval flow.
func readHostKey(ctx context.Context, conn net.Conn, address string, port uint16) ([]byte, error) {
	defer conn.Close()
	stop := context.AfterFunc(ctx, func() { conn.Close() })
	defer stop()
	observed := errors.New("host key observed")
	var candidate ssh.PublicKey
	config := &ssh.ClientConfig{
		HostKeyAlgorithms: []string{ssh.KeyAlgoED25519, ssh.KeyAlgoECDSA256, ssh.KeyAlgoRSASHA512, ssh.KeyAlgoRSASHA256},
		HostKeyCallback: func(_ string, _ net.Addr, key ssh.PublicKey) error {
			candidate = key
			return observed
		},
	}
	session, _, _, err := ssh.NewClientConn(conn, address, config)
	if err == nil {
		session.Close()
		return nil, errProbeFailed
	}
	if !errors.Is(err, observed) || ctx.Err() != nil || candidate == nil {
		return nil, errProbeFailed
	}
	if port != 22 {
		address = fmt.Sprintf("[%s]:%d", address, port)
	}
	return []byte(fmt.Sprintf("%s %s %s\n", address, candidate.Type(), base64.StdEncoding.EncodeToString(candidate.Marshal()))), nil
}
