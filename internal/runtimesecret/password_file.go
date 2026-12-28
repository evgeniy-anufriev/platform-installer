package runtimesecret

import (
	"bytes"
	"encoding/json"
	"errors"
	"unicode/utf8"

	"platform-installer/internal/secretfiles"
)

// PasswordFields contains only destinations derived from the open saved project.
// Keys in the encrypted file identify the destination, never a transport lease.
type PasswordFields struct {
	Applications map[string]string
	Services     map[string]RuntimeSecretInput
}

type passwordFile struct {
	Version   int
	Project   string
	Passwords map[string][]byte
}

var ErrNoPasswords = errors.New("NO_PROJECT_PASSWORDS")
var ErrPasswordFields = errors.New("PROJECT_PASSWORD_FIELDS_CHANGED")

func (b *Broker) EncryptPasswords(binding Binding, fields PasswordFields, password []byte) ([]byte, error) {
	b.mu.Lock()
	defer b.mu.Unlock()
	p := b.pending
	if p == nil || p.binding != binding || !b.now().Before(p.expiresAt) {
		return nil, ErrNoPasswords
	}
	data := passwordFile{1, binding.ID, map[string][]byte{}}
	// Never overwrite a previous file with an incomplete export when a
	// descriptor disappeared or the local service catalog is unavailable.
	matchedApps := make(map[string]bool)
	matchedValues := make(map[string]bool)
	matchedTyped := make(map[string]bool)
	if len(p.pkiStorePassword) > 0 {
		data.Passwords["pki"] = p.pkiStorePassword
	}
	for id, key := range fields.Applications {
		if value := p.applicationValues[key]; len(value) > 0 {
			matchedApps[key] = true
			data.Passwords[id] = value
		}
	}
	for id, d := range fields.Services {
		if d.Purpose != "SERVICE_PASSWORD" {
			return nil, ErrPasswordFields
		}
		value := p.values[d.RequirementRef]
		if d.Setting != "" {
			value = p.typed[d.pendingKey()].Value
		}
		if len(value) > 0 {
			if d.Setting != "" {
				matchedTyped[d.pendingKey()] = true
			} else {
				matchedValues[d.RequirementRef] = true
			}
			data.Passwords[id] = value
		}
	}
	if len(matchedApps) != len(p.applicationValues) || len(matchedValues) != len(p.values) {
		return nil, ErrPasswordFields
	}
	for key, input := range p.typed {
		if input.Purpose == "SERVICE_PASSWORD" && !matchedTyped[key] {
			return nil, ErrPasswordFields
		}
	}
	if len(data.Passwords) == 0 {
		return nil, ErrNoPasswords
	}
	plain, err := json.Marshal(data)
	if err != nil {
		return nil, secretfiles.ErrFile
	}
	defer clear(plain)
	return secretfiles.Encrypt(password, plain)
}

func (b *Broker) RestorePasswords(binding Binding, fields PasswordFields, password, ciphertext []byte) error {
	plain, err := secretfiles.Decrypt(password, ciphertext, secretfiles.MaxEncryptedBytes)
	if err != nil {
		return secretfiles.ErrFile
	}
	defer clear(plain)
	var data passwordFile
	defer func() { zeroSecretMap(data.Passwords) }()
	if json.Unmarshal(plain, &data) != nil || data.Version != 1 || len(data.Passwords) == 0 {
		return secretfiles.ErrFile
	}
	canonical, err := json.Marshal(data)
	defer clear(canonical)
	if err != nil || !bytes.Equal(plain, canonical) {
		return secretfiles.ErrFile
	}
	if binding.Root == "" || binding.ID == "" || data.Project != binding.ID {
		return ErrPasswordFields
	}

	// Validate the entire input before changing any live session data.
	apps, values := map[string][]byte{}, map[string][]byte{}
	typed := map[string]RuntimeSecretInput{}
	for id, v := range data.Passwords {
		if !utf8.Valid(v) || len(v) == 0 || len(v) > 4096 {
			return secretfiles.ErrFile
		}
		if id == "pki" {
			continue
		}
		if key, ok := fields.Applications[id]; ok {
			if len(key) > 128 || (!applicationSecretSourcePattern.MatchString(key) && !pendingApplicationFieldPattern.MatchString(key)) {
				return ErrPasswordFields
			}
			apps[key] = v
			continue
		}
		d, ok := fields.Services[id]
		if !ok || d.Purpose != "SERVICE_PASSWORD" || d.ServiceDeployment == "" || len(d.ServiceDeployment) > 128 {
			return ErrPasswordFields
		}
		if d.Setting == "" {
			values[d.RequirementRef] = v
			continue
		}
		d.Value = v
		typed[d.pendingKey()] = d
	}
	b.mu.Lock()
	defer b.mu.Unlock()
	p := b.pendingForBindingLocked(binding)
	// Merge before validating the limits. Never clear a field absent from
	// the file. The next descriptor refresh promotes the merged entries.
	for key, v := range p.applicationValues {
		if _, ok := apps[key]; !ok {
			apps[key] = v
		}
	}
	for key, v := range p.values {
		if _, ok := values[key]; !ok {
			values[key] = v
		}
	}
	var total int
	for _, v := range apps {
		total += len(v)
	}
	if len(apps) > maxPendingApplicationSecretValues || total > 65536 || (len(values) > 0 && !validRuntimeSecretMap(values)) {
		return ErrPasswordFields
	}
	apps, values = cloneSecretMap(apps), cloneSecretMap(values)
	zeroSecretMap(p.applicationValues)
	p.applicationValues = apps
	zeroSecretMap(p.values)
	p.values = values
	if v, ok := data.Passwords["pki"]; ok {
		zero(p.pkiStorePassword)
		p.pkiStorePassword = bytes.Clone(v)
	}
	if p.typed == nil {
		p.typed = map[string]RuntimeSecretInput{}
	}
	for k, d := range typed {
		zeroRuntimeSecretInput(p.typed[k])
		d.Value = bytes.Clone(d.Value)
		p.typed[k] = d
	}
	return nil
}
