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
