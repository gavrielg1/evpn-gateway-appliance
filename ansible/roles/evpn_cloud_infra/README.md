# evpn_cloud_infra

Configures the cloud-side EVPN relay: terminates the transport from the
on-prem appliance and configures FRR as a route relay (not a VTEP) between
the on-prem appliance and the workload-side VTEPs, preserving VTEP IPs
end-to-end via `next-hop-unchanged`.

This role also owns `tasks/wireguard_keys.yml`, shared with
`evpn_onprem_appliance` via `include_role` (not a hardcoded path — see that
role's comment for why).

See [`meta/argument_specs.yml`](meta/argument_specs.yml) for the full input
schema (`tunnel`, `bgp`, `stretches`).

## Workload-side peering

The relay peers with every host in the `cloud_workload` inventory group,
reading `private_ip` from each host's vars and `workload_asn` from the role
input. Record the peers manually in the inventory, or leave the group empty
and let the role discover them: `frr_kubernetes_namespace` and
`frr_kubernetes_label` must then be set, and the role reads running frr-k8s
pods on the Ansible controller into `cloud_workload`.

## Requirements

- Set `private_ip` to the relay's private IPv4 address without a prefix.
- `tunnel.onprem_ip` must be an IPv4 address without a prefix. The three BGP ASNs must be
  distinct and in 1-4294967295.
- `bgp.max_prefix` must be in 1-4294967295 (default `1000`).
- For WireGuard, set a distinct IPv4 `tunnel.cloud_ip` without a prefix inside `tunnel.network_cidr`
  (default `10.44.44.0/24`) and `tunnel.port` in 1-65535. Supply each stretch's IPv4 network CIDR
  in `stretches[].subnet`, matching the on-prem/workload stretch list. Per-stretch VLANs, names
  and gateways are not required by this role.

## Known limitations (tracked, not fixed by this role)

- The relay re-advertises every EVPN route from each peer with no
  route-map/prefix-list/route-target filtering beyond a defensive
  `maximum-prefix`; see `templates/frr-infra-relay.conf.j2`.
- WireGuard key generation/loading (`tasks/wireguard_keys.yml`) only runs
  for `tunnel.type: wireguard`; every task touching key material sets
  `no_log: true`.

## WireGuard identity storage

`wg_key_storage_backend` defaults to `openshift_secret` when
`KUBERNETES_SERVICE_HOST` is set, otherwise `local_file`. The local backend retains
`{{ playbook_dir }}/../.wg-keys/keys.yml` with directory mode 0700 and file mode 0600.
Pod jobs use the Opaque Secret `wg_keys_secret_name` (default
`evpn-gateway-wg-keys`), with the four-key YAML map in its `keys.yml` data entry.
`wg_keys_secret_namespace` overrides `POD_NAMESPACE` and the mounted ServiceAccount
namespace. The job identity needs get/create/patch/update access to that Secret.
Precreate the empty Secret to avoid granting create; no delete/list is required.

Existing private identities are preserved; missing public keys are derived and
verified. Missing private keys with existing public identities and mismatched pairs
fail for reviewed recovery. API errors never fall back to ephemeral local files.
Secret writes use the observed resourceVersion; conflicting writers fail. Keep
all fabric writers serialized and back up the Secret; base64 is not encryption.
Migrate the existing local key file before the first pod run on a deployed fabric.
Source-only AAP setup and RBAC examples are in `extensions/cac/README.md`.
