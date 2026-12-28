package installer

import (
	"context"
	"crypto/rand"
	"errors"
	"os"
	"time"

	"platform-installer/internal/secretfiles"
)

const passwordFileName = "runtime-inputs.age"

func ReadPasswordFile(root string) ([]byte, error) {
	project, err := openExportSourceDirectory(root)
	if err != nil {
		return nil, secretfiles.ErrFile
	}
	defer project.close()
	data, _, err := project.readFile([]string{"secrets", passwordFileName}, secretfiles.MaxEncryptedBytes)
	if err != nil || len(data) == 0 {
		return nil, secretfiles.ErrFile
	}
	return data, nil
}

// Publish only ciphertext. All writes and the atomic replacement use the
// same opened directory, never paths selected by the UI.
func WritePasswordFile(ctx context.Context, root, revision string, data []byte) error {
	if len(data) == 0 || len(data) > secretfiles.MaxEncryptedBytes {
		return secretfiles.ErrFile
	}
	clean, err := cleanRoot(root)
	if err != nil {
		return secretfiles.ErrFile
	}
	release, err := acquireWriterLock(ctx, clean, 5*time.Second)
	if err != nil {
		return secretfiles.ErrFile
	}
	defer release()
	if current, err := ProjectRevision(clean); err != nil || current != revision {
		return secretfiles.ErrFile
	}
	project, err := os.OpenRoot(clean)
	if err != nil {
		return secretfiles.ErrFile
	}
	defer project.Close()
	if err = project.Mkdir("secrets", 0700); err != nil && !errors.Is(err, os.ErrExist) {
		return secretfiles.ErrFile
	}
	before, err := project.Lstat("secrets")
	if err != nil || !before.IsDir() || pathEntryUnsafe(before) {
		return secretfiles.ErrFile
	}
	dir, err := project.OpenRoot("secrets")
	if err != nil {
		return secretfiles.ErrFile
	}
	defer dir.Close()
	held, err := dir.Stat(".")
	if err != nil || !os.SameFile(before, held) {
		return secretfiles.ErrFile
	}
	old, err := dir.Lstat(passwordFileName)
	if err == nil {
		if !old.Mode().IsRegular() || pathEntryUnsafe(old) {
			return secretfiles.ErrFile
		}
	} else if !errors.Is(err, os.ErrNotExist) {
		return secretfiles.ErrFile
	}
	temp := ".runtime-inputs-" + rand.Text() + ".tmp"
	f, err := dir.OpenFile(temp, os.O_CREATE|os.O_EXCL|os.O_WRONLY, 0600)
	if err != nil {
		return secretfiles.ErrFile
	}
	defer dir.Remove(temp)
	_, err = f.Write(data)
	if err == nil {
		err = f.Sync()
	}
	if closeErr := f.Close(); err != nil || closeErr != nil {
		return secretfiles.ErrFile
	}
	current, err := project.Lstat("secrets")
	if err != nil || pathEntryUnsafe(current) || !os.SameFile(held, current) || ctx.Err() != nil {
		return secretfiles.ErrFile
	}
	if dir.Rename(temp, passwordFileName) != nil {
		return secretfiles.ErrFile
	}
	return nil
}
