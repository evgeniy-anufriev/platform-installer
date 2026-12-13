package executionnode

import (
	"path"
	"strings"

	"platform-installer/internal/appconfig"
)

// Only expand Installer-owned templates. Never rewrite payloads, project
// contents, manifest component names or local SCP arguments.
func (t OpenSSHTransport) fixedPaths(template string) string {
	p := t.Paths.Effective()
	return strings.NewReplacer(appconfig.DefaultTemporaryRoot, p.TemporaryRoot,
		appconfig.DefaultDataRoot, p.DataRoot).Replace(template)
}

// Do not allow the SSH account or another user to redirect privileged
// operations through a writable parent or symlink. No chmod on existing roots.
func (t OpenSSHTransport) pathChecks() string {
	p := t.Paths.Effective()
	if p == (appconfig.ExecutionNodePaths{}).Effective() {
		return ""
	}
	var checks strings.Builder
	checks.WriteString(`set -eu
check_parent() {
  dir=$1
  while [ "$dir" != / ]; do
    [ -d "$dir" ] && [ ! -L "$dir" ] && [ "$(stat -c %u -- "$dir")" = 0 ] || exit 64
    mode=$(stat -c %a -- "$dir")
    [ "$((0$mode & 022))" = 0 ] || exit 64
    dir=$(dirname -- "$dir")
  done
}
`)
	for _, root := range []string{p.TemporaryRoot, p.DataRoot} {
		checks.WriteString("check_parent " + shellLiteral(path.Dir(root)) + "\n")
	}
	checks.WriteString(t.fixedPaths(`if [ -e /var/lib/platform-installer ] || [ -L /var/lib/platform-installer ]; then
  check_parent /var/lib/platform-installer
fi
if [ -e /var/tmp ] || [ -L /var/tmp ]; then
  [ -d /var/tmp ] && [ ! -L /var/tmp ] && [ "$(stat -c %u:%a /var/tmp)" = 0:1777 ] || exit 64
fi
`))
	return checks.String()
}

func (t OpenSSHTransport) workspaceSetup() string {
	script := t.pathChecks()
	if t.Paths.Effective().TemporaryRoot != appconfig.DefaultTemporaryRoot {
		script += t.fixedPaths(`if [ ! -e /var/tmp ]; then
  sudo -n mkdir -m 1777 -- /var/tmp
fi
`)
	}
	return script + t.fixedPaths(reconcileWorkspaceOwnershipScript)
}
