# Security and trust boundaries

Report concerns privately through GitHub private vulnerability reporting when available. If it is unavailable, use a public issue only to request a private channel. Omit any sensitive details. Include the affected release, expected decision and a minimal synthetic example in private correspondence. Never send a database, real calendar, identity map, signing key or client log.

Review the latest 1.x patch before deploying. The maintainer offers best-effort triage with no guaranteed response time. Track fixes through the changelog and release checksums.

This tool assumes a trusted host and administrators, independent human operators, protected local transport, accurate UTC, authentic exports and reliable external storage for the public pin and latest event heads. A privileged host can falsify input, replace state or use signing keys. Local SQLite audit records are operational evidence. The signed history detects edits and, with an external head, omissions. It cannot prove a human reviewed a ticket. Command authentication does not provide encrypted transport. Never expose the Compose service to a network of untrusted clients.

If trust is lost, stop transfers, retain responsibility with the incident commander, preserve independently verified evidence, restrict the affected host and reconcile with the source system. Follow [recovery](docs/maintenance.md) with new keys before resuming. Scope pilots to a single tenant and keep all exports local.
