# evpn_cloud_infra

Configures the cloud-side EVPN relay: terminates WireGuard from the
on-prem appliance (with `ipsec`, the AWS VPN ends at the TGW instead) and
configures FRR as a route relay (not a VTEP) between the on-prem appliance
and the workload-side VTEPs, preserving VTEP IPs end-to-end via
`attribute-unchanged next-hop`.

For `tunnel.type: ipsec`, AWS terminates the VPN: the relay peers only in `l2vpn evpn` with each
`onprem_appliances` host's `tunnel.onprem_ip`, and VXLAN goes directly between VTEPs through the TGW.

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
`frr_kubernetes_label` select the source (defaults `openshift-frr-k8s` and
`app=frr-k8s`), and the role reads running frr-k8s
pods on the Ansible controller into `cloud_workload`.

## Health checks

Use `tasks_from: health_check` to check an already configured relay without
running deployment tasks. It checks the FRR container, BGP sessions and
received EVPN prefixes from the appliance and — when
`evpn_health_check_workload` is true (default false) — every workload peer,
absence of VXLAN interfaces, and WireGuard handshake presence when selected.

Health checks share the complete `main` argument spec: supply the normal relay
deployment inputs, including `private_ip`, `tunnel`, `bgp`, and `stretches`,
even where the checks consume only a subset. Workload peer `private_ip` values
come from `cloud_workload`; if that group is empty, the same controller-side
frr-k8s discovery described above runs. See the `health_check` entry in
[`meta/argument_specs.yml`](meta/argument_specs.yml).

The public `network.evpn_gateway.health_check` playbook runs these checks
against `cloud_infra` and the appliance checks against `onprem_appliances`.
Regular Deploy and Health-Check keep that behavior and the native Kubernetes
client's existing authentication resolution, including kubeconfig. The reusable
`discover_peers` entry point also accepts `evpn_peer_observation_only: true` for
governed callers. That mode uses the same native Kubernetes authentication
without extra connection probes and returns normalized `_evpn_cloud_infra_observed_workload_peers` and
`_evpn_cloud_infra_workload_peer_source` facts without calling `add_host`. AAP uses these
nonsecret observations for approval/revalidation; tokens and raw API responses
are suppressed. Duplicate pods on the same node are normalized; conflicting
node addresses or gateway-name collisions fail before inventory population.

## Requirements

- Set `private_ip` to the relay's private IPv4 address without a prefix.
- `tunnel.onprem_ip` must be an IPv4 address without a prefix. The three BGP ASNs must be
  distinct and in 1-4294967295.
- `bgp.max_prefix` must be in 1-4294967295 (default `1000`).
- For WireGuard, set a distinct IPv4 `tunnel.cloud_ip` without a prefix inside `tunnel.network_cidr`
  (default `10.44.44.0/24`) and `tunnel.port` in 1-65535. Supply each stretch's IPv4 network CIDR
  in `stretches[].subnet`, matching the on-prem/workload stretch list. Per-stretch VLANs, names
  and gateways are not required by this role.

- The relay reads the BGP peer address and ASN from each host in
  `onprem_appliances` and enables BFD for multihoming. A standalone relay
  without that group can peer with one appliance using the relay's configured
  `tunnel.onprem_ip` and `bgp.onprem_asn`. A multihomed pair requires appliance
  inventory even when only the relay is deployed.
  WireGuard uses the relay's configured `tunnel.onprem_ip` for its client peer.

## Known limitations (tracked, not fixed by this role)

- The relay re-advertises every EVPN route from each peer with no
  route-map/prefix-list/route-target filtering beyond a defensive
  `maximum-prefix`; see `templates/frr-infra-relay.conf.j2`.
- WireGuard key generation/loading (`tasks/wireguard_keys.yml`) only runs
  for `tunnel.type: wireguard`; every task touching key material sets
  `no_log: true`.

## Additive deployment

Additive deployment currently supports WireGuard only; IPsec and direct-connect
are rejected during input validation, before live checks or host changes.

The shared Collection Deploy playbook supports `evpn_add_stretch: true` with a
complete `stretches` target and `evpn_requested_stretch`. An optional
`evpn_stretch_additions` list includes independent reviewed pending additions
from SCM; otherwise only the survey addition is applied. It validates relevant
live ownership before changing hosts, skips destructive cleanup and preserves
existing stretches. `evpn_validate_only: true` runs the same path read-only for
native AAP preflight. Full deployment retains its normal reconciliation behavior.
The relay's saved `/etc/wireguard/wg0.conf` must contain one peer matching the live
tunnel and exactly one `AllowedIPs` setting in that peer.
See [the Add-Stretch guide](../../aap/OPERATIONS.md#add-stretch-survey-and-safe-operation)
for native inventory ownership, approval, survey inputs and retry behavior.
