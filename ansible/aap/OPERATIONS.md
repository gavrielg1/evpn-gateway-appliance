# Run EVPN Gateway operations on AAP

Complete [AAP initialization and configuration](README.md) before using this
guide. Operations run through the configured AAP Job Templates and approval
workflows, using your provisioned gateway inventory, credentials and EE. UI paths
below refer to AAP 2.7; do not launch gateway operation playbooks manually as a
substitute for the governed workflows.

| Entry | Behavior |
| --- | --- |
| `EVPN Gateway - Deploy Workflow` | Optional SCM sync -> survey/inventory preflight -> native approval -> context revalidation -> existing deploy and post-health |
| `EVPN Gateway - Add-Stretch Workflow` | Optional SCM sync -> addition preflight -> approval -> revalidation -> additive apply -> health; save inventory only in AAP-owned mode |
| `EVPN Gateway - Health-Check` | Standalone/scheduled read-only managed-host validation |

Gateway OS / appliance image Upgrade through bootc is planned for a future delivery.

## Deploy

**Survey inputs.**

Deploy and its single governed workflow expose the same native survey. Operators
launch a workflow, answer its survey, review the target and submit for approval;
they do not need Execute permission on raw deploy. Every launch uses the complete
fabric inventory; partial host limits are disabled.

| Prompt | Collection input | Validation boundary |
| --- | --- | --- |
| Complete stretch list (JSON textarea) | `stretches` | Nonempty array; existing Collection validates VLAN 2-4094, names, subnets, gateways and duplicates |
| On-prem / relay / workload ASN | `bgp.onprem_asn`, `bgp.infra_asn`, `bgp.workload_asn` | Integer 1-4294967295; Collection requires three distinct ASNs |
| Maximum prefixes | `bgp.max_prefix` | Integer 1-4294967295 |
| Transport | `tunnel.type` | WireGuard only; other end-to-end transports are not qualified here |
| Tunnel endpoints / network | `tunnel.onprem_ip`, `tunnel.cloud_ip`, `tunnel.network_cidr` | Collection validates IPv4 addresses, canonical network and membership |
| WireGuard UDP port | `tunnel.port` | Integer 1-65535 |

Every stretch requires `vlan`, `name`, `subnet`, `onprem_gateway` and
`cloud_gateway`. The cloud gateway is required by canonical post-deployment
health; missing, blank or non-string values are rejected before gateway changes.
The full stretch array can contain multiple entries. For example:

```json
[
  {"vlan": 100, "name": "example-a", "subnet": "198.51.100.0/25", "onprem_gateway": "198.51.100.1", "cloud_gateway": "198.51.100.2"},
  {"vlan": 200, "name": "example-b", "subnet": "198.51.100.128/25", "onprem_gateway": "198.51.100.129", "cloud_gateway": "198.51.100.130"}
]
```

This is **full deploy**, not additive stretch expansion. Always provide every
desired stretch. An empty array or malformed JSON is rejected; duplicate VLANs,
equal ASNs and invalid addressing fail through Collection validation
before host mutation. A new-VLAN-only list can remove omitted owned network
resources during reconciliation and is not an add-stretch request.

Every question is required and has no default answer. `user_inputs.yml` supplies
resource references and setup settings; deployment answers come from the launch
survey. Fixed object names do not fix deployment values.

Preflight rejects empty/missing relay or appliance groups, hosts assigned to both
roles, and duplicate management addresses before contacting a managed host.
The Collection validates product inputs before mutation and performs
post-deployment health checks.

Declare workload peers and each `private_ip` in `cloud_workload`, or leave the
group empty for Collection discovery. For discovery, provide the native Kubernetes
connection and reviewed namespace/selector settings described in the
[setup guide](README.md#prerequisites). Preflight records discovered node names,
addresses and source; execution queries again before mutation and stops if any
change. Only the approved set becomes job-local inventory, with no persistent
inventory writes for discovered hosts. Add-Stretch rejects changes to existing
relay workload neighbors; use governed Deploy for topology changes.

Survey answers do not write back to inventory. Before deployment, the complete
`stretches`, `bgp` and `tunnel` survey target must match saved
inventory on every relay/appliance; stretch list ordering alone may differ. Use
the full typed mappings shown above, including the fields prompted by the survey.
A mismatch fails before product mutation. Follow the
[approved-context rules](#approval-concurrency-and-retries) while a request is
pending. Secrets belong in credentials, never survey JSON.

**Launch a deployment.**

1. Complete [initialization and resource verification](README.md#verify-the-configured-resources)
   and verify gateway SSH/become access. Keep scheduling and webhooks disabled
   until the fabric is ready. Check [WireGuard identity retention](#approval-concurrency-and-retries)
   before deploying to an existing fabric.
2. Save/import the complete desired inventory and review it in AAP. For an
   already deployed fabric, run Health-Check before preparing a new full Deploy.
3. Open **Automation Execution > Templates > EVPN Gateway - Deploy Workflow > Launch**
   as a deploy operator. Enter all survey values to match that saved target.
4. Wait for preflight, then have an approver review its artifacts and approve
   the request. Initial deployment has no full-fabric pre-health gate because
   unconfigured hosts cannot pass it.
5. Execution revalidates the approved context, invokes the Collection deployment
   and performs its post-deployment health checks. Inspect the workflow's Deploy
   job **Output** and recap; investigate any failure before another request.
6. Launch [Health-Check](#health-check) as a health-authorized user. Enable its
   schedule only after deployment and manual health validation succeed.

Use normal execution mode for Deploy and Add-Stretch. Check mode is rejected;
these workflows do not provide a complete deployment dry run.

## Add-stretch survey and safe operation

Use **EVPN Gateway - Add-Stretch Workflow** to add one VLAN to an existing fabric.
In native/local-file mode, AAP inventory owns persistent stretch state. The survey
constructs the complete target from that state plus the requested addition;
you do not edit inventory or `user_inputs.yml` for each VLAN.

Keep the shared `stretches` list at inventory level, without host/child-group
overrides. See [inventory ownership and local-file alignment](README.md#provide-your-inventory)
for how successful additions are retained and how to update your local copy.

Git-managed (`scm`) inventory retains Git as its authority. Add-Stretch is also
available in this mode, but the requested addition must already be present in the
reviewed complete Git target. AAP never patches SCM inventory or writes back to
Git. See [SCM additions](#add-stretch-survey-and-safe-operation).

**SCM inventory.**

Use the configured SCM inventory/source and
[its synchronization policy](README.md#provide-your-inventory). Shared
`stretches` must remain at inventory level, normally in `group_vars/all.yml`.

1. Supply a reviewed existing-state baseline. Normally the last successful
   managed Deploy/Add-Stretch job supplies it through native artifacts. For an
   existing fabric without that evidence, put its complete existing stretch
   definitions in `aap_evpn_add_stretch_baseline` at inventory level in Git. Use the
   same list-of-mappings schema as `stretches`; include every existing VLAN and
   all its settings. This is a reviewed before-state, not a copy of the new
   target with a guessed VLAN removed. No full Deploy is required for enrollment.
2. Commit and review the complete previous state plus the requested addition in
   inventory Git. Set the nonsecret inventory variable
   `aap_evpn_inventory_operation: add-stretch` in that change. This marker prevents the
   Deploy webhook from applying the same revision as a full deployment.
3. Launch **EVPN Gateway - Add-Stretch Workflow** and answer the five addition
   questions. The workflow synchronizes the native inventory Project/source,
   starts a fresh preflight job against that inventory and compares the complete
   target with the existing-state baseline. Every baseline definition must be
   preserved exactly. Independently reviewed pending additions are included in
   the complete target and listed in preflight artifacts for approval.
4. Review preflight artifacts and approve. Execution re-resolves the branch,
   verifies the exact approved context, repeats the existing Collection safety
   checks and applies the addition. No inventory PATCH or Git write-back occurs.

Successful managed mutation artifacts take precedence over the optional Git
baseline and bind the previously applied targets/shared settings. Before pruning
that evidence, review and update `aap_evpn_add_stretch_baseline` to the complete current
applied state. Missing evidence and a missing baseline stop the request; a failed
job never becomes an applied baseline. Both forms contain nonsecret target data.

For example, when VLAN 100 is already deployed and Git now requests 100, 300 and
400, the fallback before-state contains only the complete existing VLAN 100:

```yaml
aap_evpn_add_stretch_baseline:
  - vlan: 100
    name: existing
    subnet: 10.42.1.0/24
    onprem_gateway: 10.42.1.1
    cloud_gateway: 10.42.1.2
```

Keep all three complete definitions in `stretches`. A survey request for VLAN
300 validates both pending additions, 300 and 400. Approvers must review the
`additions` and complete `target` in the new preflight artifacts. The Collection
checks both additions before mutation and applies them through its existing
networking tasks. Prepare the workload-side VNI for each addition before launch.
This does not authorize an older request to adopt VLAN 400.

SCM additive validation also rejects changes to previously recorded shared
settings/targets. Completed additions remain in the baseline; independent pending
additions join the freshly validated complete target. The approval rules below
apply, with no automatic Git merge or rebase.

**Launch and approve an addition.**

| Survey question | Example | Requirement |
| --- | --- | --- |
| VLAN ID | `300` | Integer 2–4094; a repeated VLAN must have identical desired settings |
| Stretch name | `application-300` | Unique name |
| Stretch IPv4 subnet | `192.0.2.0/24` | Canonical, non-overlapping IPv4 network |
| On-prem gateway IPv4 address | `192.0.2.1` | Usable address inside the subnet |
| Cloud gateway IPv4 address | `192.0.2.2` | Distinct usable address, required by canonical health validation |

```text
AAP inventory [100, 200] + survey VLAN 300
  -> complete target [100, 200, 300]
  -> read-only preflight -> native approval
  -> exact-context revalidation inside the serialized job
  -> additive gateway changes -> canonical health
  -> save [100, 200, 300] in AAP inventory
```

Review the baseline, requested addition, all pending additions and complete
target in the preflight job's **Artifacts** before approving. The shared
[approval and revalidation rules](#approval-concurrency-and-retries) apply.

Add-Stretch extends WireGuard AllowedIPs/routes without rotating keys or restarting
the interface, creates/ensures approved additional VLANs/VNIs, preserves existing
trunk tags and ensures only the additional FRR VNI configuration. Relevant ownership, addressing,
BGP and prefix conflicts stop the request. Missing existing trunk tags are drift
and fail validation rather than being repaired by an addition. FRR saves approved
VNI settings on every execution, including retries after an interrupted save.
Workload-side VNI preparation remains your OpenShift/networking responsibility;
post-change health must find its remote VTEP.

| Edge case | Behavior / required action |
| --- | --- |
| Submit the same addition again | Identical inventory entries are retained once; matching interfaces/routes are accepted and health runs again. Networking tools may report changes. |
| Same VLAN with different settings, overlapping subnet or conflicting owned resource | Reject rather than overwrite or remove an existing stretch. |
| Independent VLAN 400 completes before the VLAN 300 request executes | The older approval is stale. Relaunching 300 rebuilds `[100, 200, 300, 400]` from current AAP inventory and requires fresh approval. |
| SCM target contains pending VLANs 300 and 400 | Fresh preflight validates both against the reviewed baseline; approval covers both additions and the complete target. Conflicting or destructive edits still fail. |
| Failed/canceled partial rollout or failed inventory save | The workflow is failed and retains its approved request. Inspect the failure, fix its cause and relaunch the same addition; matching partial resources are accepted. No automatic full Deploy or rollback occurs. |
| Earlier addition changed gateways but could not save inventory | Retry that earlier addition first. An unrecorded owned VNI blocks a different addition rather than being pruned. |

Only healthy successful operations save the complete target. A failure can leave
runtime partially reconciled: retry the same addition after fixing the cause,
including an AAP/API save failure, before launching unrelated changes. Follow the
shared retry and recovery rules below.

## Health-check

Open **Automation Execution > Templates > EVPN Gateway - Health-Check > Launch**
as a member of the health-authorized team. No survey is required: the template
uses its configured inventory, Machine credential and EE, and the complete saved
`stretches`, `bgp` and `tunnel` configuration. Managed hosts must already be deployed.

The job invokes the Collection's canonical read-only health playbook. It checks
FRR availability, gateway BGP sessions and EVPN prefixes, and WireGuard status.
Set `evpn_health_check_workload: true` in inventory to also require workload BGP
sessions, workload EVPN prefixes and remote VTEPs for every stretch after workload
route advertisements exist. These checks are disabled by default and during
Deploy's post-health, allowing initial deployment before workload setup.
Add-Stretch pre-health enables them for existing services, excluding pending VLANs.
Privilege escalation can be required to inspect services and networking. Optional
workload discovery reads the cluster and populates only job-local inventory.

Success means the configured assertions passed with no managed-system changes.
Authentication, discovery/command failures, invalid target scope and failed
health assertions fail the AAP job; inspect **Output** for the failing task. Run
normal mode: Ansible check mode is not a substitute for executing these observations.

Administrators configure recurrence through
[health scheduling](README.md#scheduling-and-gitops), every five minutes by default.
Scheduled runs use the same template without survey answers. Health waits for the
same single-job capacity used by mutations. Pause scheduling while preparing an
unapplied desired-state change and resume it only after successful deployment
and manual health validation.

## GitOps deployment

An administrator must first enable the native receiver using
[the configuration guide](README.md#scheduling-and-gitops).

For a reviewed full deployment, inventory `group_vars/all.yml` contains:

```yaml
aap_evpn_inventory_operation: deploy
# Complete stretches, bgp and tunnel definitions are supplied here as usual.
```

After a reviewed merge/push:

```text
Native GitHub/GitLab receiver
  -> native Project + Inventory Source sync (serialized sync job)
  -> Deploy preflight using complete reviewed inventory, without survey answers
  -> native approval of exact revision, targets and complete target
  -> re-resolve branch and compare approved context
  -> canonical Deploy and post-health
```

The receiver supplies native `awx_webhook_payload` metadata. Preflight accepts only
push events whose repository, protected ref and resulting commit match the
configured inventory Project and its successful synchronization. PR/tag/delete,
wrong-repository/ref and stale-commit requests stop before gateway mutation. It
uses inventory values rather than inventing deployment survey defaults. UI
launches still require every deployment survey answer and compare those answers
with persistent inventory.

Execution re-resolves the branch immediately before mutation. Approval for B
cannot execute C. A changed revision requires a new workflow and approval under
[the approved-context rules](#approval-concurrency-and-retries). The workflow
never silently substitutes a newer commit or resolves Git conflicts.
A revision marked `aap_evpn_inventory_operation: add-stretch` is rejected by full
Deploy; launch the Add-Stretch survey workflow for it instead.

When first enabling webhook delivery, verify the receiver with an isolated
inventory and keep the native approval gate unapproved. Confirm the sync/preflight
job revisions and their nonsecret artifacts, then deny/cancel the request. Enable actual mutation only
after reviewing those results. Duplicate/replayed requests receive no automatic
approval; review native delivery/job history and cancel unintended requests.
Set the provider to an empty string and reapply setup to disable the receiver.

## Approval, concurrency and retries

Deploy and Add-Stretch use native preflight -> approval -> execution workflows.
Ordinary operators launch workflows, not raw mutation Job Templates. Check
[your assigned team permissions](README.md#teams-and-permissions) if launch or
approval actions are unavailable.

Before approval, review the preflight **Artifacts**: the inventory/target hosts,
automation and inventory revisions, normalized input, complete target, relevant
EE/credential bindings and, for Add-Stretch, the existing baseline and all
additions. Also review `workload_peers` and `workload_peer_source`: the declared
or discovered names/private addresses and, for discovery, its namespace and
selectors. Keep the Kubernetes connection configuration fixed while approval
is pending; the API server is not independently identified by these observations.
These artifacts contain no credential values. A native approval binds
that exact context; execution compares fresh API data and reruns relevant live
Collection validation inside the serialized mutation job. Changed or expired
context requires fresh preflight and approval. Approval denial or expiry has no
success edge to mutation.

Keep inventory, Project, EE, credentials and workflow/template settings fixed
while requests are pending or running. Quiesce external API/CLI writers; native
AAP capacity does not serialize Git commits or external tools. Saved limits are
cleared and launch-time host limits are disabled: these are full-fabric operations.

| Situation | Required behavior / operator action |
| --- | --- |
| Two clicks or duplicate webhook deliveries | Repeated launches/deliveries can create distinct requests. Workflow and job concurrency are disabled; the shared single-job Container Group prevents overlapping job pods. Cancel unintended duplicates rather than approving both. |
| Second approved request with the same complete target | It runs after earlier work, repeats Collection validation and applies the same desired state. Follow the key-retention requirements before a full Deploy rerun. It is a real rerun, not an automatic no-op. |
| Queued request with different or older inputs | It retains its own request values; it is not automatically rebased to the newest target. Cancel/review stale requests so an older request does not undo newer configuration. |
| Retry after failed/canceled deployment | Inspect partial state, networking and health, follow [key-retention requirements](#approval-concurrency-and-retries), then submit the reviewed complete target through fresh approval. Do not skip validation or resume at an arbitrary mutation task. |
| Host renamed or omitted in local inventory | Import stops before updating AAP and keeps the old records. Retire obsolete records explicitly in AAP, then reimport the complete inventory; ensure each physical gateway has one intended inventory identity before Deploy. |
| Health scheduled while Deploy runs | Both use the same Container Group with `max_concurrent_jobs: 1` and fallback disabled; health waits for capacity rather than inspecting a simultaneous mutation. |
| Apply setup while a Deploy request is pending/running | Bootstrap stops before inventory or template writes while any managed workflow or operation job is active. Complete/cancel the request and quiesce launchers/schedules before applying configuration again. |

Serialization is not deduplication, exactly-once delivery, a Git lock or exclusion
of external/manual writers. The Collection's nmstate apply, VLAN dispatcher and
FRR reload currently run on repeat deployments and can report changes even when
inputs match. No guarantee of `changed=0`, atomic rollback or zero traffic
interruption is made. Native approval timeout applies to its approval node; it
is supplemented by execution-time expiry of the preflight context, including
time spent waiting for approval or execution capacity. Validate actual queue/approval
behavior, cancellation, overlap prevention and traffic effects on an isolated
fabric before enabling production use.

**WireGuard identity and recovery.**

Keep deployed WireGuard identities stable across retries and new execution pods.
Retain secure backups of `/etc/wireguard/wg0.conf` on the relevant gateways and
ensure SSH/become access before a deployment. Never print private keys, place
them in inventory/survey answers, or force regeneration to bypass a read failure.
Resolve differing server/client identities across the fabric before proceeding.
Loss of all identity copies requires reviewed recovery rather than an ordinary rerun.

The controller-side `.wg-keys/keys.yml` cache is local to the execution environment;
Container Group pod storage is discarded between jobs. A cache-based key loader
generates keys when its cache is missing. Before repeating full Deploy against an
existing fabric, use identity-preserving runtime Collection content or an execution
setup that securely retains the key cache. An installed `wg` command alone does
not provide identity persistence.

The [EE requirements](README.md#user-supplied-execution-environment) define the
required tooling. Add-Stretch preserves the existing tunnel identities and does
not regenerate keys or restart its interface.

**Operation troubleshooting.**

| Symptom | What to check |
| --- | --- |
| Job remains pending | Selected Container Group capacity, image pull credentials/CA, namespace quota and execution pod events; health and mutation jobs share capacity |
| `wg: command not found`, missing role or Python library | Follow the [EE requirements and image checks](README.md#user-supplied-execution-environment), rebuild through your approved image process and register the reviewed digest |
| Scope or survey mismatch | Nonempty disjoint gateway groups, unique management addresses and survey values matching saved desired state on every gateway |
| Existing VLAN/VNI, prefix or route conflict | Review preflight output and correct the authoritative desired state or investigate live drift; do not force an additive operation to overwrite it |
| SCM baseline unavailable | Supply the reviewed existing state as `aap_evpn_add_stretch_baseline` when successful managed-run evidence is unavailable; see [SCM additions](#add-stretch-survey-and-safe-operation) |
| Raw mutation template access denied | Operators launch the governed workflow; administrators review effective permissions if a user unexpectedly bypasses it |
| Approval unavailable, stale or expired | Verify approver membership, inspect context changes and submit a fresh workflow; do not reuse another request's artifacts |
| Health fails | Inspect the specific discovery, access, BGP, VTEP or tunnel assertion and resolve it before another mutation |
| Webhook request rejected | Verify configured repository/ref, current synchronized commit and `aap_evpn_inventory_operation`; inspect sync/preflight output |
| WireGuard identity/cache unavailable | Follow [identity and recovery requirements](#approval-concurrency-and-retries); preserve existing identities before retrying full Deploy |

For configuration/API errors while running `configure.yml`, use
[setup troubleshooting](README.md#verify-the-configured-resources). Keep secret suppression
enabled when examining job output.
