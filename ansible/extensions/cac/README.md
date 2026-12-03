# EVPN Gateway configuration on AAP

This administration layer binds AAP resources to two Collection playbooks:
deploy and health-check. It can import a user's local inventory into native AAP
inventory, group and host records, or bind an existing inventory. Organization,
Project, credentials, teams and execution group remain consumer-owned. Importing
inventory creates records, not gateway machines; it never connects to the listed
hosts. `extensions/` is excluded from the runtime Collection artifact.

## Prerequisites

- AAP 2.7 is the initial qualification target; validate installed administration
  Collection/API compatibility before claiming AAP 2.5/2.6 support.
- Existing organization, machine credential, qualified runtime EE and an existing
  AAP **Container Group** with `max_concurrent_jobs: 1`. All jobs use that same
  group with fallback disabled, including the governed Deploy operation. Other AAP
  controllers and external tools must not write the same fabric concurrently.
- An automation Project using `main`, a reviewed tag or a pinned commit,
  synchronized at the expected full commit SHA, with branch overrides and
  launch-time Project updates disabled, containing the thin scope/survey adapters
  under `ansible/extensions/cac/playbooks/` (`deploy.yml`, `health-check.yml`,
  `validate-targets.yml`), and canonical `deploy.yml`, `validate_inputs.yml` and
  `health-check.yml` under `ansible/playbooks/`. Project-root paths are used,
  not Collection FQCNs.
- An inventory selected through one of the modes below. For actual gateway
  operations, it contains provisioned `cloud_infra` and `onprem_appliances` hosts,
  workload peers or discovery access, and the Collection's nested `stretches`,
  `bgp`, `tunnel` and host variables. Configuration-only tests do not require
  gateway connectivity, but do not qualify incomplete fixture data for execution.
- Existing deploy-operator, health-only, approver and administrator teams. Supply
  uniquely resolvable names or numeric Gateway team IDs. Configure native
  role-definition names/IDs from your instance if the defaults differ. All four
  team references must be distinct; review overlapping users and inherited
  organization/global administrator roles.
- The EE includes this reviewed Collection revision and runtime dependencies.
  See [runtime EE](../ee/production/README.md). Optional `aap_cloud_credential`
  is an existing runtime/discovery credential, not permission to provision AWS.
  If `cloud_workload` is empty, existing peer discovery needs read access to the
  target frr-k8s pods. That may be a different cluster from AAP.

## Resource names and ownership

CaC-created control-plane names are fixed, not consumer inputs:

| Object | Fixed name |
| --- | --- |
| Inventory created by local-file import | `EVPN Gateway - Inventory` |
| Deploy Job Template (governed execution, administrator access only) | `EVPN Gateway - Deploy` |
| Read-only Health-Check Job Template | `EVPN Gateway - Health-Check` |
| Operator-facing Deploy Workflow | `EVPN Gateway - Deploy Workflow` |
| Workflow approval node | `Approve EVPN deployment` |
| Deploy/workflow survey | `EVPN deployment parameters` |
| Health schedule (every five minutes by default) | `EVPN Gateway - Scheduled Health-Check` |

Users provide their own host names and data in `hosts.yml`, `group_vars/` and
`host_vars/`. Keep the Collection's required group names (`cloud_infra`,
`onprem_appliances`, and workload membership/discovery) intact.

References to **existing** organization, Project, EE, Container Group, credentials
and teams remain environment-specific inputs. Existing/SCM inventory mode also
needs a reference to the consumer-owned inventory. These resources are not renamed
or created by CaC. In `local_file` mode, `aap_inventory` is ignored: CaC always
creates/updates `EVPN Gateway - Inventory` in the selected organization.
Deployment values are supplied by the user through the AAP launch survey; CaC
does not prefill or hardcode topology answers.

Older `aap_*_name` customization fields have been removed. The previous two fixed
Day-1/Day-2 workflows are retired only after the new Deploy workflow and RBAC have
been configured successfully. Bootstrap refuses to proceed while the current or
old fixed workflows, or operation jobs, are pending/running. Complete or cancel
those requests first and quiesce new launches/schedules during configuration; the activity
check is not an atomic lock. Update your Git-provider registration to the new
workflow receiver URL after migration. Custom-named objects from older versions
are not guessed or deleted: retire their old grants, schedules and webhooks through
your administration process.

## Provide your inventory

| `aap_inventory_mode` | Input and behavior |
| --- | --- |
| `local_file` (default) | Read an absolute local YAML/INI inventory path plus adjacent variable files; create or update native AAP inventory, group and host records |
| `existing` | Bind an existing inventory in the selected organization without importing or modifying its data |
| `scm` | Bind an existing SCM inventory source and verify its synchronized Git revision |

### Local file import

Keep environment files outside this repository. A typical layout is:

```text
~/.config/evpn-gateway/inventory/
├── hosts.yml
├── group_vars/
│   ├── all.yml
│   └── cloud_infra.yml
└── host_vars/
    ├── infra-router.yml
    └── appliance-a.yml
```

Example `hosts.yml`:

```yaml
---
all:
  children:
    cloud_infra:
      hosts:
        infra-router: {}
    onprem_appliances:
      hosts:
        appliance-a: {}
    cloud_workload:
      hosts:
        workload-vtep:
          private_ip: <WORKLOAD_VTEP_IP>
```

Example `host_vars/infra-router.yml`:

```yaml
---
ansible_host: <RELAY_SSH_ADDRESS>
private_ip: <RELAY_PRIVATE_IP>
ansible_user: <RELAY_SSH_USER>
```

Example `host_vars/appliance-a.yml`:

```yaml
---
ansible_host: <APPLIANCE_SSH_ADDRESS>
ansible_user: <APPLIANCE_SSH_USER>
trunk_interface: <TRUNK_INTERFACE>
```

Start `group_vars/all.yml` from the Collection's
[shared variable example](../../inventory/group_vars/all.yml), and replace the
example topology with the intended `tunnel`, `bgp` and complete `stretches` state.
Use the supported WireGuard topology. Group-specific nonsecret overrides can go
in `group_vars/cloud_infra.yml`. Named directories containing multiple YAML files,
such as `group_vars/cloud_infra/`, are also loaded by Ansible.

Replace every placeholder before execution. Do not set appliance connections to
`local`: jobs must reach the actual gateway over SSH. Keep passwords, private
keys, registry authentication and tokens in AAP credentials, not inventory files.
This import accepts nonsecret static YAML/INI, not executable inventory scripts,
dynamic plugin configurations or Vault-encrypted variable files.

In your private bootstrap inputs, select:

```yaml
aap_inventory_mode: local_file
aap_inventory_file: /home/<USER>/.config/evpn-gateway/inventory/hosts.yml
aap_inventory_source: ''
aap_inventory_revision: ''
```

Use an absolute path on the machine executing `configure.yml`. CaC creates `EVPN Gateway - Inventory`. No inventory
Project, Git commit or SCM source is needed. This is the new default; existing
SCM consumers must explicitly select `aap_inventory_mode: scm`.

Bootstrap uses `ansible-inventory --export --list` with the static YAML/INI
plugins and the native `host_group_vars` loader. `group_vars/all` becomes AAP
inventory variables; named groups retain their hierarchy and variables; host
variables remain explicit overrides rather than flattened inherited copies.
Variables for implicit `ungrouped` hosts are applied to those host records.
Import data and API results stay out of logs and diffs.

The importer requires at least one host and a dedicated AAP inventory without
inventory sources. It rejects a competing SCM/cloud source rather than overwrite
its data. Reapplying the same inputs uses native resource reconciliation. Variables
on imported records are replaced by their supplied definitions; omitted hosts,
groups and memberships are preserved. Review the resulting AAP inventory before
launching a workflow. Remove obsolete records/variables explicitly through your
administration process; this importer has no pruning mode.

Do not reimport or edit inventory while a governed workflow is awaiting approval
or running. Imports are multiple API operations, not an atomic snapshot. A local
file has no Git revision: production qualification must prove inventory/context
revalidation for this mode rather than treating an SCM SHA check as protection.

### Existing and SCM inventories

For an inventory maintained directly in AAP, use:

```yaml
aap_inventory_mode: existing
aap_inventory: EVPN Gateway Fabric
aap_inventory_source: ''
aap_inventory_revision: ''
```

No source synchronization or inventory import runs in this mode. The inventory
may be empty for configuration-only tests; populate and validate it before an
operation launch. AAP is the inventory authority for this operating model.

For reviewed Git-backed inventory, retain the source and revision contract:

```yaml
aap_inventory_mode: scm
aap_inventory: EVPN Gateway Fabric
aap_inventory_source: EVPN Gateway Inventory Source
aap_inventory_revision: <FULL_SYNCHRONIZED_COMMIT_SHA>
```

The existing source must use SCM, be successfully synchronized at the expected
commit and have launch-time updates disabled, including on its inventory Project.
Reviewed inventory Git remains authoritative in this mode.

## Configure through platform gateway

Run from an administrator workstation/runner with API access. Install the
administration Collections outside the runtime EE:

```bash
ansible-galaxy collection install -r ansible/extensions/cac/requirements.yml
```

Use authenticated Hub configuration outside Git if required. Copy
`vars/user_inputs.yml` to a private file, fill existing resource names, expected
synchronized automation commit SHA, inventory mode/inputs, EE digest, team references
and the key Secret namespace/name. Host membership comes from the selected inventory;
deployment topology is selected through the survey below. Arbitrary launch variables
remain disabled. No unsupported profile, health-scope, add-stretch or upgrade inputs
are created.

Set the following in the same shell. Token entry is hidden and never included in
the command line; do not enable shell tracing or print the environment:

```bash
set +x
export AAP_HOSTNAME='https://<PLATFORM_GATEWAY_HOST>'
read -r -s -p 'Gateway bootstrap token: ' AAP_TOKEN
printf '\n'
export AAP_TOKEN
export CONTROLLER_HOST="$AAP_HOSTNAME"
export CONTROLLER_OAUTH_TOKEN="$AAP_TOKEN"
export AAP_VALIDATE_CERTS=true
export CONTROLLER_VERIFY_SSL=true
export CONTROLLER_OPTIONAL_API_URLPATTERN_PREFIX=/api/controller/
export SSL_CERT_FILE=/private/trusted-ca-bundle.pem
export REQUESTS_CA_BUNDLE="$SSL_CERT_FILE"
ansible-playbook -i localhost, ansible/extensions/cac/configure.yml \
  -e @/private/evpn-aap.yml --syntax-check
ansible-playbook -i localhost, ansible/extensions/cac/configure.yml \
  -e @/private/evpn-aap.yml
```

Platform identity/RBAC calls use the gateway API; execution-resource calls use
`/api/controller/v2/` on the same origin. Bootstrap credentials stay outside jobs.
The playbook explicitly maps `AAP_HOSTNAME` and `AAP_TOKEN` into platform module
defaults: installed platform action plugins can resolve task parameters without
applying the documented environment fallback. Keep using the exported variables;
no token belongs in the private resource-name inputs file.
Run again to verify resource convergence. No operation or source synchronization
is launched by this playbook. During reconciliation, quiesce workflow launches:
native two-pass graph updates are not an atomic workflow replacement.

Projects can track `main`: set the Project's **Source control branch/tag/commit**
to `main`, synchronize it, and put the resulting full **SCM revision** in
`aap_project_revision`. In SCM inventory mode, use the inventory Project/source's
synchronized commit for `aap_inventory_revision`. These revision inputs contain
SHAs, never the word `main`; the inventory SHA is unused in other modes.
CaC checks resolved revisions rather than comparing branch names with hashes.
After an intentional synchronization advances either revision, review the new
snapshot and update the corresponding expected SHA before reapplying CaC.

The synchronized Project must include `playbooks/deploy.yml`, `health-check.yml`
and `validate-targets.yml` under `ansible/extensions/cac/`, together with the
canonical Collection playbooks. Publish the reviewed adapter through your normal Git
process and synchronize that revision before reapplying. If `main` does not yet
contain the adapter, merge it first or explicitly select an approved test branch
in the Project. Uncommitted workstation files are not visible to AAP. The adapter
uses builtin Ansible filters and existing Collection roles; it needs no runtime
administration Collection or EE rebuild just for survey handling.

## Deployment survey

Deploy and its single governed workflow expose the same native survey. Operators
launch a workflow, answer its survey, review the target and submit for approval;
they do not need Execute permission on raw deploy. The raw deploy survey remains
available to authorized template administrators for controlled testing. Every
launch uses the complete fabric inventory; partial host limits are disabled.

| Prompt | Collection input | Validation boundary |
| --- | --- | --- |
| Complete stretch list (JSON textarea) | `stretches` | Nonempty array; existing Collection validates VLAN 2-4094, names, subnets, gateways and duplicates |
| On-prem / relay / workload ASN | `bgp.onprem_asn`, `bgp.infra_asn`, `bgp.workload_asn` | Integer 1-4294967295; Collection requires three distinct ASNs |
| Maximum prefixes | `bgp.max_prefix` | Integer 1-4294967295 |
| Transport | `tunnel.type` | WireGuard only; other end-to-end transports are not qualified here |
| MTU mode | `tunnel.mtu_mode` | `safe` or `unsafe` |
| Tunnel endpoints / network | `tunnel.onprem_ip`, `tunnel.cloud_ip`, `tunnel.network_cidr` | Collection validates IPv4 addresses, canonical network and membership |
| WireGuard UDP port | `tunnel.port` | Integer 1-65535 |

The full stretch array can contain multiple entries. For example:

```json
[
  {"vlan": 100, "name": "example-a", "subnet": "198.51.100.0/25", "onprem_gateway": "198.51.100.1", "cloud_gateway": "198.51.100.2"},
  {"vlan": 200, "name": "example-b", "subnet": "198.51.100.128/25", "onprem_gateway": "198.51.100.129", "cloud_gateway": "198.51.100.130"}
]
```

This is **full deploy**, not additive stretch expansion. Always provide every
desired stretch. An empty array or malformed JSON is rejected; duplicate VLANs,
equal ASNs and invalid addressing fail through canonical Collection validation
before host mutation. A new-VLAN-only list can remove omitted owned network
resources during reconciliation and is not an add-stretch request.

Every question is required and has no default answer. In the AAP UI, open
**Automation Execution > Templates > EVPN Gateway - Deploy Workflow > Launch**,
enter the complete stretch list, ASNs and tunnel settings, and submit the request
for approval. Choose the supported WireGuard transport explicitly. Nothing in
`user_inputs.yml` supplies deployment answers; it configures resource references
and bootstrap settings only. Fixed CaC object names do not fix deployment values.

Reapplying CaC replaces the survey definitions and removes the old fallback
answers from Job Template and Workflow extra variables. Native question types
provide basic bounds; the input adapter rejects missing/blank answers, decodes
JSON and builds `stretches`, `bgp` and `tunnel`. It imports the unchanged canonical
deploy playbook, including cross-host input validation and internal post-health.
Conversion runs in trusted playbook code, so it does not require relaxing AAP's
global Jinja-in-extra-variables policy.

The adapters first reject empty/missing relay or appliance groups, hosts assigned
to both roles, and duplicate management addresses. No managed host is contacted
by these scope checks. The Deploy adapter then calls the canonical deploy
playbook, which already validates inputs before mutation and performs post-deployment health. There is no second
post-health workflow node and no separate Reconciliation operation. Standalone
and scheduled Health-Check use the saved inventory and have no survey.

Save/import the complete intended target, then enter the matching complete
target in the UI survey when launching Deploy. Pause scheduled health during a transition to a target that has
not yet been applied; resume it after deployment and canonical health succeed.
Survey answers do not write back to inventory. Before deployment, the adapter
requires the complete `stretches`, `bgp` and `tunnel` survey target to match saved
inventory on every relay/appliance; stretch list ordering alone may differ. Use
the full typed mappings shown above, including the fields prompted by the survey.
Import/update the intended inventory first, then submit matching UI answers. A
mismatch fails before product mutation, so scheduled health never intentionally
uses a separate survey-only target. This comparison does not detect a later
concurrent inventory edit: that still needs the production context work below.
Keep inventory, Project, EE and template configuration fixed while requests are
pending. Real AAP snapshot/precedence checks remain production qualification gates.
Secrets belong in credentials, never survey JSON.

## Deploy, health-check and repeated requests

The integration exposes two operations:

| Entry | Behavior |
| --- | --- |
| `EVPN Gateway - Deploy Workflow` | Deployment survey -> native approval -> existing deploy, including canonical validation and post-health |
| `EVPN Gateway - Health-Check` | Standalone/scheduled read-only managed-host validation |

`EVPN Gateway - Deploy` is the workflow's underlying Job Template; ordinary
operators cannot execute it directly. The same Deploy workflow handles initial
deployment and later approved full deployments. It deliberately has no full-fabric
pre-health gate: unconfigured hosts cannot pass one. For an already configured
fabric, a health-authorized user can run Health-Check separately before preparing
a deployment.
Approval denial or expiry has no edge to mutation. Saved limits are cleared and
launch-time host limits are disabled on both Job Templates, the Deploy Workflow and the managed health schedule. These are
full-fabric operations; use a separate inventory for an isolated test fabric.

| Situation | Required behavior / operator action |
| --- | --- |
| Two clicks or duplicate webhook deliveries | AAP creates distinct requests. Workflow and job concurrency are disabled; the shared single-job Container Group prevents overlapping job pods. Cancel unintended duplicates rather than approving both. |
| Second approved request with the same complete target | It runs after earlier work, repeats canonical validation and applies the same desired state. Persisted WireGuard identity is reused. It is a real rerun, not an automatic no-op. |
| Queued request with different or older inputs | It retains its own request values; it is not automatically rebased to the newest target. Cancel/review stale requests so an older request does not undo newer configuration. |
| Retry after failed/canceled deployment | State may be partially applied. Inspect job output, owned networking and health, retain the key Secret, then submit the reviewed complete target through a fresh approval. Do not skip validation or resume at an arbitrary mutation task. |
| Host renamed or omitted in local inventory | Import preserves old records and memberships. Retire obsolete records explicitly and ensure each physical gateway has one intended inventory identity before Deploy. |
| Health scheduled while Deploy runs | Both use the same Container Group with `max_concurrent_jobs: 1` and fallback disabled; health waits for capacity rather than inspecting a simultaneous mutation. |
| Apply CaC while a Deploy request is pending/running | Bootstrap stops before inventory or template writes while any managed Deploy or health job is active. Complete/cancel the request and quiesce launchers/schedules before applying configuration again. |

Serialization is not deduplication, exactly-once delivery, a Git lock or exclusion
of external/manual writers. The Collection's nmstate apply, VLAN dispatcher and
FRR reload currently run on repeat deployments and can report changes even when
inputs match. No guarantee of `changed=0`, atomic rollback or zero traffic
interruption is made. Native approval timeout applies to its approval node; it
is not a global maximum age for queued requests. Validate actual queue/approval
behavior, cancellation, overlap prevention and traffic effects on real AAP/lab
hosts before production activation. Do not add a second transaction database or
custom approval/locking engine to hide these boundaries.

## Scheduling and GitOps

CaC creates `EVPN Gateway - Scheduled Health-Check` with a **five-minute**
interval by default. Set the interval in your private bootstrap variables, then
reapply `configure.yml`:

```yaml
aap_healthcheck_interval_minutes: 15
```

The interval must be a positive integer. Scheduling is configuration input, not a
Deploy survey answer. Choose a cadence that leaves enough time for health jobs
and deployments sharing the single-job execution capacity.

For a specific start time or a different recurrence, override the complete native
iCalendar rule instead; this takes precedence over the interval. For example,
start at a reviewed future UTC time and run every 15 minutes (replace the date):

```yaml
aap_healthcheck_rrule: 'DTSTART:20300101T090000Z RRULE:FREQ=MINUTELY;INTERVAL=15'
```

The default rule has a stable UTC anchor of `20260101T000000Z`; a past start
selects the next future occurrence rather than replaying missed jobs. Keeping the
anchor stable avoids moving the schedule on each CaC run. In the AAP 2.7 UI,
authorized users can also adjust **Automation Execution > Templates > EVPN
Gateway - Health-Check > Schedules**; update the bootstrap values to match before
reapplying CaC, which owns this schedule.

For configuration-only fixtures or hosts that have not been deployed, explicitly
remove the schedule so no health jobs are launched:

```yaml
aap_healthcheck_rrule: ''
```

This removes only the fixed managed schedule, retaining the Health-Check template.
Enable it after the real hosts, runtime EE and saved desired state are ready.
Scheduled health uses the canonical read-only playbook and saved inventory,
without deployment survey
prompts or mutation. Health may use privilege escalation for `podman exec`/`wg show`; existing
dynamic peer discovery changes only the job-local inventory and explicitly
reports `changed: false`. Query errors and
health assertions both produce job failures; the Collection has no additional
typed failure-artifact interface here.

Set `aap_webhook_service` to `github` or `gitlab` to enable native workflow
webhooks. Only workflow receiver URLs are printed. Obtain the generated signing
key privately in AAP; it is never printed by CaC. `aap_webhook_credential` is an
optional Git-provider PAT credential for status callbacks, not that signing key.
Register the single Deploy workflow URL for the intended repository/ref.
Duplicate deliveries remain separate approval requests; cancel unintended duplicates. An empty provider disables previously managed receivers.

Webhooks target the governed graph; they do not collect interactive survey
answers. With no saved deployment defaults, a webhook alone is insufficient for
a valid Deploy request: use the UI workflow and complete every question. Missing
answers are rejected before deployment; no inventory fallback is substituted.
Webhooks do not import local files, synchronize inventory or choose operations by Git diff. Repository owners restrict delivery to the
approved repository/protected ref. Prepare reviewed Project/inventory snapshots and
reapply CaC before executing a new release. Do not enable moving-HEAD source
updates as an approval substitute. Freeze Project, inventory, EE, target and
workflow edits while requests are pending; cancel and obtain new approval after
a change. This Phase 1 does not introduce runtime context hashes or prove AAP's
snapshot behavior across approval/queued jobs. Those real-platform checks remain
a production activation requirement.

### Operation permissions

Supply four existing, distinct teams in private bootstrap inputs:

| Input | Managed direct permissions |
| --- | --- |
| `aap_operators_team` | Launch the governed Deploy Workflow only |
| `aap_healthcheck_team` | Execute standalone Health-Check and manage its permitted native schedules |
| `aap_approvers_team` | Approve the Deploy Workflow only |
| `aap_admins_team` | Administer both Job Templates and the Deploy Workflow |

`aap_healthcheck_team` is a new required reference; CaC does not create or rename
teams. Existing users must create/select that team and update their private
inputs before reapplying. CaC removes the legacy operator team's health Execute
grant and removes direct raw mutation Execute from all three non-admin teams.
Health-only users also lose direct Deploy workflow launch/approval grants;
approvers lose direct workflow launch grants. Direct administration grants on
these managed templates/workflows are removed from all three non-admin teams. These are native role assignments,
not a custom authorization engine. Future operations extend the declarative
resource references/grants/revocations in `lifecycle.yml`; offline tests ensure
all enabled Job Templates are covered and raw mutations receive no ordinary
Execute grant.

Check effective permissions with separate non-admin test identities: health-only
can launch health but neither Deploy entry; deploy-only can launch the workflow
but neither raw Deploy nor standalone health; approvers can approve but cannot
launch mutations. Also test denial and expired approval. Keep team memberships
disjoint for these identities. Inherited organization/global roles, overlapping
memberships, unrelated team grants and administrator powers need native AAP
access review; removing a direct grant cannot revoke inherited access.

## Persistent WireGuard identity in Container Group pods

The Collection selects `openshift_secret` when `KUBERNETES_SERVICE_HOST` is set,
otherwise `local_file`. CaC explicitly binds pod jobs to `openshift_secret`.
Namespace resolution is explicit `wg_keys_secret_namespace`, then `POD_NAMESPACE`,
then the mounted ServiceAccount namespace file. API failures never fall back to
local files. In a pod, Secret access explicitly uses the execution cluster API,
mounted ServiceAccount token and CA, independent of workload-discovery credentials.
Outside a pod, explicitly selecting this backend uses normal Kubernetes client
authentication. The Secret stores the four-key YAML map in `data['keys.yml']`.
Healthy repeat jobs reuse private keys; missing public keys are derived, while
lost private keys or mismatched pairs fail for reviewed recovery. Secret data is
base64 encoding, not encryption: enable cluster encryption/access controls and
back up the Secret through your approved secret-management process.

Apply the following through your cluster administration process, replacing every
`<EXECUTION_NAMESPACE>` with the configured namespace. This role concerns the
**job pod ServiceAccount**, not the Controller identity that creates the pod.

```yaml
apiVersion: v1
kind: ServiceAccount
metadata:
  name: evpn-runtime
  namespace: <EXECUTION_NAMESPACE>
automountServiceAccountToken: true
---
apiVersion: rbac.authorization.k8s.io/v1
kind: Role
metadata:
  name: evpn-wireguard-keys
  namespace: <EXECUTION_NAMESPACE>
rules:
  - apiGroups: ['']
    resources: [secrets]
    resourceNames: [evpn-gateway-wg-keys]
    verbs: [get, patch, update]
  # Kubernetes RBAC cannot restrict create by resourceNames. For tighter access,
  # precreate the empty Opaque Secret and remove this create rule.
  - apiGroups: ['']
    resources: [secrets]
    verbs: [create]
---
apiVersion: rbac.authorization.k8s.io/v1
kind: RoleBinding
metadata:
  name: evpn-wireguard-keys
  namespace: <EXECUTION_NAMESPACE>
subjects:
  - kind: ServiceAccount
    name: evpn-runtime
    namespace: <EXECUTION_NAMESPACE>
roleRef:
  apiGroup: rbac.authorization.k8s.io
  kind: Role
  name: evpn-wireguard-keys
```

Set the existing Container Group pod specification to include:

```yaml
spec:
  serviceAccountName: evpn-runtime
  automountServiceAccountToken: true
```

Use a dedicated Secret per fabric; if you change its name, update RBAC too. For a
Secret in another namespace, create the Role/RoleBinding there and keep the subject
ServiceAccount namespace equal to the actual pod namespace. No `list`, `delete`,
cluster-wide Secret permissions or cluster-admin role is needed.

For an already deployed local-file fabric, migrate its existing identity before
the first pod deployment; do not generate new keys for it:

```bash
oc create secret generic evpn-gateway-wg-keys -n '<EXECUTION_NAMESPACE>' \
  --from-file=keys.yml=/private/existing-keys.yml
```

This sends the file directly to the API without putting private values in command
arguments or terminal output. Do not add `-o yaml` or copy private material into
Git. An empty Secret can instead be precreated for a new fabric. Initial creation
and changed-map writes use a resource-version precondition; concurrent conflicting
writers fail rather than intentionally overwrite identity. Qualify actual API
conflict behavior. Do not delete a populated Secret to clear an error.

## Tests and qualification

```bash
make check-cac USE_IMAGE=0
```

`make check` also runs this suite; pytest is already pinned in the CI image.
Offline tests check declarative contracts and run key-storage tasks with synthetic
WireGuard/Kubernetes boundaries. They do not qualify a real Secret API, crypto
implementation, SCC, image pull, AAP graph, webhook or RBAC. Existing Molecule
scenarios explicitly retain local-file storage even when their CI runner is a
pod. Live AAP must prove approval success/denial/timeout, rejection of target-limit overrides,
revision/snapshot behavior, role inheritance, serial scheduling and schedule/
webhook disable. Disposable pod jobs must prove stable identity across deletion,
namespace isolation, Secret conflict handling and no credentials in stdout or
artifacts. EE build and real fabric deployment also remain qualification gates.
The underlying Collection is documented for lab/dev/test use.

For a safe request-lifecycle test with placeholder hosts, launch the Deploy
workflow twice and do not approve either request. Inspect their distinct job IDs
and native queue/approval states; applying CaC must stop while either request is
active. Cancel both, wait for terminal states, then reapply. This exercises the
configuration activity gate without launching gateway playbooks. It does not
prove pod-level serialization: use a disposable real fabric and qualified EE to
verify nonoverlapping approved runs, repeat behavior and failure/retry effects.

Future add-stretch and upgrade entries can extend `vars/lifecycle.yml` after their
reviewed Collection entry points and schemas exist. Do not alias deploy as an
additive operation or implement bootc lifecycle/recovery inside CaC. Neither future
operation has a Job Template, stub or runtime playbook in this phase.
