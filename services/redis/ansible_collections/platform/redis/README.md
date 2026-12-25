# Platform Redis collection

`platform.redis.redis_tls` manages TLS-only Redis standalone and Sentinel HA.

In `sentinel-ha` assign exactly three Redis roles and three Sentinel roles.
A member can run either role or both. For example, assign Redis to redis-1
through redis-3 on bro-01 through bro-03, and Sentinel to sentinel-1 through
sentinel-3 on mon-01 through mon-03. Mixed placements are supported too.
Each role uses its own base port plus the zero-based index of its sorted
member ID. The first Redis ID is the Sentinel master name.
Changing placement does not migrate existing data or remove old units.
