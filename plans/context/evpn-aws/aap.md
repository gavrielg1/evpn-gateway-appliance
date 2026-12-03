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
The first delivery will combine shared initialization, Deploy and Health-Check,
including their native RBAC, Deploy approval workflow and health schedule.
Add-stretch, upgrade and stronger GitOps execution-context guarantees will follow.

## Requirements and scope

| Criterion | Required behavior | First delivery and follow-up boundary |
| --- | --- | --- |
| 4.1.1 Deploy | Full deployment with survey prompts for stretches, ASNs and transport | Included: required survey adapter to the existing Collection model and canonical deploy |
| 4.1.2 Add-stretch | Day-2 VLAN addition with survey prompts | Follow-up: Collection preservation safeguards and a thin adapter; no initial template or stub |
| 4.1.3 Health-check | Scheduled, no-change validation with explicit failures | Included: canonical health adapter, health-only access and configurable native schedule |
| 4.1.4 Upgrade | Gateway bootc image update with rolling strategy | Follow-up: integrate the final reviewed Collection bootc lifecycle; no initial template or stub |
| 4.1.5 GitOps | Deploy trigger from the inventory repository | Partial: optional native Deploy workflow receiver; complete survey-input delivery and exact event/revision/context binding remain follow-up work |
| 4.1.6 RBAC | Separate deploy, health-check and upgrade permissions | Included for deploy/health/approval/admin responsibilities; add-stretch and upgrade grants follow their operations |
| 4.1.7 Production approval | Approval before production deployment | Included: native approval-to-Deploy graph; automated preflight/context binding and stronger execution-time revision revalidation follow |

The full scope comprises exactly four operations: `deploy`, `add-stretch`,
`health-check` and `upgrade`; only deploy and health-check will be exposed in the
first delivery. Full deploy remains reconciliation of a complete target, including on an
existing fabric; it is not an additive-only operation.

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
| [Collection metadata](../ansible/galaxy.yml) | `network.evpn_gateway` version `0.1.0`; `extensions/` and lab inventory are excluded from builds |
| [Deploy](../ansible/playbooks/deploy.yml) | Validates both gateway roles, configures relay and appliance, waits for convergence and runs canonical health |
| [Input validation](../ansible/playbooks/validate_inputs.yml) | Controller-side role validation before gateway mutation |
| [Health-check](../ansible/playbooks/health-check.yml) | Invokes `evpn_health_check` against relay and appliance groups |
| [On-prem argument specifications](../ansible/roles/evpn_onprem_appliance/meta/argument_specs.yml) | Defines nested stretch, BGP, tunnel and management inputs |
| [WireGuard keys](../ansible/roles/evpn_cloud_infra/tasks/wireguard_keys.yml) | Generates keypairs with controller-side `wg` and loads a persistent local `.wg-keys/keys.yml` cache |
| [Workload discovery](../ansible/roles/evpn_cloud_infra/tasks/discover_peers.yml) | Queries frr-k8s pods only when `cloud_workload` membership is absent |
| [Network reconciliation](../ansible/roles/evpn_onprem_appliance/tasks/nm_networking.yml) | Reconciles complete state and prunes omitted `ega-*` owned profiles |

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
                                  launch -> native approval -> Deploy adapter
                                                        |
                                     customer EE in an execution pod
                                                        |
                              Collection lifecycle -> provisioned gateways
```

Standalone/scheduled Health-Check will invoke its adapter without approval.
A separate preflight/artifact-producing job and exact approved-context checks
are follow-up extensions, not prerequisites for creating the first native graph.

| Layer | Responsibility |
| --- | --- |
| Collection roles/playbooks | Product schema, topology checks, networking, additive preservation, observations, health, bootc lifecycle and recovery |
| Published `aap/` administration | Reconcile native AAP resources and bind consumer-owned prerequisites; translate surveys through thin adapters |
| Inventory source | Persistent environment membership, management endpoints and nonsecret desired configuration; reviewed Git is authoritative in Git-managed environments |
| Native AAP | SCM/inventory synchronization, workflow execution, approval decisions, RBAC, schedules, webhook receiving, credentials and execution scheduling |
| Customer EE and execution infrastructure | Qualified Collection/dependency versions, registry access, execution capacity and network access |
| Native credentials / durable key storage | Customer credentials provide SSH/discovery/API access; initial WireGuard persistence uses a Kubernetes Secret. Native AAP key-credential injection is a proposed alternative below |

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
| `ansible/aap/vars/lifecycle.yml` | Initial Deploy/Health-Check definitions, fixed managed-object names, surveys, workflow graph and role assignments; future operations extend these data |
| `ansible/aap/tasks/` | Small native-resource configuration includes where they improve readability |
| `ansible/aap/playbooks/` | Thin operation/scope adapters; no duplicate product networking or bootc implementation |
| `ansible/aap/README.md` | Consumer prerequisites, setup, launch, EE/secret contracts and troubleshooting |
| `ansible/roles/` and `ansible/playbooks/` | Initially add Secret-backed WireGuard persistence while preserving local-file behavior; supplied-key alternatives, additive safeguards, observations and bootc integration follow as needed |
| `test/cac/` | Offline AAP resource, survey, scope and governance tests; excluded from the Collection artifact |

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
| Job Templates | Create Deploy and Health-Check together with delivered, synchronized adapters and fixed resource bindings |
| Workflow Templates / approval nodes | Create one Deploy approval-to-operation graph; no direct webhook on raw mutation templates |
| Health schedule | Default to every five minutes; allow administrator cadence override and explicit disable/removal |
| RBAC | Reconcile explicit assignments on managed resources and review conflicting/inherited permissions |

Names of objects created by setup will be fixed by the integration; references
to customer-owned prerequisites and inventory host names remain configurable.
Initialization will ship with both operation adapters; there is no standalone
zero-operation mode or general enable/disable selector in this delivery.
The fixed objects will be `EVPN Gateway - Deploy`, `EVPN Gateway - Health-Check`,
`EVPN Gateway - Deploy Workflow` and `EVPN Gateway - Scheduled Health-Check`.
Local-file import will use `EVPN Gateway - Inventory`; existing/SCM modes will
bind the supplied inventory reference.

An empty `aap_healthcheck_rrule` will remove the managed schedule, while an empty
`aap_webhook_service` will disable managed receivers. Superseded fixed Deploy
workflows will be retired after the replacement and grants are configured.
General cleanup of arbitrarily disabled future operations remains follow-up work;
it must not interrupt active jobs or delete customer prerequisites.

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
| Complete stretch list | Decode a structured JSON answer into `stretches[]`: `vlan`, `name`, `subnet`, `onprem_gateway`, optional `cloud_gateway` |
| On-prem, relay and workload ASNs | Map integers to `bgp.onprem_asn`, `bgp.infra_asn`, `bgp.workload_asn`; range 1–4294967295 and distinct eBGP ASNs |
| Maximum prefixes | Map to `bgp.max_prefix`; validate the Collection's supported bounds |
| Transport and tunnel inputs | Map to `tunnel.type`, `mtu_mode`, `onprem_ip`, `cloud_ip`, `network_cidr`, `port`; initially offer only qualified WireGuard |

The baseline derives VNI as `10000 + vlan`; the on-prem validator permits VLANs
2–4094. Survey values will be required user answers, not topology defaults hidden
in the setup variables. Native survey types/ranges provide basic checks; semantic
validation remains in the Collection rather than a second AAP product schema.

Before mutation, the complete surveyed target must be persisted/reviewed through
the selected authoritative inventory process. Reject mismatches with the approved
persistent target; otherwise scheduled health would inspect different configuration.
For Git-managed environments this means a reviewed inventory revision. Local-file
users may update/import their own reviewed files instead of maintaining Git.

The initial workflow will be native approval followed by the Deploy adapter.
After approval, that adapter will validate target scope, required survey answers
and agreement with saved inventory, then invoke canonical deploy and its input
validation/post-health. It will not create separate preflight or post-health
workflow nodes. An unconfigured Day-1 fabric must not be blocked by a full-fabric
pre-health check that assumes deployment already exists.

Stronger read-only runtime/context preflight before approval and exact revision/
context revalidation inside the serialized mutation job remain follow-up
requirements; the initial survey/inventory comparison is not equivalent to them.

A second click creates a separate approval request, not permission to overlap
mutation. Initially, operators must cancel duplicates and freeze Project,
inventory, EE, credential and workflow changes while requests are pending;
cancel/reapprove after a change. Automated queued-context rejection follows with
the stronger governance checks. Repeated deploy can reconcile the same target,
but the baseline's changing-task recap is not a guarantee of zero interruption.

### Add-stretch

This operation belongs to a later delivery and will not alias full deploy.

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
`aap_healthcheck_interval_minutes`, with `aap_healthcheck_rrule` for a custom rule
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

The first delivery will validate the expected automation Project SHA, successful
sync, branch-override/update-on-launch restrictions and, in SCM inventory mode,
the expected inventory synchronization revision during setup. Branches such as
`main` remain valid selectors; the resolved commit is compared separately.
It will not create runtime context hashes or prove snapshot immutability across
approval/queued execution. Until the checks below are delivered and qualified,
freeze relevant configuration while requests are pending and cancel/reapprove
after changes. The following table defines the stronger follow-up contract.

| Bound identity | Purpose |
| --- | --- |
| Automation revision | Exact reviewed adapters and automation content |
| Inventory revision/snapshot | Authoritative desired state and membership |
| Environment and management targets | Prevent substitution or expansion of execution scope |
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

Initial native webhook support will configure only the Deploy workflow receiver,
its optional provider callback credential and receiver disable behavior. Every
Deploy survey answer will still be required, with no saved topology defaults or
inventory fallback. A webhook alone therefore cannot complete a valid deployment
request. Automated reviewed-input delivery, event/ref validation, source-update
coordination and stale-context rejection are needed before claiming full 4.1.5
inventory-repository GitOps acceptance. Keep the receiver disabled unless those
input and operating-policy requirements are addressed for the test environment.

### RBAC and serialization

| Team responsibility | Native grants |
| --- | --- |
| Deploy operators | Launch governed Deploy workflow; no raw mutating JT Execute |
| Add-stretch operators | Launch governed Add-stretch workflow when delivered |
| Health operators | Execute read-only Health-Check JT |
| Upgrade operators | Launch governed Upgrade workflow when delivered |
| Approvers | Approve the relevant workflow gates; separate from ordinary operator duties |
| Platform administrators | Administer managed objects and customer-owned prerequisite bindings |

The initial four references will be `aap_operators_team`, `aap_healthcheck_team`,
`aap_approvers_team` and `aap_admins_team`, each resolving to a distinct existing
team reference. Add-stretch and upgrade will extend the declarative resource and
grant/revocation lists only when their templates are delivered; their teams and
templates are not initial prerequisites.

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

### Main design issue: persistent keys without an unnecessarily specialized EE

The baseline generates WireGuard keys in the Ansible controller filesystem. In
an AAP Container Group, that controller-side task runs inside a disposable job
pod. Losing the local cache can cause unintended key rotation; partial gateway
updates can then leave peers trusting different identities. EE images must never
be used as a store for private keys.

The initial runtime implementation will use a Kubernetes Secret backend to preserve
keys across jobs, while retaining the local-file backend for CLI/Molecule use.
CaC will explicitly set `wg_key_storage_backend: openshift_secret` and bind
`wg_keys_secret_name` and `wg_keys_secret_namespace`; the pod ServiceAccount
must have the documented Secret permissions. The Collection will create an
initial key map when absent, reuse existing identities, derive missing public
keys and reject detectable private/public corruption. It cannot distinguish a
deleted/emptied Secret from first use; recovery must restore the original identity
rather than relying on automatic regeneration.

This backend adds job-side Kubernetes
client libraries, `k8s`/`k8s_info` modules, Secret write permissions and cluster
coupling. It still requires EE `wireguard-tools` if keys are generated or checked
with controller-side `wg`. Providing no EE image does not remove those obligations
from the customer EE. An arbitrary base EE cannot be assumed compatible.

The recommended follow-up alternative for review is **pre-provisioned identities supplied by
a native AAP credential**, optionally backed by the customer's external secret
manager. AAP supports encrypted fields and temporary-file/environment injection;
the Collection would consume an explicit supplied-key interface and preserve the
existing CLI local-file path. Native credential storage is secret management,
not an additional topology database.

| Approach to qualify | Benefit | Required tradeoff / remaining work |
| --- | --- | --- |
| Native AAP credential with reviewed keypairs | Durable identities across pod deletion; no job-side Kubernetes Secret API | Administrator provisions/imports keys; add a Collection consume-only interface and preserve keypair validation |
| External secret manager linked to AAP credentials | Reuse existing enterprise storage and rotation controls | Qualify the provider's native lookup and snapshot/rotation policy |
| Precreated Secret mounted read-only through the Container Group pod spec | Job reads a file instead of calling Kubernetes | Customer owns namespace/mount permissions and initial keys; still needs a supplied-key Collection interface |
| Current local-cache generation on persistent storage | Retains automatic generation | Requires shared storage/permissions/concurrency design and EE `wg` |
| Keys generated and retained on gateways | Could keep private keys on their owning hosts and remove EE `wg` | Larger Collection lifecycle, public-key exchange and recovery work; not an AAP adapter workaround |

The preferred supplied-key flow would be:

1. An administrator generates or migrates reviewed keypairs outside ordinary
   Deploy, stores them in the selected credential system and binds one identity
   set per fabric. Existing deployments retain their current private identities.
2. AAP injects material into each authorized job through its native credential
   mechanism. No key values appear in Git, surveys, public extra-vars or artifacts.
3. The Collection validates completeness and public/private consistency before
   networking changes and consumes the same identities on every retry.
4. Missing/corrupt identities fail closed; no automatic generation fallback or
   silent rotation. Rotation is an explicit reviewed administrative action.

Removing `wg` from the EE additionally requires a qualified validation mechanism.
For example, Collection-owned read-only derivation could run on a gateway already
providing `wg`, using standard input with `no_log`/diff suppression. This needs
image/version and task-order validation; do not replace pair validation with only
a base64/length check or add custom cryptography to AAP.

**Decision required before changing the initial backend:** supplied keys change the earlier
automatic first-use generation/persistence requirement. Confirm whether automatic
generation during Deploy is mandatory, select the durable owner and approve the
migration/recovery contract. The initial delivery will retain the Secret backend
and its dependencies; credential-only consumption is not yet provided. Qualify
that initial backend before real gateway execution. Bind key changes/rotation
to approval validity through nonsecret identities, not private-key hashes in logs.

Workload discovery is independent: populate `cloud_workload` and required
`private_ip` values in inventory to use the existing static-peer path without
querying Kubernetes. Customers opting into dynamic discovery still need its
Kubernetes dependencies and credentials. Optional paths must retain accurate
dependency metadata; PyYAML and other libraries may also serve ordinary Ansible
or other Collection features and must not be removed indiscriminately.

Add a read-only runtime readiness check before gateway mutation as follow-up: verify
required tools, Python/library versions, Collection/role resolution and the
selected key source. Do not install missing packages at job launch. This check
must work on an unconfigured fabric and is distinct from full-fabric health.
Image pull, SCC, network access and credential permissions require real execution.
An optional reference EE recipe is a possible follow-up; shipping a maintained
production image would require its own build, registry, patching and qualification
ownership. Neither is part of the initial AAP object-configuration delivery.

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

Reuse the repository's [Collection artifact/publication contract](context/evpn-aws/ci-bootstrap-spec.md#collection-and-ee-artifacts).
The authorized publisher, destination/content class and release ownership remain
subject to [decision 15](context/evpn-aws/kickoff-decisions.md#decisions-at-a-glance).
Do not add a separate template publishing service or assume a particular CI
provider is already authorized to publish to Red Hat Automation Hub.

## Delivery and acceptance

The first review unit will be `aap-deploy-health-cac`, combining initialization,
Deploy and Health-Check. Do not split those implemented dependencies into separate
initialization/deploy/health delivery branches. Its initialization means validating
and binding customer-owned shared resources, optionally importing inventory, and
creating the two-operation native configuration; it does not provision the AAP
installation, Project, EE, execution group, credentials or teams.

Subsequent branch names below are proposed review units. Each starts directly
from the relevant current `main`; dependencies must merge to `main` first rather
than using stacked branch ancestry. No existing branch rename is required by this
delivery breakdown.

| Delivery / branch | Scope and subtasks | Acceptance evidence |
| --- | --- | --- |
| Initial `aap-deploy-health-cac` | Shared BYOI initialization and inventory import/binding; both canonical adapters; required Deploy survey; native Deploy approval; four-team RBAC; health scheduling/removal; optional workflow receiver plumbing; Secret-backed key persistence; packaging, docs and offline tests | Source/package checks pass and configuration-only AAP testing creates both JTs, survey, workflow/approval and team access with repeat convergence; runtime acceptance is a separate gate below |
| Follow-up `aap-operation-add-stretch` | Collection preservation/observation interface and additive safeguards, then the thin survey adapter and its governed access | Complete-target, conflict/drift, independent-addition, preservation and retry matrix passes |
| Follow-up `aap-operation-upgrade` | Final merged CORENET-7510 / PR #62 interface, approved appliance release and serial Collection lifecycle, with operation-specific grants | No pre-approval mutation; real bootc/redundancy/recovery qualification passes |
| Follow-up `aap-rbac-gitops-prod-approval` | Extend initial native governance with automated preflight/context revalidation, complete webhook input delivery, revision/routing policy and future-operation cleanup/grants | Real AAP exact-context, stale-event, changed-approval, routing, inheritance and overlapping-operation matrix passes |
| WireGuard/EE follow-up after decision | Evaluate native credential-backed supplied keys versus the initial Secret backend; automate runtime readiness as appropriate | Selected identity owner, migration/generation behavior, dependency reduction and recovery are qualified without weakening keypair validation |

Initial API/UI acceptance covers creation and reconciliation of AAP objects; it
does not require running Deploy or Health-Check against placeholder hosts. Disable
the health schedule and webhook delivery for that test. Actual gateway execution
requires a qualified customer EE, Secret access, real inventory/SSH and the runtime
tests above. Native approval and direct RBAC ship now; they do not establish the
stronger automatic stale-context or complete GitOps guarantees by themselves.

Do not expose add-stretch or upgrade as full-deploy aliases or stubs. Keep CI
packaging checks and release publication with the combined initial delivery,
using the same Collection pipeline without waiting for all four operations.

