# EVPN Gateway AAP integration plan

Ansible Automation Platform (AAP) will expose controlled lifecycle operations
around the existing `network.evpn_gateway` Collection. The Collection will own
product automation, while AAP will provide Git-backed inputs, operator workflows
and auditable change approval.

This design was reviewed against `main` at
`eb17e849327f50a695845ba39cfc08aa99d2c8c6`.

## Existing repository baseline

The [Collection](../../../ansible/README.md) is `network.evpn_gateway` under
[`ansible/`](../../../ansible/). Its existing entry points and roles provide the
following reusable behavior:

| Existing on main | Behavior and reuse boundary |
| --- | --- |
| [`ansible/playbooks/deploy.yml`](../../../ansible/playbooks/deploy.yml) | Configures the cloud relay, workload VTEP and on-prem appliance, applies monitoring, waits for convergence and runs health checks |
| [`ansible/playbooks/health-check.yml`](../../../ansible/playbooks/health-check.yml) | Runs the existing `evpn_health_check` role with privilege escalation |
| [`evpn_cloud_infra`](../../../ansible/roles/evpn_cloud_infra/) | WireGuard server and FRR relay, including local controller key generation/cache and relay interface cleanup |
| [`evpn_onprem_appliance`](../../../ansible/roles/evpn_onprem_appliance/) | WireGuard client, FRR VTEP and nmstate reconciliation of owned VLAN/VXLAN/trunk networking |
| [`evpn_cloud_workload`](../../../ansible/roles/evpn_cloud_workload/) | Standalone workload VTEP for lab/dev/test |
| [`evpn_monitoring`](../../../ansible/roles/evpn_monitoring/) | Existing exporter configuration |
| [`evpn_aws_infra`](../../../ansible/roles/evpn_aws_infra/) | AWS provisioning |

### Product inputs and reconciliation

The [existing shared variables](../../../ansible/inventory/group_vars/all.yml) and role
argument specifications define the product model:

| Existing input | Contract to preserve |
| --- | --- |
| `stretches` | Complete list of `vlan`, `name`, `subnet`, `onprem_gateway` and `cloud_gateway` definitions |
| `bgp` | `onprem_asn`, `infra_asn`, `workload_asn` and optional `max_prefix` |
| `tunnel` | Transport type, endpoint addresses, port, `network_cidr` and `mtu_mode` |
| Host/fabric inputs | `infra_relay_host`, `workload_vtep_host`, host `private_ip`, on-prem `trunk_interface` and `frr_image` |

VNI is derived as `10000 + vlan`. AAP will not introduce an arbitrary VNI survey
field or another product configuration schema.

The [on-prem networking tasks](../../../ansible/roles/evpn_onprem_appliance/tasks/nm_networking.yml)
reconcile complete desired state and remove omitted `ega-*` profiles. Relay tasks
also clean up interfaces, and normal deployment rewrites shared service settings.
Passing only a new VLAN to those roles is therefore not a safe additive operation.
The nmstate apply path reports changes even on some converged executions.

The lab transport is WireGuard. Peer references identify a single relay and
workload VTEP, with one host per product group in the sample inventory.

### Dependencies and tests

[`ansible/galaxy.yml`](../../../ansible/galaxy.yml) declares `containers.podman`,
`ansible.posix`, `amazon.aws` and `ansible.utils`. Existing control-side metadata
declares `boto3`, `botocore`, `netaddr` and `wireguard-tools`.

The [emulated fabric and Molecule lanes](../../../test/e2e/README.md) exercise product
roles using rootful targets. The existing test EE definition at
[`test/e2e/ee/execution-environment.yml`](../../../test/e2e/ee/execution-environment.yml)
includes the separate test companion Collection and provides a dependency
integration pattern. Repository source checks are defined in
[`rules.mk`](../../../rules.mk).

## Scope and assumptions

The feature will expose exactly four operations:

| Operation | Existing behavior to reuse | New work required |
| --- | --- | --- |
| `deploy` | Collection deployment orchestration and roles | AAP binding, normalization, validation, credentials and reviewed execution |
| `add-stretch` | Networking roles and stretch schema | Complete additive target construction, live-state preflight and preservation safeguards |
| `health-check` | Canonical playbook and health role | AAP binding/scheduling, no-change verification and useful failure classification |
| `upgrade` | Collection bootc lifecycle supplied as a separate dependency | AAP release/source selection, peer binding, approval integration and qualification |

`reconfigure`, `undeploy` and AWS infrastructure provisioning are out of scope.
Deploy will configure already provisioned hosts, with AWS provisioning remaining
in the separate Collection operation.

IPsec, Direct Connect, HA creation and OCP-native workload deployment are out
of scope. Transport values in metadata are not evidence of support. The initial
adapter will require `evpn_aap_environment: lab`, and product guards will remain
until the corresponding capabilities are qualified.

The design assumes:

- AAP 2.7 is the target platform.
- Environment desired state is maintained in a separate, reviewed Git repository.
- Initial deploy, add-stretch and health-check operations use the existing
  WireGuard lab topology, with distinct SSH-managed hosts in the three product groups.
- Regular AAP instance-group execution capacity is available.
- Production upgrade depends on independently qualified redundant peers.
- Upgrade integration depends on a reviewed Collection release containing the
  separate upgrade work, rather than another AAP-owned product role.

## Architecture and AAP design

| Layer | Intended responsibility |
| --- | --- |
| Existing Collection | Product networking, appliance/cloud configuration, monitoring and health. Bootc upgrade will be reused from the separate Collection dependency |
| AAP orchestration | Resources, surveys, normalization, workflows, approval, RBAC, GitOps validation and release binding |
| Separate inventory Git | Reviewed environment membership and complete nonsecret desired configuration |
| AAP/external credentials | Administration, SSH, stable WireGuard identity, Git and registry access |

Operator launches and inventory webhooks will enter AAP. Adapters will
validate their context and invoke canonical Collection operations from the EE.
FRR, WireGuard and networking tasks will remain in Collection roles.

### Proposed repository changes

These new paths define ownership boundaries. Helper files may be consolidated
where that simplifies the structure without changing those boundaries.

| Proposed path | Intended responsibility |
| --- | --- |
| `aap/configure.yml` | AAP administration entry point |
| `aap/config/templates.yml` | Operation bindings and permitted surveys |
| `aap/tasks/resources.yml` | Shared Projects, inventory/source, EE and instance group |
| `aap/tasks/job-template.yml` | Fixed Job Template settings and credential references |
| `aap/tasks/workflows.yml`, `aap/tasks/rbac.yml` | Native approval workflow graph and least-privilege grants |
| `aap/tasks/gitops.yml` | Repository/ref policy and required GitOps configuration |
| `aap/tasks/observe.yml` | Nonsecret owned-state observations for revalidation |
| `aap/inputs.py`, `aap/inventory.py` | Schema normalization, static Git inventory and additive transition validation |
| `aap/governance.py` | Reviewed request/revision binding and approval-context checks |
| `aap/release.py` | Collection/EE release metadata generation and verification |
| `aap/playbooks/validate.yml` | Input and release preflight |
| `aap/playbooks/preflight.yml`, `aap/playbooks/approval.yml` | Context preparation and execution-time revalidation |
| `aap/playbooks/deploy.yml` | Deploy/add-stretch adapter around canonical deployment |
| `aap/playbooks/health-check.yml` | Adapter to the canonical health playbook, without a filename alias |
| `aap/playbooks/upgrade.yml` | Catalog selection and Collection upgrade invocation |
| `aap/requirements.yml`, `aap/examples/lab.yml` | Administration dependencies and nonsecret configuration example |
| `aap/ee/execution-environment.yml`, `aap/ee/build.sh` | Runtime EE definition and reviewed build |
| `aap/README.md` | Setup and operation instructions to accompany executable code |
| `test/aap/` | Adapter/configuration tests and opt-in real AAP acceptance |

Deployment roles will gain additive preflights and preservation controls.
WireGuard key tasks will accept injected identity while preserving direct
Collection usage. The canonical health playbook/role will gain result
classification to distinguish unhealthy state from query/execution failure.

### Resources and inputs

Administration will use the platform gateway, preferring `ansible.platform` for
platform identity/RBAC and `ansible.controller` for execution resources where
required. Exact Collection versions and API parameters will require
target-platform validation. Competing interfaces will not manage the same resource.

| Planned resource | Design requirement |
| --- | --- |
| Organization and teams | Reference existing identities, without creating unnecessary organizations/users/teams |
| Automation Project | Reviewed automation Git commit, overrides and update-on-launch disabled |
| Inventory Project/source | Separate reviewed target-binding commit and inventory path, explicit synchronization |
| Execution Environment | Immutable image binding, name `<inventory>_ee` |
| Instance group | Dedicated environment capacity with `max_concurrent_jobs: 1` |
| Credentials/types | Reference existing credentials, define stable WireGuard and private runtime Git types where needed |
| Job Templates/surveys | Four operation bindings, fixed inventory/EE/credentials and allowlisted input |
| Workflow Templates | Private preflight, native approval and guarded execution for mutations |
| Health schedule | Explicit environment-owned recurrence and enable policy |
| Webhook | Native inventory-repository push trigger on deploy workflow when GitOps is enabled |

Shared initialization will default to no enabled operations and will create no
templates referencing future playbooks. Reapplication must converge resource
definitions, with explicit synchronization jobs assessed separately.
Enabling GitOps will require the deploy webhook to be configured.

Survey adapter variables will normalize into the existing product model.
Deploy survey values will confirm reviewed stretches, ASNs and transport.
Add-stretch will accept the requested stretch and combine it with authoritative
existing configuration. Upgrade will select an administrator-reviewed release name,
including its immutable image identity and permitted release-source binding.
Health will not accept configuration overrides.

The static-inventory adapter will accept ordinary YAML rooted at `all` and
adjacent `group_vars/<group>.yml` and `host_vars/<host>.yml` in the separate
inventory repository. It will reject duplicate keys, executable templates,
plugins, secret variables and unsupported inputs. An explicit allowlist will
keep connection settings separate from product values.

Role defaults will remain fallbacks. Reviewed Git product state will supersede
stale AAP inventory-variable copies. Survey requests will remain subject to the
environment's desired-state review and persistence policy. Arbitrary extra
variables, inventory/SCM/credential overrides, limits and tag-based validation
bypasses will not be available to ordinary operators.

## Operation design

### Deploy

The deploy adapter will reuse the existing deployment playbook and
roles. It will normalize the complete reviewed inventory, validate VLANs,
addresses/CIDRs, ASN types/ranges, uniqueness, transport and target membership
before mutation, and bind execution to approved context.

Stable WireGuard identity will come from AAP Credentials. The existing
`wg_server_private`, `wg_server_public`, `wg_client_private` and
`wg_client_public` values will be injected as complete validated pairs.
The key-task extension will bypass local generation/cache only when a
complete identity is supplied. Partial/inconsistent identities must fail.
Direct Collection callers without injected identity will retain existing
behavior. Ephemeral EE storage must never determine production network identity.

After approval revalidation, the adapter will invoke canonical deployment.
The existing convergence/health work will be retained, and the workflow will
include explicit post-deploy health validation. Repeated execution must preserve
identity and avoid unintended changes, while allowing for existing nmstate
change reporting and service restarts.

### Add-stretch

Add-stretch will reuse the existing networking roles with safeguards that make a
day-2 addition strictly additive. Because those roles reconcile complete desired
state, the adapter must combine authoritative existing configuration with the
requested addition before invoking the Collection.

The operation will:

1. Load the complete existing desired stretch configuration for the environment.
2. Validate the survey's requested VLAN, name, subnet and gateway addressing
   against the existing definitions and reject conflicts.
3. Construct a complete target containing every existing stretch plus the
   requested addition.
4. Verify that existing stretch definitions, inventory membership, management
   targets and unrelated service settings remain unchanged.
5. Validate live owned state before writes, including FRR, WireGuard, owned
   network profiles, trunk/gateway addressing and interface ownership. Reject
   unexplained drift and resource collisions that make reconciliation unsafe.
6. After approval revalidation, apply the complete target through the existing
   roles with additive preservation enabled. Disable destructive pruning/relay
   cleanup and preserve unrelated monitoring and shared FRR settings.
7. Run post-change health validation.

If existing desired state contains VLANs 100 and 200, adding VLAN 300 must produce
a complete target containing 100, 200 and 300. VLAN 300 alone must never be passed
as the full desired state. Changes to existing definitions or conflicting VLANs,
names, subnets, gateways or owned resources must fail. An identical requested
stretch may be treated idempotently, subject to live-state validation.

For Git-managed environments, inventory integration will supply authoritative
snapshots. GitOps and approval controls will govern their selection, persistence
and execution binding.

A failed rollout may leave runtime partially reconciled. Retry must reload
authoritative desired state, revalidate the requested addition, reconstruct the
complete target and inspect live owned resources before mutation. Destructive or
unexplained drift must fail rather than being adopted. Rerunning the original
survey against stale state is unsafe. Atomic rollback and zero traffic
interruption are not guaranteed.

### Health-check

The health adapter will invoke the existing canonical playbook/role,
bind the reviewed inventory and use Machine credentials with necessary become
privileges. Operationally read-only commands such as `podman exec` and `wg show`
can require privilege escalation. No duplicate underscore playbook alias or
remediation role will be added.

Successful execution must aim for `changed=0`. Health results will make
validation failures distinguishable from failed commands, parsing and unreachable
targets, with failures propagated to AAP.

Scheduling will use an explicit environment recurrence, not a hard-coded cadence.
Lab scheduling may be optional. Production operation configuration will require
scheduled health according to policy.

### Upgrade

`upgrade` will update the EVPN Gateway/appliance operating-system image and
bundled appliance software through bootc. Independent updates to AAP, the EE,
the Collection package, the FRR container image or individual RPMs are outside this
operation. Workload and OCP nodes are not targets.

Upgrade depends on Collection bootc lifecycle functionality tracked by
[CORENET-7510 / PR #62](https://github.com/openshift/evpn-gateway-appliance/pull/62).
The upgrade delivery phase will integrate against the final reviewed and merged
Collection interface rather than duplicate its lifecycle logic in AAP.
Collection documentation will define source preparation, boot transactions
and recovery procedures.

| Layer | Responsibilities |
| --- | --- |
| AAP | Approved release selection, credential/reference and environment/target binding, approval, context/revision revalidation, RBAC, serialization and execution/release audit context |
| Collection | Bootc preflight, image validation/preparation/staging, peer-health gating, serial activation, reboot/reconnect, booted-image verification, post-health, failure-stop and guarded recovery |

Before approval, AAP must use documented read-only observations/health checks.
It must not invoke a mutating upgrade playbook to inspect state. If the
Collection has no read-only preflight interface, use those external read-only
checks or add a reviewed interface in the Collection. Unsupported variables
must not be used to assume a mutating call has become read-only.

| Required Collection input | AAP responsibility |
| --- | --- |
| Qualified target set | Bind reviewed on-prem appliance/infrastructure gateway peers, preserving fabric membership and management identity |
| Approved appliance release | Select an administrator-controlled catalog entry or equivalent reviewed binding to a digest-pinned immutable image |
| Approved image source | Bind a source supported and qualified by the merged Collection interface |
| Optional local release source | Provide approved content only where the final Collection interface supports and qualifies local distribution |

Ordinary operators must not supply arbitrary image names, mutable tags, registry
or local paths, or batch sizes. Source handling may use registry or approved local
content, but the release must be available to the execution path and validated
before activation. Enable only source modes qualified with the merged interface,
and record the selected release/source in approval and audit context.

Targets must be qualified redundant peers. Upgrade validation will accommodate
their reviewed inventory rather than impose the three-host deploy topology.

The upgrade will follow this safety sequence:

1. AAP will validate the approved release, target set and governance context,
   obtain approval and revalidate the execution context.
2. After approval, the Collection will perform upgrade preflight and verify
   current and serving-peer health.
3. The Collection will validate the approved image's identity, compatibility
   and trust, then prepare it before activation.
4. Peers will be upgraded serially, with serving-peer health checked before
   each activation and health validation after each reboot.
5. Each upgraded member must reconnect, boot the expected image and pass
   post-upgrade health before progression.
6. Failure must stop later-peer activation and enter the recovery contract below.

If a member becomes unhealthy after reboot, the Collection will attempt guarded
recovery where the previous verified image is safely recoverable. It must verify
the recovered image and host health, fail the overall upgrade transaction and
stop later peers even when recovery succeeds. Earlier successfully upgraded
members need not be rolled back as a fleet.

Uncertain or unrecoverable state requires operator/console recovery before
another attempt. Management SSH/become must survive loss of the EVPN path, with
console access available. Retry must inspect actual image/recovery state and
peer health, then obtain fresh approval if the execution context has changed.

Execution and recovery must retain nonsecret evidence identifying the run,
approved release/source, previous and candidate images, and observed outcome.
Retain relevant configuration-integrity fingerprints where the Collection
provides them. AAP artifacts and Collection recovery data must exclude private
keys, registry credentials, configuration contents and secret tokens.

Production upgrade requires real bootc VM qualification with independently
serving redundant peers. The ordinary nonredundant lab cannot prove rolling
availability; see [Testing and qualification](#testing-and-qualification).
If a required safety property is missing, production upgrade remains unqualified
rather than gaining a second AAP lifecycle/recovery implementation.

## GitOps, approval and authorization

The automation repository will contain Collection source, adapters and AAP
configuration. For a Git-managed environment, reviewed inventory Git is
authoritative for persistent desired state. The inventory repository owner must
protect the configuration branch and require review before merge.

Additive safety and revision safety will have separate responsibilities:

| Concern | Design responsibility |
| --- | --- |
| Preserve existing stretches | Add-stretch preservation logic |
| Detect conflicting VLANs, subnets, gateways and names | Add-stretch validation |
| Construct complete desired state | Add-stretch adapter |
| Detect unsafe live drift and resource collisions | Add-stretch live-state validation |
| Resolve authoritative desired state | Inventory/Git integration |
| Bind execution to reviewed state | GitOps/governance |
| Detect branch advancement | GitOps revalidation |
| Invalidate changed approval context | Approval/governance |
| Prevent concurrent host mutation | AAP serialization |

### Revision and approval binding

A survey will express the requested addition, not authorize runtime-only desired
state. The adapter may prepare a complete candidate from that request. In a
Git-managed environment, the normal repository review process must record the
complete intended target before host mutation. Once it is published, the
integration will reload the reviewed state, validate that it records the intended
target and obtain execution approval for that context.

An addition already recorded identically in the reviewed target may be confirmed
and reconciled idempotently. AAP will not apply an unrecorded addition and rely on
a later Git write-back. Where a repository review provides old/new revisions,
the integration may compare them internally for additive validation and audit.
Manual baseline/target commit selection will not be required by the survey/API.

| Planned identity binding | Required check |
| --- | --- |
| Automation Project revision | Exact reviewed SHA, checked against the running Project metadata |
| Inventory target binding | Pinned initialization revision defining membership and management targets |
| Inventory/desired-state revision | Exact reviewed configuration snapshot from the protected inventory branch |
| Environment and targets | Bound environment identity, membership and management systems |
| Operation input and complete target | Normalized requested addition or other permitted input, plus the full target or its identity/hash |
| Release and live-state identities | Collection/EE release identity and relevant owned-state observations |

Runtime Git fetch will load configuration separately from the pinned AAP inventory
source. Management-target changes will require reviewed inventory reinitialization.
Temporary checkouts will be discarded after validation. AAP will use normal Git
review and snapshot resolution, without an automatic merge engine, persistent
desired-state cache or distributed transaction service.

The inventory repository's native GitHub/GitLab push webhook will target the
deploy workflow only. AAP will be responsible for signature/secret verification,
and the adapter will validate controller-authenticated event metadata, repository,
allowed ref and exact commit against the protected branch head. Automatic
diff-based dispatch to add-stretch or upgrade is out of scope.

When an inventory change is intended for controlled add-stretch, the environment
must prevent the deploy webhook from independently applying that revision as a
full deploy. A reviewed repository/webhook policy or simple routing rule may
enforce this boundary without automatic Git-diff dispatch or a custom event router.
Execution will be event-driven, not continuous host-drift reconciliation.

Each mutating operation will validate and approve a specific reviewed snapshot
through these success-only stages, including lab qualification runs:

1. Preflight will validate the request and complete target, and bind the
   execution context defined above, including owned-state observations.
2. Native approval will pause execution. The approver will inspect nonsecret
   targets, normalized inputs, revisions and request identity in job artifacts.
3. The execute job will reacquire serialized capacity, re-resolve authoritative
   Git state and reobserve host state immediately before mutation.
4. Revalidation must match the approved context and workflow identity within an
   explicit approval lifetime, including queue/wait time. Changed revisions,
   input, complete target, environment/targets, release identity or relevant
   observations will require fresh validation/approval.
5. Collection mutation and health gates will run only after that check succeeds,
   using the frozen approved target rather than rereading branch-head configuration.

Denial, expiry and failed preflight must have no path into mutation. Workflow
artifacts will carry the approved context; a request hash will support
comparison/audit, not replace AAP authorization. Health-check will remain outside
this mutation approval flow.

For deploy, a webhook identifying commit B will validate and request approval
for B. If the branch advances to C before preflight or final execution
revalidation, the initial policy will stop the stale request and require a fresh
request for C. Approval for B must neither silently deploy C nor implicitly
authorize execution of an older revision.

For add-stretch, suppose a request to add VLAN 300 has a reviewed complete target
at B1 containing VLANs 100, 200 and 300. Before execution, another reviewed commit
advances the branch:

| New authoritative state | Required handling |
| --- | --- |
| B2 contains 100, 200 and 400 | The requested 300 has been removed from the reviewed target. Stop and resolve the conflict through review, not by silently reinserting it |
| B2 contains 100, 200, 300 and 400, with unchanged existing definitions | Re-evaluate the independent addition, reconstruct the complete target preserving 400, repeat additive/live-state checks and obtain approval for the new context |
| B2 changes VLAN 300's name/subnet/gateways, relevant shared settings, membership or management targets | Reject the stale request and require conflict resolution or revalidation of the affected environment binding |

An independent addition remains eligible for a fresh request rather than being
permanently rejected. The rebuilt candidate must match the reviewed persistent
target before mutation.

AAP serialization will prevent competing host mutations, not concurrent Git
commits. Revision revalidation is required even when host execution is serialized.

### RBAC and serialization

Existing teams will receive separate deploy, add-stretch, health, upgrade and
approval grants. Ordinary mutation operators will execute their governed workflow,
without raw mutating/preflight Job Template rights. Health-only users will receive
their health execution grant. Approvers will not need template-edit privileges.
Qualification must inspect inherited organization/team/admin permissions as well
as direct grants.

The concurrency boundary will be one environment-specific regular AAP
instance group with `max_concurrent_jobs: 1` and template fallback disabled.
Deploy, add-stretch, upgrade, private preflight and initially health will use it.
Template-local concurrency settings alone will not protect different operations.
Approval waiting will not hold a running-job slot, so revalidation is required
when execution resumes.

Different environment groups may run independently when capacity permits.
Sharing a group will serialize its environments globally. External CLI writers
or independently scheduled controllers cannot be protected by this boundary.
Serialization will use AAP capacity controls without an external lock service.

AAP hosting on OpenShift will require registered execution capacity compatible
with this regular instance-group model. Provisioning container groups, pod
specifications and execution nodes is outside that configuration. Container-group-only
hosting will require a separate reviewed execution design and scheduler tests.

## Execution environment and security contracts

| Dependency/credential domain | Planned boundary |
| --- | --- |
| AAP administration | Local administration process with platform/controller Collections and administrator credentials |
| Runtime EE | Product Collection and required dependencies, Git/SSH tools and release-source tools required by the qualified Collection interface |
| Test dependencies | Existing emulation framework and companion Collection, excluded from the production runtime EE |
| Managed-host tools | Gateway lifecycle tools, including `bootc`, remain on managed hosts. Release preparation may also require runtime-side tools according to the final Collection interface |
| Operator/approver | Separate AAP identities and least-privilege grants |
| Machine/SSH | Host access/become, with verified host trust |
| SCM/runtime Git | Separate Project sync and runtime read-only inventory credentials where needed |
| WireGuard | Stable complete key pairs, never regenerated from ephemeral EE storage |
| Registry/release content | EE pulls, approved appliance release availability, and separate managed-host registry authentication/policy |

Secrets will stay outside Git and surveys. Administration tokens will not be
injected into ordinary gateway jobs. TLS/SSH verification will remain enabled.
Private inventory Git access will need runtime credentials independently of
Project SCM access. Secret-bearing tasks will use appropriate logging controls,
and artifacts will contain identities/fingerprints rather than secret contents.

The runtime EE build will require reviewed committed source, a qualified
AAP base pinned by digest and resolved external dependency locks. It will derive
runtime requirements from the Collection, exclude administration/test Collections
and keep authenticated build configuration outside the image context.
The exact AAP-supported core/Python/host tuple must be qualified rather than
inferred from the CI image.

The release helper will record Collection name/version/source SHA,
manifest and tarball hashes, EE base and dependency-lock identity. Jobs will
verify a single intended installed Collection and its content before host work.
Job artifacts will bind this runtime metadata and the immutable EE image digest
to the execution context defined under [Revision and approval binding](#revision-and-approval-binding),
including source snapshots used for preservation checks. Upgrade evidence will
add per-member image identities and recovery outcomes as defined above.

Release owners will decide version changes and authorize publication. Different
published content must not reuse a version.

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

## Delivery and acceptance

Each numbered branch will start from the relevant current `main` after its
prerequisites are merged. The sequence is review/merge order, not stacked ancestry.

| Phase | Planned scope | Acceptance evidence |
| --- | --- | --- |
| `aap-design-documentation` | `plans/context/evpn-aws/aap.md` | Clear baseline/new-work boundaries and valid links |
| `aap-aap-initialization` | Shared Projects, inventory/source, credential references, runtime EE and capacity | Reapplication/sync, no templates referencing missing playbooks |
| `aap-operation-deploy` | Adapter, validation, stable identity, deploy JT and focused tests | Existing deploy reused, invalid input rejected, identity preserved |
| `aap-operation-add-stretch` | Complete additive target, live preflights and Collection preservation guards | Preservation, conflict rejection and safe retry |
| `aap-operation-health-check` | Health binding, classification and configurable schedule | Canonical no-change execution and failure propagation |
| `aap-operation-upgrade` | Catalog/source and peer binding around the separate Collection upgrade, EE artifact access and integration tests | Merged dependency and real VM safety/recovery qualification; product guards resolved |
| `aap-rbac-gitops-prod-approval` | Workflow governance, RBAC, webhook/revision binding and common serialization | Live approval, authorization, context and concurrency qualification |
