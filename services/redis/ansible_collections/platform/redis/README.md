# Platform Redis collection

`platform.redis.redis_tls` manages TLS-only Redis standalone and Sentinel HA.

In `sentinel-ha` assign at least two Redis roles and at least three Sentinel roles.
Choose both counts independently at initial deployment. The package sets no
upper limit on either count. Sentinel quorum is a majority of Sentinel instances
(five for nine Sentinels). Verify expects one master, all other Redis instances
replicating, and all Sentinels reporting the same master.
Adding members to a running cluster is outside the scope of Apply.

A member can run either role or both. For example, assign Redis to redis-1
through redis-3 on bro-01 through bro-03, and Sentinel to sentinel-1 through
sentinel-3 on mon-01 through mon-03. Mixed placements are supported too.
Each role uses its own base port plus the zero-based index of its sorted
member ID. The first Redis ID is the Sentinel master name.
Changing placement does not migrate existing data or remove old units.

## ACL preparation failures

The ACL preparation task runs with `no_log`. On failure, read the following
task named «Причина ошибки подготовки ACL Redis или Sentinel» on the same host.
The deployment still fails. For each failed listener, the message includes a
fixed reason and any available stage, exception category, system error number
and process return code. For example, `errno=40 ELOOP` during locking on Linux
can indicate a symbolic link at `.application-accounts.lock`. Inspect the file
type and ownership before changing anything.

Ansible can fail before the module starts, in which case the listener, stage
or exception type may be unavailable. A missing return code does not imply
success. The diagnostic never copies command output, exception messages,
tracebacks, file paths or credentials into the public task.
