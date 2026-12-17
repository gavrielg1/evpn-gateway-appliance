# EVPN Gateway AAP integration plan

Integrate `network.evpn_gateway` with Ansible Automation Platform (AAP) through
native Job Templates, surveys, workflows, approval, schedules, webhooks and RBAC.
The Collection will retain product validation and gateway lifecycle behavior;
the AAP layer will bind reviewed inputs, credentials, execution resources and
authorization to those operations.

This combined HLD/LLD addresses [CORENET-7509](https://redhat.atlassian.net/browse/CORENET-7509).
The design was reviewed against local `main` at
`37db45cc7056a6d55c698c81717570d150e5781a`. Source behavior below refers to that
baseline; future interfaces and paths are identified as implementation work.
Delivery will use three branches: this design document; shared initialization,
Deploy, Health-Check and Add-Stretch with RBAC, GitOps and production approval;
then the Upgrade flow. The first implementation delivery includes execution-context
binding/revalidation, governed mutation workflows and the health schedule.

## Requirements and scope

| Criterion | Required behavior | Implementation delivery boundary |
| --- | --- | --- |
| 4.1.1 Deploy | Full deployment with survey prompts for stretches, ASNs and transport | Included: required survey adapter to the existing Collection model and canonical deploy |
| 4.1.2 Add-stretch | Day-2 VLAN addition with survey prompts | Included: Collection preservation safeguards, complete additive target construction and a thin governed adapter |
| 4.1.3 Health-check | Scheduled, no-change validation with explicit failures | Included: canonical health adapter, health-only access and configurable native schedule |
| 4.1.4 Upgrade | Gateway bootc image update with rolling strategy | Follow-up: integrate the final reviewed Collection bootc lifecycle; no initial template or stub |
| 4.1.5 GitOps | Deploy trigger from the inventory repository | Included: native governed workflow webhook, reviewed SCM input delivery, event/ref/revision validation and stale-context rejection |
| 4.1.6 RBAC | Separate deploy, health-check and upgrade permissions | Included for deploy/add-stretch/health/approval/admin responsibilities; upgrade grants accompany the Upgrade flow |
| 4.1.7 Production approval | Approval before production deployment | Included: read-only preflight, native approval and serialized execution-time context/peer-set revalidation for Deploy and Add-Stretch |

The full scope comprises exactly four operations: `deploy`, `add-stretch`,
`health-check` and `upgrade`; Deploy, Add-Stretch and Health-Check will be exposed
in the first implementation delivery. Full deploy remains reconciliation of a
complete target, including on an existing fabric; it is not an additive-only operation.

AAP installation, gateway/VM provisioning and AWS provisioning remain customer
prerequisites or separate automation. This integration will not create HA,
implement IPsec/Direct Connect transport or add OCP-native workload networking.
Initial qualification will use the existing WireGuard lab topology; broader
product support depends on separately reviewed and qualified Collection behavior.

Assumptions:

- AAP 2.7 through a single Platform Gateway endpoint; jobs execute in ephemeral
  OpenShift Container Group pods and reach provisioned gateways through SSH.
- Customers own the organization, automation Project, execution group, compatible
  EE, machine credentials and teams. Setup binds these resources rather than
  installing AAP or enrolling execution nodes.
- Inventory can come from user-supplied `hosts.yml`/INI with adjacent `group_vars/`
  and `host_vars/`, an existing native inventory, or a reviewed SCM inventory source.
  Git-managed environments use a separate reviewed inventory repository.
- Production rolling upgrade requires independently serving, qualified redundant
  peers. AAP orchestration cannot supply that redundancy.

## Existing repository baseline

| Existing content | Behavior relevant to AAP |
| --- | --- |
| [Collection metadata](../../../ansible/galaxy.yml) | `network.evpn_gateway` version `0.1.0`; `extensions/` and lab inventory are excluded from builds |
| [Deploy](../../../ansible/playbooks/deploy.yml) | Validates both gateway roles, configures relay and appliance, waits for convergence and runs canonical health |
| [Input validation](../../../ansible/playbooks/validate_inputs.yml) | Controller-side role validation before gateway mutation |
| [Health-check](../../../ansible/playbooks/health_check.yml) | Invokes the `health_check` entry points of `evpn_cloud_infra` and `evpn_onprem_appliance` against their respective groups |
| [On-prem argument specifications](../../../ansible/roles/evpn_onprem_appliance/meta/argument_specs.yml) | Defines nested stretch, BGP, tunnel and management inputs |
| [WireGuard keys](../../../ansible/roles/evpn_cloud_infra/tasks/wireguard_keys.yml) | Generates keypairs with controller-side `wg` and loads a persistent local `.wg-keys/keys.yml` cache |
| [Workload discovery](../../../ansible/roles/evpn_cloud_infra/tasks/discover_peers.yml) | Queries frr-k8s pods only when `cloud_workload` membership is absent |
| [Network reconciliation](../../../ansible/roles/evpn_onprem_appliance/tasks/nm_networking.yml) | Reconciles complete state and prunes omitted `ega-*` owned profiles |

Deploy and health-check can reuse those existing entrypoints. Add-stretch needs
new preservation validation and additive-safe reconciliation around the existing
networking tasks; selecting only a subset of tasks is insufficient to guarantee
preservation. Upgrade depends on Collection lifecycle work tracked by
[CORENET-7510 / PR #62](https://github.com/openshift/evpn-gateway-appliance/pull/62).
Integration will target its final reviewed and merged interface, without pinning
the AAP design to an open PR head or draft variable names.

## Architecture and responsibility

```text
Reviewed Collection source -> CI -> versioned Collection artifact -> approved Hub
                                                        |
                                   administrator installs and runs AAP setup
                                                        |
                                                  Platform Gateway
                                                        |
                         native Projects, inventory, templates, workflow and RBAC
                                                        |
                    launch -> preflight -> native approval -> mutation adapter
                                                        |
                                     customer EE in an execution pod
                                                        |
                              Collection lifecycle -> provisioned gateways
```

Standalone/scheduled Health-Check will invoke its adapter without approval.
Deploy and Add-Stretch graphs will include read-only preflight, approval evidence
and execution-time context/peer-set revalidation in the serialized mutation job.

| Layer | Responsibility |
| --- | --- |
| Collection roles/playbooks | Product schema, topology checks, networking, additive preservation, observations, health, bootc lifecycle and recovery |
| Published `aap/` administration | Reconcile native AAP resources and bind consumer-owned prerequisites; translate surveys through thin adapters |
| Inventory source | Persistent environment membership, management endpoints and nonsecret desired configuration; reviewed Git is authoritative in Git-managed environments |
| Native AAP | SCM/inventory synchronization, workflow execution, approval decisions, RBAC, schedules, webhook receiving, credentials and execution scheduling |
| Customer EE and execution infrastructure | Qualified Collection/dependency versions, registry access, execution capacity and network access |
| Credentials and WireGuard identity | Native AAP credentials provide SSH/discovery/API access; the Collection owns WireGuard key generation, recovery from deployed gateways and reuse across jobs |

The AAP layer will not implement a Git client, inventory parser, approval engine,
event dispatcher, scheduler, lock service or persistent desired-state database.
Custom validation will be limited to survey translation, target scope and exact
execution-context checks that native AAP does not establish by itself.

### Proposed repository changes

The paths below define intended ownership. Helpers may be consolidated when that
keeps the same boundaries with less structure. These are future design paths,
not an assertion that the baseline contains them.

| Proposed path / existing area | Intended content |
| --- | --- |
| `ansible/aap/configure.yml` | Administrator entrypoint for validating prerequisites and reconciling native AAP objects |
| `ansible/aap/requirements.yml` | Separate administration dependencies: `ansible.platform` and `ansible.controller` |
| `ansible/aap/vars/user_inputs.yml` | Nonsecret references to customer resources and environment inputs |
| `ansible/aap/vars/lifecycle.yml` | Deploy/Add-Stretch/Health-Check definitions, fixed managed-object names, surveys, workflow graphs, GitOps and role assignments; Upgrade extends these data |
| `ansible/aap/tasks/` | Small native-resource configuration includes where they improve readability |
| `ansible/aap/playbooks/` | Thin operation/scope adapters; no duplicate product networking or bootc implementation |
| `ansible/aap/README.md` | Consumer prerequisites, setup, launch, EE/secret contracts and troubleshooting |
| `ansible/roles/` and `ansible/playbooks/` | Reuse Collection-owned WireGuard key recovery with local-cache compatibility; add reusable additive safeguards and read-only observations; bootc integration accompanies Upgrade |
| `test/aap/` | Offline AAP resource, survey, scope and governance tests; excluded from the Collection artifact |

Place supported AAP content under `ansible/aap/`, inside the Collection root.
Keep lab and Molecule content under excluded `extensions/`. Administration
Collections will not become runtime dependencies in `galaxy.yml` merely because
their requirements file ships in the same artifact.

### Resources and consumer contract

Setup will run from an administrator workstation/runner with Gateway API access.
`ansible.platform` will manage Gateway identity/role assignments, while
`ansible.controller` will manage execution resources through `/api/controller/v2/`
on the same origin. Administration requirements will declare platform `>=2.7.0`
and controller `>=4.8.0`; qualify the installed module schemas rather than assuming
every newer version is compatible.
Authentication and trusted CA configuration remain outside tracked inputs.

| Resource | Provisioning behavior |
| --- | --- |
| Organization, automation Project, EE, execution group, teams and credentials | Resolve existing customer references; reject missing or ambiguous objects |
| Imported local inventory | Optionally create native inventory/group/host records from Ansible's static-inventory export |
| Existing or SCM inventory | Bind the native resource; validate source/snapshot metadata when Git-managed |
| Job Templates | Create Deploy, Add-Stretch, Health-Check and supporting preflight/synchronization templates with delivered, synchronized adapters and fixed resource bindings |
| Workflow Templates / approval nodes | Create governed Deploy and Add-Stretch graphs with preflight, native approval and execution-time revalidation; webhooks target only the governed Deploy workflow |
| Health schedule | Default to every five minutes; allow administrator cadence override and explicit disable/removal |
| RBAC | Reconcile explicit assignments on managed resources and review conflicting/inherited permissions |

Names of objects created by setup will be fixed by the integration; references
to customer-owned prerequisites and inventory host names remain configurable.
Initialization will ship with all three operations and their thin adapters; there is no standalone
zero-operation mode or general enable/disable selector in this delivery.
The fixed operation objects will be `EVPN Gateway - Deploy`,
`EVPN Gateway - Add-Stretch`, `EVPN Gateway - Health-Check`,
`EVPN Gateway - Deploy Workflow`, `EVPN Gateway - Add-Stretch Workflow`
and `EVPN Gateway - Scheduled Health-Check`.
Local-file import will use `EVPN Gateway - Inventory`; existing/SCM modes will
bind the supplied inventory reference.

An empty `aap_evpn_healthcheck_rrule` will remove the managed schedule, while an empty
`aap_evpn_webhook_service` will disable managed receivers. Superseded fixed Deploy
workflows will be retired after the replacement and grants are configured.
Cleanup of managed resources must not interrupt active jobs or delete customer
prerequisites. Upgrade will extend the same lifecycle rules when delivered.

Validate prerequisite references first, then import/bind inventory, reconcile Job
Templates, schedules, workflow shells, nodes and role assignments. Instantiate
workflow nodes before linking edges. Approval-node creation and graph association
updates will use separate module calls where required by the installed schema.
Reapplication must converge; graph updates require a quiescent launch window
because multi-call reconciliation is not atomic. The initial activity gate will
reject setup while managed current/legacy workflows or operation jobs are active;
it does not replace coordinating other launchers during configuration.

Static inventory import will use native `ansible-inventory` handling of supported
YAML/INI and adjacent variable directories, not a second inventory model. Preserve
group hierarchy and variable precedence, reject parse failures/empty target sets,
and do not evaluate literal user values as templates during API import. Secrets
belong in credentials; encrypted or unsupported input requires an explicit,
documented import path. Omitted existing inventory objects will not be silently
pruned by an additive import.

Job Templates will bind Project, inventory, EE, credentials and qualified execution
group. Protect reserved variables from extra-var collisions; disable ordinary
launch overrides for those bindings, SCM revision, tags, slices and host limits.
Validate delivered adapter paths against the synchronized Project revision, not
only the administrator's local checkout. Canonical short-role resolution must be
qualified with the installed Collection and the Project layout.

## Operation design

### Deploy

The adapter will invoke the existing complete-deploy playbook, retaining its
Collection validation and post-deploy health boundary. It will not provision AWS
or gateway hosts. Full deploy can modify existing configuration and remove omitted
owned networking resources; the survey must clearly request complete desired state.

| Survey input | Collection mapping and validation |
| --- | --- |
| Complete stretch list | Decode a structured JSON answer into `stretches[]`: `vlan`, `name`, `subnet`, `onprem_gateway`, `cloud_gateway`; all fields are required |
| On-prem, relay and workload ASNs | Map integers to `bgp.onprem_asn`, `bgp.infra_asn`, `bgp.workload_asn`; range 1–4294967295 and distinct eBGP ASNs |
| Maximum prefixes | Map to `bgp.max_prefix`; validate the Collection's supported bounds |
| Transport and tunnel inputs | Map to `tunnel.type`, `onprem_ip`, `cloud_ip`, `network_cidr`, `port`; initially offer only qualified WireGuard |

Every stretch must include `cloud_gateway`: canonical post-deploy health requires
it even when a gateway role does not consume it. Required inputs for all invoked
roles, including health, must be validated before gateway mutation.

The baseline derives VNI as `10000 + vlan`; the on-prem validator permits VLANs
2–4094. Survey values will be required user answers, not topology defaults hidden
in the setup variables. Native survey types/ranges provide basic checks; semantic
validation remains in the Collection rather than a second AAP product schema.

Before mutation, the complete surveyed target must be persisted/reviewed through
the selected authoritative inventory process. Reject mismatches with the approved
persistent target; otherwise scheduled health would inspect different configuration.
For Git-managed environments this means a reviewed inventory revision. Local-file
users may update/import their own reviewed files instead of maintaining Git.

The initial workflow will resolve workload peers through read-only preflight,
obtain native approval and invoke the Deploy adapter. Before mutation, that
adapter will revalidate the approved peer set, target scope, required survey
answers and agreement with saved inventory, then invoke canonical deploy and its
input validation/post-health. Peer resolution will reuse Collection discovery;
the [peer-set binding contract](#revision-and-approval-binding) applies whether
peers are declared or discovered. No separate post-health workflow node is needed.
An unconfigured Day-1 fabric must not be blocked by a full-fabric pre-health
check that assumes deployment already exists.

Read-only preflight will bind the complete execution context before approval.
Exact revision/context revalidation inside the serialized mutation job is part
of this delivery; survey/inventory comparison alone does not establish that
contract. Real AAP snapshot/artifact behavior must be qualified before production.

A second click creates a separate approval request, not permission to overlap
mutation. Operators must cancel duplicates and avoid Project,
inventory, EE, credential and workflow changes while requests are pending;
cancel/reapprove after a change. Execution-time revalidation must reject changed
or expired context, including queued requests and changed peers.
Repeated deploy can reconcile the same target,
but the baseline's changing-task recap is not a guarantee of zero interruption.

### Add-stretch

This operation ships with Deploy and Health-Check and will not alias full deploy.

The operator requests one addition to the current authoritative environment.
The adapter will supply existing desired state and the requested addition to
reusable Collection validation; existing networking tasks will receive a complete
target only after additive safety is established.

1. Load the complete reviewed existing configuration and validate survey inputs
   for VLAN, name, subnet and gateway conflicts.
2. Construct all existing stretches plus the addition; preserve existing stretch
   definitions, shared settings, inventory membership and management targets.
3. Reject removal/modification of existing stretches, conflicting owned resources
   and unexplained relevant live drift using Collection read-only observations.
4. Invoke complete-state networking reconciliation with Collection preservation
   safeguards; omission must not trigger unrelated resource pruning.
5. Run canonical post-change health.

With SCM inventory the complete target is already in the reviewed Git revision
before step 1. With AAP-owned inventory the adapter saves the complete target
only after step 5 succeeds, so a failed rollout leaves the previous target
saved and the same addition is retried.

For example, adding VLAN 300 to VLANs 100 and 200 produces a complete target of
100, 200 and 300. Passing VLAN 300 alone to full deploy is unsafe. Survey/API
inputs will not require manual baseline/target SHA selection or ancestry checks.

The existing-state baseline must be reviewed desired configuration, not live drift
or a synthetic state obtained by deleting the requested VLAN from a target. Git
history or a reviewed snapshot may provide evidence internally. A rollout can
partially reconcile runtime: retry must reload authoritative state, inspect owned
resources, re-prove preservation and rebuild the complete target before mutation.
Atomic rollback and zero traffic interruption are not guaranteed.

### Health-check

Use the canonical Collection health operation. The adapter will validate a
nonempty, unambiguous target inventory, invoke health and preserve failures as
failed AAP jobs. Health will remain read-only and will not initialize keys or run
deploy to repair missing configuration. Scheduling and health-only launch access
will use native AAP resources; no mutation approval is required.
Initial scheduling will default to every five minutes through
`aap_evpn_healthcheck_interval_minutes`, with `aap_evpn_healthcheck_rrule` for a custom rule
or explicit removal. Configuration-only tests and undeployed hosts must use an
empty rule to prevent unintended health launches.

### Upgrade

`upgrade` means gateway/appliance OS image and bundled appliance software upgrade
through bootc. It does not independently upgrade AAP, its EE, the Collection
package, the FRR image, arbitrary RPMs or workload/OCP nodes.

| AAP responsibility | Collection responsibility |
| --- | --- |
| Approved immutable appliance release selection, source/credential references, environment/targets, approval, revision revalidation, RBAC, serialization and traceability | Bootc preflight, image validation/preparation, peer-health gating, serial activation, reboot/reconnect, expected-image verification, post-health, failure-stop and guarded recovery |

The adapter will consume the final merged interface tracked by CORENET-7510 /
PR #62. Select releases from an administrator-controlled catalog or equivalent
reviewed binding, preferably by digest. Operators will not supply arbitrary image
references, mutable tags, local paths or batch sizes. Qualify supported registry
and/or local-source modes against that final interface; content must be accessible
and validated before activation, without AAP implementing distribution internals.

1. AAP resolves the approved release, qualified peers and governance context.
2. Before approval, use only reviewed read-only checks; do not invoke a mutating
   upgrade playbook as an inspection mechanism or invent a preflight variable.
3. After approval and revalidation, the Collection performs preflight, verifies
   current/peer health and prepares the approved image.
4. Activate one peer at a time. Require reconnect, expected booted-image identity,
   post-health and a healthy independently serving peer before progression.
5. Stop later-peer activation on failure. Where safe and supported, recover the
   failed member to its previously verified image, verify it and fail the run.

Uncertain or unrecoverable state requires operator/console recovery before retry.
A later failure does not imply fleet-wide automatic rollback of successful peers.
AAP will not compensate for missing Collection safety with another upgrade role;
required safety gaps leave production upgrade unqualified. Nonsecret run/release,
previous/candidate image and recovery-outcome evidence must survive; private keys,
registry credentials, tokens and configuration contents must not enter artifacts.
Production activation requires the real bootc VM and redundancy evidence under
[Testing and qualification](#testing-and-qualification).

## GitOps, approval and authorization

For a Git-managed environment, reviewed inventory Git is authoritative for
persistent desired state. AAP will consume native Project/inventory-source
snapshots; it will not leave long-lived survey-only configuration on gateways.
For local imports, use the reviewed imported inventory snapshot and its identity;
Git-only webhook behavior applies only to Git-managed environments.

### Revision and approval binding

The first implementation delivery will validate the expected automation Project SHA, successful
sync, branch-override/update-on-launch restrictions and, in SCM inventory mode,
the expected inventory synchronization revision during setup. Branches such as
`main` remain valid selectors; the resolved commit is compared separately.
Deploy and Add-Stretch will bind the complete execution context below before
approval and revalidate it immediately before mutation. Setup-time revision
checks alone are insufficient. Changed context invalidates the pending request;
require fresh validation and approval rather than relying on an operator freeze
to substitute for execution-time checks. Qualify native snapshot, artifact and
queued-job behavior on real AAP before production acceptance.

Reviewed inventory remains authoritative for declared topology and discovery
configuration. When `cloud_workload` is empty, the Collection may continue to
discover running frr-k8s pods. Because their nodes become relay FRR neighbors,
the resolved peer set is an explicitly approved runtime input, not an unreviewed
exception to GitOps authority. Before approval, read-only preflight will record
the normalized peer names and private IPs together with the discovery cluster,
namespace and selector context. Inventory-declared peers will be bound in the same
way, without requiring discovery or manual inventory population for dynamic mode.

Inside the serialized mutation job, re-resolve the peers using the same reviewed
source immediately before writes. Added or removed peers, changed names/addresses
or changed discovery context must stop the request and require fresh preflight
and approval. Failed discovery or an empty result must fail closed. Deploy must
consume exactly the approved set; subsequent task-level discovery must not replace
or extend it. Changes after that check are handled by a new governed request,
not by silently adding neighbors during the running deployment. AAP will consume
Collection observations rather than implement a second discovery mechanism.
Standalone read-only Health-Check may continue discovering current peers without
approval; its observations do not authorize changes to relay configuration.

| Bound identity | Purpose |
| --- | --- |
| Automation revision | Exact reviewed adapters and automation content |
| Inventory revision/snapshot | Authoritative desired state and membership |
| Environment and management targets | Prevent substitution or expansion of execution scope |
| Workload peer set and source context | Bind declared/discovered peer names and private IPs, including discovery cluster/namespace/selectors where used |
| Normalized operation input and complete target identity | Tie approval to the actual requested change |
| Runtime Collection/EE identity | Identify the automation runtime independently of the appliance release |
| Appliance release/source, for upgrade | Bind the OS image selection without overwriting runtime provenance |
| Relevant live observations | Detect drift that invalidates execution safety |
| Workflow identity and approval lifetime | Reject unrelated, replayed or expired contexts |

Each mutating operation will resolve and validate that context, publish nonsecret
approval evidence, pass through native approval, then re-observe/revalidate inside
the serialized mutation job immediately before writes. Hash deterministic,
normalized context; do not persist private keys or raw secret-bearing inventory.
Native workflow artifacts may carry evidence only after their precedence and
propagation are qualified; arbitrary launch extra-vars cannot supply approval.

If webhook revision B is validated and the authoritative branch advances to C
before execution, approval for B must not deploy C. Prefer rejecting stale
requests and requiring fresh validation/approval. Do not silently substitute HEAD;
validate native SCM/inventory synchronized metadata and snapshot behavior on AAP
2.7. Independently changing Project/JT configuration, target scope or relevant
credential identity also invalidates materially changed approved context.

| Concurrent add-stretch change after validation | Required handling |
| --- | --- |
| Requested VLAN 300 is removed/changed, or a subnet/name/gateway/shared setting/target changes | Stop the stale request; reload and reject conflicts or require revalidation |
| Reviewed change independently adds VLAN 400 | Reload the authoritative state, preserve 400, rebuild the complete target with 300 and validate it again |
| Rebuilt target/context differs from the approved one | Require fresh approval; prior approval does not authorize the combined target |
| Runtime partially changed after failure | Inspect live owned state and re-prove additive safety before approving a retry |

When an inventory revision is intended for controlled add-stretch, prevent the
normal deploy webhook from independently applying it as a full deploy. Use an
explicit reviewed repository/webhook policy or simple routing input and validate
it before execution; do not introduce automatic Git-diff operation dispatch.
Validate event repository, ref, event type and revision; only supported provider
metadata may select a snapshot. Provider callback credentials and incoming webhook
secrets are distinct, and receiver URLs must come from the native AAP resource.

Native webhook support will configure only the governed Deploy workflow receiver,
its optional provider callback credential and receiver disable behavior. For an
inventory-repository push, native Project/inventory-source synchronization will
provide the reviewed desired state to read-only preflight; no interactive survey
answers are expected from the webhook. Interactive Deploy launches still require
the survey answers to agree with authoritative inventory. Validate the event
repository/ref/revision, bind the resulting context to approval and reject stale
events or context before mutation. Receiver configuration alone does not satisfy
4.1.5: input delivery, synchronization and revalidation ship in the same branch
and require real AAP qualification. Keep webhook delivery disabled for
configuration-only testing.

### RBAC and serialization

| Team responsibility | Native grants |
| --- | --- |
| Deploy operators | Launch governed Deploy workflow; no raw mutating JT Execute |
| Add-stretch operators | Launch governed Add-Stretch workflow; no raw mutating JT Execute |
| Health operators | Execute read-only Health-Check JT |
| Upgrade operators | Launch governed Upgrade workflow when delivered |
| Approvers | Approve the relevant workflow gates; separate from ordinary operator duties |
| Platform administrators | Administer managed objects and customer-owned prerequisite bindings |

The initial four references will be `aap_evpn_operators_team`, `aap_evpn_healthcheck_team`,
`aap_evpn_approvers_team` and `aap_evpn_admins_team`, each resolving to a distinct existing
team reference. The operator team will launch both Deploy and Add-Stretch
workflows. Upgrade will extend the declarative resource and grant/revocation
lists with its own delivery; its operation-specific references are not initial
prerequisites.

Use Gateway role assignments with actual role-definition names/IDs and native
Controller object types such as `awx.jobtemplate` and `awx.workflowjobtemplate`.
Reconcile conflicting direct grants only on integration-managed resources. Audit
organization/team/global inheritance and overlapping memberships; removing a
direct grant alone cannot revoke inherited access. Webhooks attach only to governed
mutation workflows. Local mutation remains an administrator/product recovery path,
outside ordinary operator permissions and subject to the same change controls.

Bind mutating jobs for an environment to the same qualified Container Group with
`max_concurrent_jobs: 1`, fallback disabled and no job slicing or simultaneous
mutation. Initial Health-Check jobs will share this group and its capacity.
Follow-up execution-context revalidation must stay in the mutation job. Serialization governs
host writes, not Git commits or external tools; owners must coordinate all writers
to the fabric. Queued requests must pass the revision/approval checks above.

## Execution environment and WireGuard identity

Customers supply the EE; this delivery will provide neither an image nor a build
recipe. Setup will validate the existing EE reference and approved immutable image
binding. Runtime Collection/content provenance, tool availability, actual job
identity and role resolution require separate validation; matching configured
metadata alone does not prove them. Preventing Project-level installation/search
paths from shadowing the approved EE Collection remains a runtime qualification
and hardening requirement.

Keep administration, runtime and test dependencies separate. Administration uses
platform/controller Collections outside ordinary gateway jobs; runtime requirements
come from `galaxy.yml`, `requirements.txt`, `bindep.txt` and
`meta/execution-environment.yml`; Molecule/test companion content stays outside
the customer runtime. Use Ansible Builder's dependency metadata handling rather
than maintaining another hard-coded dependency model.

### WireGuard identity across ephemeral jobs

The Collection owns WireGuard key generation and reuse; AAP supplies credentials
and execution context. The integration depends on the reviewed recovery behavior
tracked by [PR #73](https://github.com/openshift/evpn-gateway-appliance/pull/73):
when the job-local cache is absent, recover keys from the gateways' deployed
`/etc/wireguard/wg0.conf` and generate only missing keys. Unreachable gateways or
read errors other than missing files must stop recovery. Existing CLI cache
behavior remains supported.

The customer EE must provide `wireguard-tools`, an executable `wg` and a writable,
private job-local cache. Key generation and public-key derivation run inside the
job pod. Keep private keys out of EE images, Git, surveys and job artifacts;
suppress key-handling logs and diffs, and use only nonsecret approval/audit
evidence, never private-key hashes.

Before real Deploy, verify that the effective Project/Collection roles include
this recovery behavior. Qualify initial deployment, a fresh-pod rerun and a
partial-deployment retry, confirming existing identities are preserved. If both
the cache and deployed keys are lost, restore secure backups or follow a reviewed
recovery procedure. Pod deletion must never imply approval to rotate keys.

Workload discovery is independent: populate `cloud_workload` and required
`private_ip` values in inventory to use the existing static-peer path without
querying Kubernetes. Customers opting into dynamic discovery still need its
Kubernetes dependencies and credentials, plus the governed
[peer-set binding contract](#revision-and-approval-binding) for mutation.
Optional paths must retain accurate dependency metadata; PyYAML and other
libraries may also serve ordinary Ansible
or other Collection features and must not be removed indiscriminately.

Runtime qualification before gateway mutation must verify required tools,
Python/library versions, effective Collection/role resolution and deployed-key
recovery behavior.
A read-only readiness check may automate that evidence without installing
missing packages at job launch. Such a check
must work on an unconfigured fabric and is distinct from full-fabric health.
Image pull, SCC, network access and credential permissions require real execution.
An optional reference EE recipe remains outside the three delivery branches; shipping a maintained
production image would require its own build, registry, patching and qualification
ownership. Neither is part of the initial AAP object-configuration delivery.

## Testing and qualification

| Boundary | Required evidence |
| --- | --- |
| Local/unit | Input normalization/type rejection, complete target construction/validation, additive preservation/conflicts, Git/event/revision checks, approval expiry/context, release identity and mocked host commands |
| Configuration rendering | AAP resource arguments, survey restrictions, success-only graph, credential separation and common scheduling bindings |
| Real AAP 2.7 | Resource creation/reapplication, Project/inventory synchronization, EE/credential bindings, templates, surveys, schedules, webhook authentication, RBAC and actual execution |
| Real infrastructure | Disposable-fabric deploy/add-stretch/retry/health, plus real bootc VM image preparation, serial reboot/reconnect, traffic continuity, failure-stop and guarded recovery |

The `test/aap/` suite will reuse repository tooling. Local command mocks
and recording plugins will not prove API parameter support, scheduler behavior,
authorization or reboot recovery.

Real AAP acceptance must prove successful approval, denial, timeout, preflight
failure, stale inventory revision, changed inputs, wrong environment/target and
direct raw-template bypass attempts. It must exercise the canonical health
wrapper's Project-relative path and installed-Collection role resolution inside
the actual EE, alongside source-checkout/installed-Collection tests. Also verify
the actual job EE binding, scheduled no-change health and competing mutation
requests. Reapplication must distinguish resource convergence from sync actions.

Peer-binding tests must cover both inventory-declared peers and discovery when
`cloud_workload` is empty. Verify unchanged peers pass, additions/removals or
name/address/source-context changes invalidate approval, and empty/failed
discovery stops before mutation. Confirm the relay receives exactly the approved
neighbors and no later discovery silently changes them. Standalone Health-Check
must retain its read-only discovery behavior without an approval requirement.

GitOps tests must advance the inventory branch before preflight and during
approval. Cover conflicting removals/edits and independent additive commits,
complete-target reconstruction, preservation of the other addition and fresh
approval for changed context. Verify that an unrecorded survey candidate cannot
mutate Git-managed hosts, and that retry reloads both desired and live state.

Upgrade acceptance will reuse the final Collection's lifecycle tests where
available. AAP-specific tests must verify release/target/source binding, content
availability through the actual EE execution path, and that no mutating Collection
upgrade call occurs before approval.

Real bootc VM acceptance must cover current-state inspection, approved image
identity/trust, preparation/staging, already-current behavior, serial progression,
independently serving healthy peers, reboot/reconnect, expected booted-image
verification and post-upgrade health. Test failed preparation, failed reboot,
failed health gates, stop-before-next-peer, guarded and mixed-version recovery,
failed recovery and operator/console recovery. Qualify configuration integrity,
traffic continuity and each enabled source mode before production activation.
Distinct target identities, exclusion of competing image writers and safe
handling of interrupted runs are required product acceptance conditions.
Mocked commands and container-only tests cannot replace this VM evidence.

Source validation will use the existing `make check OFFLINE=1` gate, extended
with relevant adapter tests. Authenticated administration-module checks and live
acceptance will require trusted, opt-in environments. Untrusted PR jobs must not
receive AAP, lab or publication credentials.

Production activation will require qualified product support and real AAP/runtime
and infrastructure acceptance evidence.

## CI, packaging and publication

Supported AAP setup content will ship in the **same versioned Collection artifact**
as the gateway roles. Extend packaging allowlists/required-path checks for `aap/`,
keep `extensions/`, lab inventory, caches, secrets and test fixtures excluded, and
verify the built payload rather than inferring publication from source placement.

1. PR CI runs offline schema/resource rendering, survey, input, safety and package
   tests through the existing repository gates, plus Collection lint/sanity checks.
   No untrusted PR job receives AAP administrator, lab or publishing credentials.
2. Build `network.evpn_gateway` from `ansible/`. Install the tarball into a clean
   environment, resolve the shipped setup includes/imports and verify runtime and
   administration dependency separation.
3. A trusted, authorized release pipeline publishes the tested Collection content
   to the approved Automation Hub endpoint. Retain source revision, Collection
   version, tarball checksum and verified manifest/content identity; perform
   customer-endpoint readback and applicable signature verification.
4. The consumer installs the Collection from Hub, installs separate administration
   dependencies and explicitly runs the shipped AAP setup playbook against their
   Platform Gateway using private inputs. Installation alone creates no AAP objects.
5. The native AAP Project synchronizes the reviewed automation revision; configured
   templates/workflows then launch Collection operations in the customer's EE.

Setup calls AAP APIs to create configuration objects; it does not upload the
Collection to Hub or publish an EE. Hub distributes the setup playbooks, while AAP
stores the configured templates/workflows. Project-relative job entrypoints still
need matching Project content and qualified installed-Collection resolution.
Document invocation from both a source checkout and an installed Collection;
do not assume an arbitrary `aap/` playbook supports FQCN launch without an explicit
tested Collection playbook entrypoint.

Reuse the repository's [Collection artifact/publication contract](ci-bootstrap-spec.md#collection-and-ee-artifacts).
The authorized publisher, destination/content class and release ownership remain
subject to [decision 15](kickoff-decisions.md#decisions-at-a-glance).
Do not add a separate template publishing service or assume a particular CI
provider is already authorized to publish to Red Hat Automation Hub.

## Delivery and acceptance

Delivery will use exactly three review branches: documentation; the combined
Deploy/Health-Check/Add-Stretch integration with RBAC, GitOps and production
approval; then Upgrade. Shared initialization belongs to the combined
implementation branch, not a separate review unit.

Initialization means validating and binding customer-owned shared resources,
optionally importing inventory, and creating the three-operation native
configuration and its governance. It does not provision the AAP installation,
Project, EE, execution group, credentials or teams.

Each branch starts directly from the relevant current `main`; dependencies must
merge to `main` first rather than using stacked branch ancestry. The combined
implementation branch is `aap-integration-impl` (delivery 2 below).

| Delivery / branch | Scope and subtasks | Acceptance evidence |
| --- | --- | --- |
| 1. `aap-design-documentation` | This combined HLD/LLD: architecture, operation contracts, security/EE requirements, qualification and delivery boundaries; documentation only | Reviewed design, valid links/anchors and source checks; no implementation bundled into this branch |
| 2. `aap-integration-impl` | Shared BYOI initialization and inventory binding/import; Deploy, Health-Check and Add-Stretch; required surveys; Collection additive safeguards/observations; native RBAC, GitOps and production approval; complete-context/peer binding and serialized revalidation; health scheduling/removal; Collection-owned WireGuard recovery dependency; packaging, documentation and tests | Three operation JTs plus supporting preflight/sync templates, surveys, governed workflows and team access converge on reapplication; additive/retry, exact-context, webhook/routing and authorization checks pass; real AAP/runtime qualification remains required |
| 3. `aap-operation-upgrade` | Final merged CORENET-7510 / PR #62 interface, approved appliance release and serial Collection lifecycle; extend the shared surveys, governance, RBAC and documentation for Upgrade | No pre-approval mutation; release/target/source binding and real bootc/redundancy/recovery qualification pass |

Initial API/UI acceptance covers creation and reconciliation of AAP objects; it
does not require running Deploy, Add-Stretch or Health-Check against placeholder hosts. Disable
the health schedule and webhook delivery for that test. Actual gateway execution
requires a qualified customer EE with `wireguard-tools`, the reviewed Collection
key-recovery functionality, real inventory/SSH and the runtime tests above.
Branch 2 is complete only when its full RBAC, GitOps, approval and
execution-context contract is delivered and qualified; creating receivers,
approval nodes and direct grants alone does not establish those guarantees.

Do not expose add-stretch or upgrade as full-deploy aliases or stubs. Keep CI
packaging checks and release publication with the combined initial delivery,
using the same Collection pipeline without waiting for all four operations.
