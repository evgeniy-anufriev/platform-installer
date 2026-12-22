package executionnode

import (
	"context"
	"crypto/ecdsa"
	"crypto/ed25519"
	"crypto/elliptic"
	"crypto/rand"
	"crypto/rsa"
	"encoding/base64"
	"fmt"
	"net"
	"os"
	"os/exec"
	"path/filepath"
	"testing"
	"time"

	"golang.org/x/crypto/ssh"
)

func probeSigner(t *testing.T, kind string) ssh.Signer {
	t.Helper()
	var key any
	var err error
	switch kind {
	case ssh.KeyAlgoED25519:
		_, key, err = ed25519.GenerateKey(rand.Reader)
	case ssh.KeyAlgoECDSA256:
		key, err = ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	case ssh.KeyAlgoRSA:
		key, err = rsa.GenerateKey(rand.Reader, 2048)
	}
	if err != nil {
		t.Fatal(err)
	}
	signer, err := ssh.NewSignerFromKey(key)
	if err != nil {
		t.Fatal(err)
	}
	return signer
}

func probeListener(t *testing.T, serve func(net.Conn)) uint16 {
	t.Helper()
	listener, err := net.Listen("tcp4", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	done := make(chan struct{})
	go func() {
		defer close(done)
		conn, err := listener.Accept()
		if err != nil {
			return
		}
		defer conn.Close()
		conn.SetDeadline(time.Now().Add(5 * time.Second))
		serve(conn)
	}()
	t.Cleanup(func() { listener.Close(); <-done })
	return uint16(listener.Addr().(*net.TCPAddr).Port)
}

func TestGoHostKeyProbeBeforeAuthentication(t *testing.T) {
	t.Setenv("PATH", t.TempDir())
	for _, kind := range []string{ssh.KeyAlgoED25519, ssh.KeyAlgoECDSA256, ssh.KeyAlgoRSA} {
		t.Run(kind, func(t *testing.T) {
			signer := probeSigner(t, kind)
			config := &ssh.ServerConfig{NoClientAuth: true, AuthLogCallback: func(ssh.ConnMetadata, string, error) {
				t.Error("probe attempted authentication")
			}}
			config.AddHostKey(signer)
			port := probeListener(t, func(conn net.Conn) {
				if server, _, _, err := ssh.NewServerConn(conn, config); err == nil {
					server.Close()
					t.Error("unexpected authenticated session")
				}
			})
			line, err := ProbeServerHostKey(t.Context(), "127.0.0.1", port)
			want := fmt.Sprintf("[127.0.0.1]:%d %s %s\n", port, kind, base64.StdEncoding.EncodeToString(signer.PublicKey().Marshal()))
			if err != nil || string(line) != want {
				t.Fatalf("key mismatch: %v", err)
			}
		})
	}
}

func TestGoHostKeyProbeCancellation(t *testing.T) {
	ctx, cancel := context.WithCancel(t.Context())
	defer cancel()
	release := make(chan struct{})
	defer close(release)
	port := probeListener(t, func(conn net.Conn) {
		var b [1]byte
		if _, err := conn.Read(b[:]); err != nil {
			t.Error(err)
			return
		}
		cancel()
		<-release // No EOF until the canceled client has returned.
	})
	start := time.Now()
	if key, err := ProbeServerHostKey(ctx, "127.0.0.1", port); err == nil || len(key) != 0 {
		t.Fatal("canceled probe returned a key")
	}
	if ctx.Err() == nil || time.Since(start) > 2*time.Second {
		t.Fatal("probe did not stop promptly on cancellation")
	}
}

type probeIdentity string

func (i probeIdentity) IdentityFile(string) (string, error) { return string(i), nil }

func TestGoHostKeyProbeViaPinnedNode(t *testing.T) {
	if _, err := exec.LookPath("ssh"); err != nil {
		t.Skip("OpenSSH client unavailable")
	}
	nodeKey := probeSigner(t, ssh.KeyAlgoED25519)
	targetKey := probeSigner(t, ssh.KeyAlgoED25519)
	for _, mismatch := range []bool{false, true} {
		t.Run(fmt.Sprint("changed=", mismatch), func(t *testing.T) {
			cfg := &ssh.ServerConfig{NoClientAuth: true}
			cfg.AddHostKey(nodeKey)
			port := probeListener(t, func(conn net.Conn) {
				server, channels, requests, err := ssh.NewServerConn(conn, cfg)
				if err != nil {
					return
				}
				defer server.Close()
				if mismatch {
					t.Error("accepted a changed Execution Node key")
					return
				}
				go ssh.DiscardRequests(requests)
				ch, ok := <-channels
				if !ok || ch.ChannelType() != "direct-tcpip" {
					t.Error("missing direct channel")
					return
				}
				var dest struct {
					Host       string
					Port       uint32
					Source     string
					SourcePort uint32
				}
				if ssh.Unmarshal(ch.ExtraData(), &dest) != nil || dest.Host != "test.invalid" || dest.Port != 2222 {
					t.Error("wrong target")
					return
				}
				tunnel, _, err := ch.Accept()
				if err != nil {
					t.Error(err)
					return
				}
				defer tunnel.Close()
				target := &ssh.ServerConfig{NoClientAuth: true}
				target.AddHostKey(targetKey)
				ssh.NewServerConn(probeChannel{conn, tunnel}, target)
			})
			pinned := nodeKey
			if mismatch {
				pinned = targetKey
			}
			file := filepath.Join(t.TempDir(), "known_hosts")
			line := fmt.Sprintf("[127.0.0.1]:%d %s", port, ssh.MarshalAuthorizedKey(pinned.PublicKey()))
			if err := os.WriteFile(file, []byte(line), 0600); err != nil {
				t.Fatal(err)
			}
			node := Node{Address: "127.0.0.1", Port: port, User: "test", HostKey: HostKeyPolicy{KnownHosts: file}}
			transport := OpenSSHTransport{Identity: probeIdentity("none"), IsolatedHostKeyTrust: true}
			guardReleased := false
			transport.CommandGuard = func() (func(), error) {
				return func() { guardReleased = true }, nil
			}
			result, err := transport.ProbeTargetHostKey(t.Context(), node, "test.invalid", 2222)
			if !guardReleased {
				t.Fatal("host key command guard not released")
			}
			if mismatch {
				if err == nil || len(result) != 0 {
					t.Error("returned key through untrusted node")
				}
			} else if err != nil || string(result) != "[test.invalid]:2222 "+string(ssh.MarshalAuthorizedKey(targetKey.PublicKey())) {
				t.Fatalf("unexpected tunnel result: %v", err)
			}
		})
	}
}

type probeChannel struct {
	net.Conn
	channel ssh.Channel
}

func (c probeChannel) Read(p []byte) (int, error)  { return c.channel.Read(p) }
func (c probeChannel) Write(p []byte) (int, error) { return c.channel.Write(p) }
func (c probeChannel) Close() error                { return c.channel.Close() }
