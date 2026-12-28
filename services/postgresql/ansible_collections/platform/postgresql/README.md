# `platform.postgresql.postgresql`

The standalone and HA profiles use PostgreSQL 16.14 on RED OS, 15.x on ALT SP
(`c10f2`) and 16.x on ALT p11. HA uses `pg_auto_failover` 2.1 on SP and 2.2
on the other two platforms. Select `--target-os altlinux` for SP or
`--target-os altlinux-p11` for p11 when building a bundle on RED OS.
ALT requires the corresponding configured APT-RPM repository and a current
index. The role checks the OS branch, server, client, contrib and OpenSSL
builds, adding the failover package only in HA mode. It rejects a conflicting
installed PostgreSQL build before cleanup or isolation. It never changes
repositories or migrates data between majors. User-owned configuration stores only a
username and runtime `SecretRef`; password values never enter inventory,
generated state, argv or evidence.

`platform_postgresql_clean_install=true` is an invocation-only destructive
cleanup. It requires `platform_postgresql_confirm_destructive_reset` to equal
the PostgreSQL service name, stops the selected unit, removes only the
deployment-owned data/config/log and pg_autoctl state paths, and never removes
installed packages or shared system PostgreSQL paths.
