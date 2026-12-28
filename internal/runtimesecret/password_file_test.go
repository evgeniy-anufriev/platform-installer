package runtimesecret

import (
	"bytes"
	"testing"
	"time"

	"platform-installer/internal/secretfiles"
)

func TestPasswordFileIsolatesSession(t *testing.T) {
	now := time.Now()
	b := NewBroker(WithClock(func() time.Time { return now }))
	defer b.Close()
	binding := Binding{"project", "id"}
	password := []byte("test-file-key")
	d := RuntimeSecretInput{Purpose: "SERVICE_PASSWORD", ServiceDeployment: "redis-1", Setting: "admin"}
	fields := PasswordFields{Services: map[string]RuntimeSecretInput{"field": d}}
	if err := b.SetPendingServicePasswords(binding, "redis-1", map[string]string{"admin": "test-secret"}); err != nil {
		t.Fatal(err)
	}
	b.Set(binding, Input{Username: "tester", SSHMode: SSHPassword, SSHPassword: "test-session", ElevationMode: ElevationSudo, ElevationPassword: "test-elevation"})
	b.SetOutputEncryptionPassword(binding, []byte("test-output-password"))
	if _, err := b.EncryptPasswords(binding, PasswordFields{}, password); err != ErrPasswordFields {
		t.Fatal("partial export")
	}
	data, err := b.EncryptPasswords(binding, fields, password)
	if err != nil {
		t.Fatal(err)
	}
	plain, err := secretfiles.Decrypt(password, data, secretfiles.MaxEncryptedBytes)
	if err != nil {
		t.Fatal(err)
	}
	defer clear(plain)
	if !bytes.Equal(plain, []byte(`{"Version":1,"Project":"id","Passwords":{"field":"dGVzdC1zZWNyZXQ="}}`)) {
		t.Fatal("unexpected data exported")
	}
	b.Clear()
	b.SetPKIStorePassword(binding, "other")
	if err := b.SetPendingServicePasswords(binding, "redis-1", map[string]string{"admin": "manual", "sentinel": "manual-sentinel"}); err != nil {
		t.Fatal(err)
	}
	if err := b.SetPendingApplicationSecretValues(binding, map[string]string{"app": "manual-app"}); err != nil {
		t.Fatal(err)
	}
	deadline := b.pending.expiresAt
	now = now.Add(b.ttl / 2)
	if b.RestorePasswords(binding, PasswordFields{}, password, data) != ErrPasswordFields || b.Status(binding).PKIStorePasswordStatus != "PRESENT" {
		t.Fatal("partial load")
	}
	if err = b.RestorePasswords(binding, fields, password, data); err != nil {
		t.Fatal(err)
	}
	if !b.pending.expiresAt.Equal(deadline) || b.Status(binding).PKIStorePasswordStatus != "PRESENT" {
		t.Fatal("restore extended the session or cleared omitted password")
	}
	other := d
	other.Setting = "sentinel"
	if string(b.pending.typed[d.pendingKey()].Value) != "test-secret" || string(b.pending.typed[other.pendingKey()].Value) != "manual-sentinel" || string(b.pending.applicationValues["app"]) != "manual-app" {
		t.Fatal("expected only the saved field to change")
	}
	if b.Status(binding).Status != StatusMissing || !b.ServiceSecretsPresent(binding, []RuntimeSecretInput{d}) {
		t.Fatal("service restore")
	}
	data[len(data)-1] ^= 1
	if b.RestorePasswords(binding, fields, password, data) == nil || !b.ServiceSecretsPresent(binding, []RuntimeSecretInput{d}) {
		t.Fatal("bad ciphertext accepted")
	}
	now = deadline
	if _, err = b.EncryptPasswords(binding, fields, password); err != ErrNoPasswords {
		t.Fatal("expired")
	}
}

func TestPasswordFileOnlyUpdatesPostgres(t *testing.T) {
	b := NewBroker()
	defer b.Close()
	binding := Binding{"root", "project"}
	fields := PasswordFields{Services: map[string]RuntimeSecretInput{
		"pg":    {ServiceDeployment: "postgresql", Purpose: "SERVICE_PASSWORD", RequirementRef: "postgres-password"},
		"redis": {ServiceDeployment: "redis", Purpose: "SERVICE_PASSWORD", RequirementRef: "redis-password"},
	}}
	set := func(ref, value string) {
		t.Helper()
		if err := b.SetPendingRuntimeSecretValuesForRequirements(binding, []string{ref}, map[string]string{ref: value}); err != nil {
			t.Fatal(err)
		}
	}
	set("postgres-password", "file-pg")
	key := []byte("test-file-key")
	file, err := b.EncryptPasswords(binding, fields, key)
	if err != nil {
		t.Fatal(err)
	}
	b.Clear()
	set("postgres-password", "manual-pg")
	set("redis-password", "manual-redis")
	if err := b.RestorePasswords(binding, fields, key, file); err != nil {
		t.Fatal(err)
	}
	if string(b.pending.values["postgres-password"]) != "file-pg" || string(b.pending.values["redis-password"]) != "manual-redis" {
		t.Fatal("partial load did not preserve Redis or replace PostgreSQL")
	}
}
