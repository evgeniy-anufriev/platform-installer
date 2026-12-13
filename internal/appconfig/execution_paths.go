package appconfig

import (
	"path"
	"regexp"
	"strings"
)

const (
	DefaultTemporaryRoot = "/var/tmp"
	DefaultDataRoot      = "/var/lib/platform-installer"
)

// These are remote POSIX paths even when the desktop runs on Windows.
type ExecutionNodePaths struct {
	TemporaryRoot string `yaml:"temporaryRoot"`
	DataRoot      string `yaml:"dataRoot"`
}

func (p ExecutionNodePaths) Effective() ExecutionNodePaths {
	if p.TemporaryRoot == "" {
		p.TemporaryRoot = DefaultTemporaryRoot
	}
	if p.DataRoot == "" {
		p.DataRoot = DefaultDataRoot
	}
	return p
}

var remoteDirectory = regexp.MustCompile(`^(/[A-Za-z0-9_][A-Za-z0-9_.-]{0,127})+$`)

func (p ExecutionNodePaths) Validate() error {
	p = p.Effective()
	for _, root := range []string{p.TemporaryRoot, p.DataRoot} {
		if len(root) > 512 || !remoteDirectory.MatchString(root) || path.Clean(root) != root {
			return &Error{Code: "APPLICATION_CONFIG_EXECUTION_PATH_INVALID"}
		}
	}
	if strings.HasPrefix(p.DataRoot+"/", p.TemporaryRoot+"/") || strings.HasPrefix(p.TemporaryRoot+"/", p.DataRoot+"/") {
		return &Error{Code: "APPLICATION_CONFIG_EXECUTION_PATH_INVALID"}
	}
	return nil
}
