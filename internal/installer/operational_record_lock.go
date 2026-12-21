package installer

import (
	"errors"
	"os"
)

// LockOperationalRecord serializes short updates to an Installer-owned record.
// The caller supplies the path in its guarded per-user storage.
func LockOperationalRecord(path string) (func(), error) {
	file, err := openWriterLockFile(path)
	if err != nil {
		return nil, err
	}
	info, err := os.Lstat(path)
	opened, statErr := file.Stat()
	if err != nil || statErr != nil || !info.Mode().IsRegular() || !os.SameFile(info, opened) {
		file.Close()
		return nil, errors.New("LOCAL_RUN_RECORD_INVALID")
	}
	unlock, acquired, err := tryProcessFileLock(file)
	if err != nil || !acquired {
		file.Close()
		return nil, errors.New("LOCAL_RUN_RECORD_BUSY")
	}
	return func() {
		_ = unlock()
		_ = file.Close()
	}, nil
}
