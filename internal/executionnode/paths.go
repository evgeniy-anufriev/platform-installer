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

// Configured directory owners are trusted by the operator. Reject symlinks
// and group/other writes on ancestors without changing their permissions.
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
    [ ! -L "$dir" ] || exit 64
    if [ -e "$dir" ]; then
      [ -d "$dir" ] || exit 64
      mode=$(stat -c %a -- "$dir")
      [ "$((0$mode & 022))" = 0 ] || exit 64
    fi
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
  [ -d /var/tmp ] && [ ! -L /var/tmp ] && [ "$(stat -c %a /var/tmp)" = 1777 ] || exit 64
fi
`))
	return checks.String()
}

func (t OpenSSHTransport) workspaceSetup() string {
	p := t.Paths.Effective()
	var script strings.Builder
	script.WriteString(t.pathChecks())
	script.WriteString(`set -eu
uid=$(id -u)
changed=no
ensure_parents() {
  remaining=${1#/}
  parent=
  while [ -n "$remaining" ]; do
    parent=$parent/${remaining%%/*}
    [ ! -L "$parent" ] || exit 64
    if [ ! -e "$parent" ]; then
      sudo -n mkdir -m 0755 -- "$parent"
      sudo -n chown -h -- "$uid:0" "$parent"
      changed=yes
    fi
    [ -d "$parent" ] || exit 64
    [ "$remaining" != "${remaining#*/}" ] || break
    remaining=${remaining#*/}
  done
}
`)
	for _, root := range []string{p.TemporaryRoot, p.DataRoot} {
		script.WriteString("ensure_parents " + shellLiteral(path.Dir(root)) + "\n")
	}
	script.WriteString(t.fixedPaths(`if [ ! -e /var/tmp ]; then
  sudo -n mkdir -m 1777 -- /var/tmp
  changed=yes
fi
`))
	script.WriteString(t.fixedPaths(reconcileWorkspaceOwnershipScript))
	return script.String()
}
