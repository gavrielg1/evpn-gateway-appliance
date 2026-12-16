# Initialize and configure EVPN Gateway on AAP

Run `configure.yml` from an administrator workstation or runner against an existing
AAP 2.7 environment. Supply the prerequisite resources below; setup imports your
local inventory or binds an existing one, without provisioning hosts or launching
operations. Continue with [EVPN Gateway operations](OPERATIONS.md) after setup.
Run workstation commands from the repository root unless using the installed-
Collection paths below. UI paths refer to AAP 2.7.

## Prerequisites

- An existing AAP 2.7 installation, its HTTPS Platform Gateway URL, a trusted CA
  chain and an API token authorized to configure templates, workflows, inventory
  and team role assignments in the selected organization.
- An administrator workstation/runner with compatible Ansible, access to the
  Gateway API and access to your approved Collection content server.
- Existing organization, machine credential, qualified runtime EE and an existing
  AAP **Container Group** with `max_concurrent_jobs: 1`. All jobs use that same
  group with fallback disabled, including both governed mutation operations. Other AAP
  controllers and external tools must not write the same fabric concurrently.
- An automation Project using `main`, a reviewed tag or a pinned commit,
  synchronized at the expected full commit SHA, with branch overrides and
  launch-time Project updates disabled, containing the thin scope/survey adapters
  under `ansible/aap/playbooks/` (`deploy.yml`, `health-check.yml`,
  `validate-targets.yml`), and Collection playbooks `deploy.yml`, `validate_inputs.yml` and
  `health_check.yml` under `ansible/playbooks/`. Project-root paths are used,
  not Collection FQCNs.
- An inventory selected through one of the modes below. For actual gateway
  operations, it contains provisioned `cloud_infra` and `onprem_appliances` hosts,
  optional declared `cloud_workload` peers with `private_ip` values, and the nested `stretches`,
  `bgp`, `tunnel` and host variables. Verify gateway SSH access and the
  required privilege escalation before launching an operation.
- Existing deploy-operator, health-only, approver and administrator teams. Supply
  uniquely resolvable names or numeric Gateway team IDs. Configure native
  role-definition names/IDs from your instance if the defaults differ. All four
  team references must be distinct; review overlapping users and inherited
  organization/global administrator roles.
- The user-supplied EE includes the reviewed Collection and its runtime
  dependencies; see [the EE contract](#user-supplied-execution-environment).
  Optional `aap_evpn_cloud_credential`
  is an existing runtime/discovery credential, not permission to provision AWS.
  If `cloud_workload` is empty, Deploy and Add-Stretch observe running frr-k8s
  nodes before approval and recheck the approved peers before mutation. Provide
  the working native Kubernetes connection in the execution pod, using kubeconfig,
  an attached credential or in-cluster authentication where configured. If an
  additional runtime credential is needed, reference it through
  `aap_evpn_cloud_credential`. Discovery needs read access to the selected frr-k8s pods,
  possibly on another cluster. Connection selection and TLS use the existing
  Kubernetes configuration. Standalone Health-Check retains ordinary Collection
  discovery behavior.

## User-supplied Execution Environment

Supply and register an EE through your platform's image-management process before
setup. All operation Job Templates bind to it; setup neither builds/registers the
image nor installs its packages. Administration and gateway-job environments have
separate dependencies.

| Requirement | User responsibility |
| --- | --- |
| AAP runtime | Choose an EE/Core/Python/Runner combination supported by the target AAP version and compatible with the Collection. The Collection requires Core `>=2.16.0`; that minimum does not qualify every newer dependency combination. |
| Product automation | Include the approved `network.evpn_gateway` Collection artifact from your content provider and use compatible Project content. A generic AAP EE does not necessarily contain it. |
| Collection dependencies | Resolve the runtime Collection requirements from [galaxy.yml](../galaxy.yml), including Podman, POSIX, AWS, Ansible utilities and Kubernetes content. |
| Python dependencies | Include [requirements.txt](../requirements.txt): AWS libraries and `netaddr` for IP validation. Optional frr-k8s discovery also needs the Python requirements of the selected `kubernetes.core.k8s_info` version, including the Kubernetes client and PyYAML; inventory-supplied workload peers skip that API path. |
| System dependencies | Install the packages declared in [bindep.txt](../bindep.txt) through approved repositories/entitlements. Provide an SSH client for gateway connections; standard AAP EEs normally supply it. |
| Role resolution | Make the installed Collection's short role names resolvable as described below; Project-root jobs do not automatically load `ansible/ansible.cfg`. |
| Publication and identity | Publish through your approved registry, retain reviewed artifact/dependency provenance, and register an immutable `repository@sha256:digest` reference in AAP. |
| Registry access | Configure the existing AAP EE/Container Group image-pull credential or pull secret as appropriate for your installation, and trust the registry CA. Do not embed registry credentials in the image or repository. |
| Execution access | Provide network access and Machine credentials with the required privilege escalation for every relay/appliance. Optional workload discovery has separate Kubernetes authentication/permissions. |

[meta/execution-environment.yml](../meta/execution-environment.yml) is Collection
dependency metadata: it points to [requirements.txt](../requirements.txt) for
Python dependencies and [bindep.txt](../bindep.txt) for system packages. It is
**not a complete EE build definition**, does not select a base image and cannot
install packages into an existing EE by itself.

When building or extending your EE with Ansible Builder, include the approved
`network.evpn_gateway` Collection in your EE build requirements so Builder can
process this metadata. Your configured package repositories must provide the
declared packages. Follow your platform's approved build, push and image-signing
process, then register the resulting digest in AAP.
[meta/runtime.yml](../meta/runtime.yml) records the Collection's Ansible Core
requirement. Installing the Collection with `ansible-galaxy` alone does not install
its system packages.

**The selected EE must include `wireguard-tools` and provide an executable `wg`
command.** WireGuard key generation and public-key derivation run inside the EE,
while the tunnel runs on the gateways. Install the tooling before launching Deploy.

Keep `ansible.platform`/`ansible.controller` on the administration workstation or
its own administration environment. Runtime jobs do not require these Collections
or the bootstrap API token. Keep private inventory, `.wg-keys/`, SSH keys and
registry/Hub tokens out of the production
image. Gateway configuration files, WireGuard services, FRR and nmstate on managed
hosts remain Collection/product responsibilities, separate from the controller's
EE dependencies.

**Role lookup.**

The Collection deployment and health playbooks call `evpn_cloud_infra`,
`evpn_onprem_appliance`, `evpn_monitoring` and `evpn_preflight` by short name;
roles also include `evpn_frr`. Installing the Collection alone does not make its
role directory a normal short-role search path. Configure the user-supplied EE's
runtime `ANSIBLE_ROLES_PATH` to include the approved installed Collection's
`roles` directory before other copies of those roles. For a common Builder
installation layout, that directory is:

```text
/usr/share/ansible/collections/ansible_collections/network/evpn_gateway/roles
```

This is an example installation path, not a required image layout. Determine the
actual location in your image and preserve other role paths your EE needs.
Configure this in your image/runtime configuration; it is not a `user_inputs.yml`
setting.
The source checkout's `ansible/ansible.cfg` is not loaded automatically when AAP
launches a Project-root playbook. Avoid Project-level Collection installs or role
search paths that shadow the reviewed content embedded in your EE.

**EE binding.**

In AAP 2.7, inspect **Automation Execution > Infrastructure > Execution
Environments**. Register the user-owned image through your platform process if it
is not already registered, then supply these references in private bootstrap
inputs:

```yaml
aap_evpn_execution_environment: '<EXISTING_AAP_EE_NAME>'
aap_evpn_execution_environment_image: '<REGISTRY>/<REPOSITORY>@sha256:<APPROVED_DIGEST>'
```

Use the exact registered name, uniquely resolvable by the bootstrap account. The
EE must be global or in `aap_evpn_organization`. The complete image string must exactly
match the AAP EE object's Image field and include its real registry manifest
digest; a mutable tag or invented digest is not accepted. This references an
existing resource and does not change its name, image or credentials.

`configure.yml` validates the metadata binding and disables launch-time EE
overrides. It does not pull/inspect the image, install dependencies, verify the
actual job pod's runtime identity or prove registry connectivity. Complete the
image checks before operation execution.

**Image checks.**

Using your approved registry access and a local Podman installation, point to
an image already pulled through your platform's process. These checks inspect the
user-supplied image without contacting gateway hosts:

```bash
export EVPN_EE_IMAGE='<REGISTRY>/<REPOSITORY>@sha256:<APPROVED_DIGEST>'
podman run --rm "$EVPN_EE_IMAGE" ansible --version
podman run --rm "$EVPN_EE_IMAGE" ansible-galaxy collection list network.evpn_gateway
podman run --rm "$EVPN_EE_IMAGE" ansible-doc -t role network.evpn_gateway.evpn_preflight
podman run --rm "$EVPN_EE_IMAGE" wg --version
podman run --rm "$EVPN_EE_IMAGE" ssh -V
podman run --rm "$EVPN_EE_IMAGE" python3 -c \
  'import boto3, botocore, netaddr; print("Runtime Python imports available")'
```

If using optional peer discovery, also verify its
Kubernetes dependencies:

```bash
podman run --rm "$EVPN_EE_IMAGE" python3 -c \
  'import kubernetes, yaml; print("Optional discovery imports available")'
```

Confirm the Collection version/content matches the artifact you approved. Check
all declared dependencies against their declared constraints; successful imports
alone do not verify versions. Test short-role file discovery separately:

```bash
podman run --rm -i "$EVPN_EE_IMAGE" python3 - <<'PY'
from pathlib import Path
from ansible import constants
roles = ['evpn_cloud_infra', 'evpn_onprem_appliance', 'evpn_frr',
         'evpn_monitoring', 'evpn_preflight']
paths = [Path(path).expanduser() for path in constants.DEFAULT_ROLES_PATH]
for role in roles:
    assert any((path / role / 'tasks/main.yml').is_file() for path in paths), role + ' is missing from the short-role search path'
print('Required short-role directories are available')
PY
```

Verify image pulling, role resolution and gateway access through AAP before
production operation. Operational key-retention requirements are in
[WireGuard identity and recovery](OPERATIONS.md#approval-concurrency-and-retries).

## Prepare your private user_inputs.yml

Keep your configuration outside the repository. The template is
[vars/user_inputs.yml](vars/user_inputs.yml); it contains resource references and
setup settings, not API tokens, SSH private keys or deployment survey answers.
Replace every `<PLACEHOLDER>` below with your environment's value before running
setup. AAP resource names must match existing objects exactly.

For a source checkout, select the setup directory:

```bash
export EVPN_AAP_DIR="$PWD/ansible/aap"
```

For an installed Collection, use its actual installation directory instead.
For example, with the default user-local Collection path:

```bash
export EVPN_AAP_DIR="$HOME/.ansible/collections/ansible_collections/network/evpn_gateway/aap"
```

Use one of those locations, then create your private configuration file. These
commands retain an existing file instead of overwriting it:

```bash
umask 077
export EVPN_AAP_INPUTS="$HOME/.config/evpn-gateway/aap/user_inputs.yml"
mkdir -p "$(dirname "$EVPN_AAP_INPUTS")"
if [ ! -e "$EVPN_AAP_INPUTS" ]; then
  cp "$EVPN_AAP_DIR/vars/user_inputs.yml" "$EVPN_AAP_INPUTS"
fi
chmod 600 "$EVPN_AAP_INPUTS"
```

Edit that file with your own values. This example selects local inventory import
and leaves scheduled jobs and webhook delivery disabled until the environment is
ready for operation:

```yaml
---
aap_evpn_organization: '<EXISTING_ORGANIZATION>'
aap_evpn_project: '<EXISTING_AUTOMATION_PROJECT>'
aap_evpn_project_revision: '<FULL_40_CHARACTER_SYNCHRONIZED_COMMIT_SHA>'

aap_evpn_inventory_mode: local_file
aap_evpn_inventory_file: '/home/<USER>/.config/evpn-gateway/inventory/hosts.yml'
aap_evpn_inventory: ''
aap_evpn_inventory_source: ''
aap_evpn_inventory_revision: ''

aap_evpn_execution_environment: '<EXISTING_EE_NAME>'
aap_evpn_execution_environment_image: '<REGISTRY>/<REPOSITORY>@sha256:<REAL_64_CHARACTER_DIGEST>'
aap_evpn_instance_group: '<EXISTING_CONTAINER_GROUP>'
aap_evpn_machine_credential: '<EXISTING_MACHINE_CREDENTIAL>'
aap_evpn_cloud_credential: ''

aap_evpn_operators_team: '<EXISTING_DEPLOY_TEAM>'
aap_evpn_healthcheck_team: '<EXISTING_HEALTH_TEAM>'
aap_evpn_approvers_team: '<EXISTING_APPROVAL_TEAM>'
aap_evpn_admins_team: '<EXISTING_ADMINISTRATION_TEAM>'
aap_evpn_role_definitions:
  job_execute: JobTemplate Execute
  workflow_execute: WorkflowJobTemplate Execute
  workflow_approve: WorkflowJobTemplate Approve
  job_admin: JobTemplate Admin
  workflow_admin: WorkflowJobTemplate Admin

aap_evpn_healthcheck_interval_minutes: 5
aap_evpn_healthcheck_rrule: ''
aap_evpn_approval_timeout: 3600
aap_evpn_webhook_service: ''
aap_evpn_webhook_credential: ''
```

| Input | Where to obtain it / required value |
| --- | --- |
| `aap_evpn_organization` | Name of your existing AAP organization |
| `aap_evpn_project` | Existing automation Project containing the repository playbooks |
| `aap_evpn_project_revision` | Full resolved SCM revision from successful Project synchronization, not its branch name |
| `aap_evpn_inventory_mode` and inventory fields | Choose the local-file, existing or SCM example in [Provide your inventory](#provide-your-inventory) |
| `aap_evpn_execution_environment` | Exact name of the existing global EE or an EE in the selected organization |
| `aap_evpn_execution_environment_image` | Exact Image field of that EE, using a real immutable registry digest |
| `aap_evpn_instance_group` | Existing Container Group with `max_concurrent_jobs: 1`; a registered Control/Execution instance is not this resource |
| `aap_evpn_machine_credential` | Existing AAP Machine credential for gateway SSH and the necessary privilege escalation; actual usernames/keys stay in AAP credentials or supported connection settings |
| `aap_evpn_cloud_credential` | Optional existing credential for workload discovery; leave empty when not required |
| Four team references | Four distinct existing team names or uniquely resolvable references; numeric Gateway team IDs may be supplied as quoted strings |
| `aap_evpn_role_definitions` | Native role-definition names or IDs for your AAP installation; retain the template values when they match |
| `aap_evpn_healthcheck_interval_minutes` / `aap_evpn_healthcheck_rrule` | Positive interval or custom recurrence; an empty rule removes the managed schedule |
| `aap_evpn_approval_timeout` | Approval-node timeout in seconds, integer 60–86400; default 3600 |
| `aap_evpn_webhook_service` / `aap_evpn_webhook_credential` | Optional provider settings described in [Scheduling and GitOps](#scheduling-and-gitops); leave empty for initial UI-driven setup |

Complete the [EE checks](#user-supplied-execution-environment)
before launching gateway operations. Keep deployment answers in operation surveys
and secret values in credentials, separate from these resource references.

**Managed resource names and ownership.** Setup manages these fixed names:

| Object | Fixed name |
| --- | --- |
| Inventory created by local-file import | `EVPN Gateway - Inventory` |
| Deploy Job Template (governed execution, administrator access only) | `EVPN Gateway - Deploy` |
| Add-Stretch Job Template (governed execution, administrator access only) | `EVPN Gateway - Add-Stretch` |
| Read-only Deploy preflight Job Template (workflow internal) | `EVPN Gateway - Deploy Preflight` |
| SCM synchronization Job Template (workflow internal, SCM mode only) | `EVPN Gateway - Inventory Sync` |
| Read-only Add-Stretch preflight Job Template (workflow internal) | `EVPN Gateway - Add-Stretch Preflight` |
| Read-only Health-Check Job Template | `EVPN Gateway - Health-Check` |
| Operator-facing Deploy Workflow | `EVPN Gateway - Deploy Workflow` |
| Operator-facing Add-Stretch Workflow | `EVPN Gateway - Add-Stretch Workflow` |
| Add-Stretch approval / survey | `Approve EVPN stretch addition` / `EVPN add-stretch parameters` |
| Deploy workflow approval node | `Approve EVPN deployment` |
| Deploy/workflow survey | `EVPN deployment parameters` |
| Health schedule (every five minutes by default) | `EVPN Gateway - Scheduled Health-Check` |

Users provide their own host names and data in `hosts.yml`, `group_vars/` and
`host_vars/`. Keep the Collection's required group names (`cloud_infra`,
`onprem_appliances` and `cloud_workload`) intact.

References to **existing** organization, Project, EE, Container Group, credentials
and teams remain environment-specific inputs. Existing/SCM inventory mode also
needs a reference to the consumer-owned inventory. These resources are not renamed
or created by setup. In `local_file` mode, `aap_evpn_inventory` is ignored: setup always
creates/updates `EVPN Gateway - Inventory` in the selected organization.
Setup resolves teams within the Gateway organization and binds their numeric IDs.
It prefers an EE owned by the selected Controller organization, falling back to
a global EE when no organization-owned match exists; other organizations' EEs
are ignored. Machine, optional cloud and enabled webhook credentials must belong to the selected
Controller organization.
Deployment values are supplied through the AAP launch survey; setup does not
prefill topology answers. Reapplying setup manages the survey definitions and
clears saved Job Template/Workflow extra variables. Keep the existing AAP
Jinja-in-extra-variables security policy unchanged.

Prepare the [runtime API credential](#configure-through-platform-gateway)
before running setup; governed workflows use it for context validation and
inventory synchronization or native-inventory persistence.

Unrelated or custom-named resources remain your administration responsibility.

## Provide your inventory

For local-file reimports, supply the complete inventory. Setup rejects omitted
existing hosts and removed or moved group memberships before updating inventory;
it does not silently retain stale execution targets. Review and explicitly remove
obsolete memberships or hosts in AAP before retrying the import. Adding hosts or
groups and reapplying an unchanged inventory remain supported. Preserve the
intended complete gateway target set throughout this administrative change.

| `aap_evpn_inventory_mode` | Input and behavior |
| --- | --- |
| `local_file` (default) | Read an absolute local YAML/INI inventory path plus adjacent variable files; create or update native AAP inventory, group and host records |
| `existing` | Bind an existing inventory in the selected organization without importing or modifying its data during setup |
| `scm` | Bind an existing SCM inventory source and verify its synchronized Git revision |

All operations use the selected standard inventory. `local_file` creates/updates
**EVPN Gateway - Inventory** and ignores `aap_evpn_inventory`; `existing` uses the named
inventory. Add-Stretch saves its healthy complete target in that same AAP-owned
inventory. AAP-owned modes have no synchronization sources; `scm` uses only its
configured source and keeps Git authoritative. The Inventory Writer is a separate
credential, not another inventory.

Declare `cloud_workload` peers with nonempty `private_ip` values, or leave that
group empty for Collection discovery. For discovery, configure
`frr_kubernetes_namespace` (default `openshift-frr-k8s`) and
`frr_kubernetes_label` (default `app=frr-k8s`) in inventory; all relay hosts must
agree. Governed jobs bind the sorted node names/addresses, namespace and selectors
to approval, then query again before mutation. Missing
access, empty results or changed peers/source stop the request and require fresh
preflight/approval. Keep the Kubernetes connection configuration fixed while a
request is pending: peer comparison does not independently identify the API
server when different clusters return identical peers. The approved peers populate only that job's in-memory
inventory; they do not write hosts back to inventory Git or AAP inventory.
For SCM mode, review declared topology and discovery settings in Git; for native
modes, review the saved AAP inventory. Add-Stretch must also match the already
configured relay neighbors; apply topology changes through governed Deploy first.
Standalone read-only Health-Check discovery does not authorize BGP configuration.

Deploy surveys request stretches, ASNs, transport and tunnel addressing/port.

**Local-file import.**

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
infra_relay_host: infra-router
```

Start `group_vars/all.yml` from the Collection's
[shared variable example](https://github.com/openshift/evpn-gateway-appliance/blob/main/ansible/inventory/group_vars/all.yml), and replace the
example topology with the intended `tunnel`, `bgp` and complete `stretches` state.
Also set `evpn_preflight_accept_internet_mode_limits: true`, which the WireGuard
preflight requires, and set `evpn_preflight_workload_mtu` to your workload MTU
(`0` reads it from the cluster).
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
aap_evpn_inventory_mode: local_file
aap_evpn_inventory_file: /home/<USER>/.config/evpn-gateway/inventory/hosts.yml
aap_evpn_inventory_source: ''
aap_evpn_inventory_revision: ''
```

Use an absolute path on the machine executing `configure.yml`. Setup creates or updates `EVPN Gateway - Inventory`. No inventory
Project, Git commit or SCM source is needed. Select `aap_evpn_inventory_mode: scm`
explicitly when using an SCM inventory source.

Bootstrap uses `ansible-inventory --export --list` with the static YAML/INI
plugins and the native `host_group_vars` loader. `group_vars/all` becomes AAP
inventory variables; named groups retain their hierarchy and variables; host
variables remain explicit overrides rather than flattened inherited copies.
Variables for implicit `ungrouped` hosts are applied to those host records.
Import data and API results stay out of logs and diffs.

The importer requires at least one host and a standard AAP inventory without
inventory sources. It rejects a competing SCM/cloud source rather than overwrite
its data. Reapplying the same inputs uses native resource reconciliation. Variables
on imported records are replaced by their supplied definitions, except that an
existing inventory-level `stretches` list is retained. This exception applies even
if the local list contains newer edits: local reimport is not a way to change
stretch desired state after AAP owns it. A local file that omits an existing host or group
membership is rejected before AAP is updated. Review the resulting AAP inventory before
launching a workflow. Remove obsolete records/variables explicitly through your
administration process; this importer has no pruning mode.

Do not reimport or edit inventory while a governed workflow is awaiting approval
or running. Imports are multiple API operations, not an atomic snapshot. A local
file has no Git revision: keep the imported inventory fixed while requests are
pending and cancel/reapprove a request after changing its target configuration.

**Align local files with AAP stretch state.**

Local import seeds the AAP inventory; it does not establish bidirectional
synchronization. After a successful Add-Stretch, AAP contains the complete updated
stretch list while your local file remains unchanged. For example, adding VLAN
300 to `[100, 200]` saves `[100, 200, 300]` in AAP. Importing the old file again
retains all three VLANs rather than deleting VLAN 300.

To keep your local inventory usable as an accurate backup or a seed for another
environment:

1. Wait for the Add-Stretch execution job to succeed, including its final inventory
   save. Resolve a failed save by retrying the same addition as described in
   [the Add-Stretch guide](OPERATIONS.md#add-stretch-survey-and-safe-operation)
   before taking a snapshot. Stop new workflow launches and wait for running jobs;
   cancel pending requests before changing inventory or its local inputs.
2. In AAP 2.7, open **Automation Execution > Infrastructure > Inventories** and
   select the inventory used by the workflow. Under **Details**, inspect its
   **Variables** and copy only the complete nonsecret `stretches` list. Use the
   current inventory, not an older job's approved target.
3. Replace `stretches` in your existing local `group_vars/all.yml` with that full
   list. Preserve its other variables, including `bgp` and `tunnel`, and keep
   management addresses in the existing `host_vars/` files. Do not introduce a
   competing `stretches` list in host or child-group variables.
4. Verify that every stretch and all of its fields match AAP: `vlan`, `name`,
   `subnet`, `onprem_gateway` and `cloud_gateway`. For the example above, include
   all three complete mappings, not just VLAN 300. This update copies desired
   state; it does not change gateways or AAP inventory.
5. Check local inventory parsing and group membership from your administrator
   workstation, replacing the path with your actual inventory file:

   ```bash
   ansible-inventory -i '/home/<USER>/.config/evpn-gateway/inventory/hosts.yml' --graph
   ```

   This checks inventory loading and displays membership, not stretch equality
   or gateway health. Avoid `--vars` or dumping inventory JSON into shared logs.

No automatic AAP-to-file export or Git write-back is implemented. If you no longer
need local imports, use `aap_evpn_inventory_mode: existing` and set `aap_evpn_inventory` to
the same inventory's name; no migration or second inventory is required.

**Existing and SCM inventories.**

For an inventory maintained directly in AAP, use:

```yaml
aap_evpn_inventory_mode: existing
aap_evpn_inventory: EVPN Gateway Fabric
aap_evpn_inventory_source: ''
aap_evpn_inventory_revision: ''
```

No source synchronization or inventory import runs in this mode. Populate the
inventory with the required gateway groups, hosts and complete desired state
before launch. AAP is the inventory authority for this operating model.

For reviewed Git-backed inventory, retain the source and revision contract:

```yaml
aap_evpn_inventory_mode: scm
aap_evpn_inventory: EVPN Gateway Fabric
aap_evpn_inventory_source: EVPN Gateway Inventory Source
aap_evpn_inventory_revision: <FULL_SYNCHRONIZED_COMMIT_SHA>
```

The existing source must use SCM, be successfully synchronized at the expected
commit and have launch-time updates disabled, including on its inventory Project.
Enable **Overwrite** and **Overwrite variables** on that source so each sync
represents the complete Git snapshot, including removed hosts/variables. Use a
dedicated source-owned inventory; manually added records are not preserved by
this SCM policy. Reviewed inventory Git remains authoritative in this mode.

## Configure through platform gateway

Complete/cancel active managed requests and pause schedules and other launchers
before applying or reapplying setup. Resource updates span several API calls and
require a quiet configuration window; setup rejects active managed jobs.

**Runtime API credential.**

The governed Deploy and Add-Stretch workflows require this existing runtime API
credential. Keep it separate from the administrator token used for setup.

1. Create a dedicated AAP service identity. Grant change access only to the target
   AAP-owned inventory, plus read access to the automation Project, EE, managed
   Deploy/Add-Stretch jobs and workflows, successful-job artifacts and the bound
   credential metadata needed for context validation. In SCM mode, grant native
   update permission on the separate inventory Project and Inventory Source;
   inventory PATCH permission is not needed in this mode.
   Do not use a system administrator's bootstrap token for runtime jobs.
2. Create a write-scoped OAuth token for that identity. Native RBAC limits which
   inventory/resources that token can access; the token's write scope alone does
   not restrict it to one inventory.
3. Under **Automation Execution > Infrastructure > Credentials**, create
   **EVPN Gateway - Inventory Writer**, type **Red Hat Ansible Automation Platform**.
   Enter the Platform Gateway HTTPS origin and OAuth token, enable certificate
   verification, and leave username/password empty when using the token. Supply
   secrets through AAP's credential form or an approved secret provider.
4. Run the normal setup with the same private bootstrap inputs. It references this
   credential on Deploy/Add-Stretch preflight and execution, and the SCM sync
   entry point when present. Health-Check receives no API credential. Setup does
   not create a token or print its value. If using
   a different existing credential name, supply
   `-e aap_evpn_inventory_writer_credential='<EXISTING_CREDENTIAL_NAME>'` during setup.
5. After setup creates the internal templates, grant the service identity read
   access to those templates/jobs and verify its API permissions. Ordinary
   operators still launch the workflow; they receive no raw JT execution or
   credential administration permission.

The native credential injects `CONTROLLER_HOST`, `CONTROLLER_OAUTH_TOKEN` and
`CONTROLLER_VERIFY_SSL`. The adapter uses `ansible.builtin.uri`; no administration
Collection, custom credential type or extra Python package is required in the EE.
Trust your Gateway CA in that image. See Red Hat's
[native Platform credential documentation](https://docs.redhat.com/en/documentation/red_hat_ansible_automation_platform/2.7/secure-ref_controller_credential_aap).

**Administrator bootstrap.**

Run setup from the administrator workstation/runner where you prepared
`EVPN_AAP_DIR` and `EVPN_AAP_INPUTS`. Install the administration dependencies there,
using your approved Hub authentication configuration outside Git:

```bash
ansible-galaxy collection install -r "$EVPN_AAP_DIR/requirements.yml"
```

Use an API token whose account can read the prerequisite resources and configure
inventory, templates, workflows, schedules and team assignments in the selected
organization. Set the following in the same Bash shell. Token entry is hidden;
keep shell tracing disabled and do not print the environment:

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
```

Use only the Gateway origin in `AAP_HOSTNAME`, without `/api/...` or a login path.
Both clients must use the same Gateway URL and token. The token stays in the
administrator shell; it is not a gateway-job credential or a `user_inputs.yml`
value.

If your Gateway uses a private CA, configure its trusted CA bundle before running
Ansible. Replace the path with a readable PEM bundle containing the necessary
trust chain. For a publicly trusted endpoint, retain the normal system trust
configuration instead:

```bash
export SSL_CERT_FILE='<ABSOLUTE_TRUSTED_CA_BUNDLE_PATH>'
export REQUESTS_CA_BUNDLE="$SSL_CERT_FILE"
```

Validate playbook syntax, then apply the resource configuration:

```bash
ansible-playbook -i localhost, "$EVPN_AAP_DIR/configure.yml" \
  -e "@$EVPN_AAP_INPUTS" --syntax-check
ansible-playbook -i localhost, "$EVPN_AAP_DIR/configure.yml" \
  -e "@$EVPN_AAP_INPUTS"
```

A successful run creates or updates the managed inventory when importing files,
five Job Templates (including Deploy and Add-Stretch preflight), a sixth native
inventory-sync entry point in SCM mode, two approval workflows, schedule settings and team
permissions. It does not launch gateway operations or synchronize Projects and
inventory sources. Reapply the same private file to reconcile configuration;
review the recap and resulting resources for errors or unintended changes.

Projects may track `main`, a tag or an approved commit. Synchronize the Project
first and copy its full resolved **SCM revision** into `aap_evpn_project_revision`.
Disable Project branch overrides and launch-time updates. In SCM inventory mode,
also supply the inventory source's synchronized commit as
`aap_evpn_inventory_revision` and disable launch-time updates on the source and its
Project. Review and update expected SHAs after an intentional synchronization;
revision fields contain commits, not the word `main`.

The synchronized automation Project must contain:

```text
ansible/aap/playbooks/deploy.yml
ansible/aap/playbooks/health-check.yml
ansible/aap/playbooks/validate-targets.yml
ansible/playbooks/deploy.yml
ansible/playbooks/health_check.yml
ansible/playbooks/validate_inputs.yml
```

These paths are relative to the AAP Project root, regardless of where the
administrator installed the setup Collection. Confirm that the selected
repository revision contains them before synchronization. Local workstation
files are not uploaded by `configure.yml`.

After finishing administration, remove the token from this shell:

```bash
unset AAP_TOKEN CONTROLLER_OAUTH_TOKEN
```

Re-enter a valid token before a later setup run. Revoke temporary bootstrap
tokens through your organization's credential lifecycle when no longer needed.

## Teams and permissions

Supply four existing, distinct teams in private bootstrap inputs:

| Input | Managed direct permissions |
| --- | --- |
| `aap_evpn_operators_team` | Launch the governed Deploy and Add-Stretch workflows |
| `aap_evpn_healthcheck_team` | Execute standalone Health-Check and manage its permitted native schedules |
| `aap_evpn_approvers_team` | Approve the Deploy and Add-Stretch workflows |
| `aap_evpn_admins_team` | Administer all managed Job Templates and both workflows |

Create/select those teams before running setup. The playbook grants each team
its listed native roles and removes conflicting direct execute, approve and
administration assignments on these managed objects. Deploy operators and
approvers receive no direct Execute permission on raw Deploy or Add-Stretch Job Templates;
health-only users receive no mutation launch or approval permission. Review the
changes before reusing teams that already have broader responsibilities.

Check effective permissions with separate non-admin test identities: health-only
can launch health but neither mutating workflow nor raw mutation template; deploy-only can launch both workflows
but neither raw mutating template nor standalone health; approvers can approve but cannot
launch mutations. Also test denial and expired approval. Keep team memberships
disjoint for these identities. Inherited organization/global roles, overlapping
memberships, unrelated team grants and administrator powers need native AAP
access review; removing a direct grant cannot revoke inherited access.

## Scheduling and GitOps

**Health-check schedule.**

Setup creates `EVPN Gateway - Scheduled Health-Check` with a **five-minute**
interval by default. Set the interval in your private bootstrap variables, then
reapply `configure.yml`:

```yaml
aap_evpn_healthcheck_interval_minutes: 15
aap_evpn_healthcheck_rrule: "DTSTART:20260101T000000Z RRULE:FREQ=MINUTELY;INTERVAL={{ aap_evpn_healthcheck_interval_minutes }}"
```

Set the recurrence rule as shown when enabling a previously disabled schedule.
Changing only the interval leaves an explicit empty rule disabled.
The interval must be a positive integer. Scheduling is configuration input, not a
Deploy survey answer. Choose a cadence that leaves enough time for health jobs
and deployments sharing the single-job execution capacity.

For a specific start time or a different recurrence, override the complete native
iCalendar rule instead; this takes precedence over the interval. For example,
start at a reviewed future UTC time and run every 15 minutes (replace the date):

```yaml
aap_evpn_healthcheck_rrule: 'DTSTART:20300101T090000Z RRULE:FREQ=MINUTELY;INTERVAL=15'
```

The default rule has a stable UTC anchor of `20260101T000000Z`; a past start
selects the next future occurrence rather than replaying missed jobs. Keeping the
anchor stable avoids moving the schedule on each setup run. In the AAP 2.7 UI,
authorized users can also adjust **Automation Execution > Templates > EVPN
Gateway - Health-Check > Schedules**; update the bootstrap values to match before
reapplying setup, which owns this schedule.

For hosts that have not been deployed, explicitly disable the schedule until
the first successful deployment and manual Health-Check:

```yaml
aap_evpn_healthcheck_rrule: ''
```

This removes only the fixed managed schedule, retaining the Health-Check template.
Enable it after the real hosts, runtime EE and saved desired state are ready.
See [Health-Check](OPERATIONS.md#health-check) for execution and result handling.

**GitOps webhook configuration.**

Webhook eligibility is fixed per workflow in `lifecycle.yml`:

| Workflow | `webhook_enabled` | Effect |
| --- | --- | --- |
| Deploy | `true` | Eligible for the optional GitOps receiver; a provider must also be configured |
| Add-Stretch | `false` | Launched through its addition survey and approval workflow; no receiver |

The default `aap_evpn_webhook_service: ''` keeps all receivers disabled even though
Deploy is eligible. Raw Job Templates never have a direct mutation webhook.

Set `aap_evpn_webhook_service` to `github` or `gitlab` with `aap_evpn_inventory_mode: scm`
to enable the native Deploy workflow receiver. Other inventory modes keep it
disabled. `aap_evpn_webhook_credential` is an optional provider PAT for status callbacks,
not the generated signing key. Obtain that key privately in AAP; setup prints
only the receiver URL. Register the URL and signing key in the inventory
repository's webhook settings with **push events only**, HTTPS verification and
your protected branch policy. Never register the Add-Stretch or raw Job Template
as a deployment webhook target.

The inventory Project uses its own existing SCM credential; Git credentials are
not injected into execution pods. The native runtime API credential needs source/
Project update and metadata-read permissions as described above. Configure a
separate inventory Project, disable branch overrides and automatic launch-time
updates, and prohibit external/manual syncs while workflows run. The managed sync
job holds the shared execution capacity while it starts and waits for native
Project and Inventory Source updates. The next preflight job therefore receives
a fresh native inventory snapshot. Bootstrap itself does not run these updates.

Enable webhook delivery after the first successful deployment and Health-Check.
Inventory revisions must explicitly select the intended operation; see
[GitOps deployment](OPERATIONS.md#gitops-deployment) for the reviewed inventory
marker, execution flow and stale-request behavior. Set `aap_evpn_webhook_service: ''`
and reapply setup to disable the managed receiver.

## Verify the configured resources

Inspect the configured objects in the AAP UI before launching any gateway job:

| Object | Verify |
| --- | --- |
| Automation Project | Synchronization succeeded at `aap_evpn_project_revision`; all required playbook paths are present, including `ansible/aap/playbooks/sync-inventory.yml` in SCM mode |
| Inventory | Correct organization, host membership, management addresses and saved `stretches`, `bgp` and `tunnel`; required groups are nonempty and disjoint |
| Execution Environment | Correct registered image digest and the runtime checks above pass |
| Deploy Job Template | Fixed Project/inventory/EE/credential/Container Group bindings, required survey, no direct webhook and no ordinary-operator Execute grant |
| Add-Stretch Job Template / Workflow | Same fixed resource bindings; five required addition prompts, fixed additive mode, preflight -> approval -> execution and no direct webhook; no raw operator Execute grant |
| Health-Check Job Template | Correct bindings, no survey and read-only health access for the health team |
| Deploy Workflow | Preflight -> approval -> Deploy success-only graph; SCM adds a sync entry node; survey remains required for UI launches |
| Team access | Operator team launches the mutation workflows, health team executes Health-Check, approvers approve and administrators manage the objects |
| Health schedule | Absent while disabled; intended recurrence and saved inventory when enabled |
| Webhook | Disabled for UI-driven setup unless you intentionally configured a provider and its operating policy |

Reapply setup with unchanged inputs while no managed jobs are active. Confirm
that it updates the same objects rather than creating duplicates.

Continue with the [operations guide](OPERATIONS.md) to deploy the fabric, run
Health-Check and add stretches. Keep schedules and webhook delivery disabled until
the environment is ready for operation.

**Setup troubleshooting.**

| Symptom | What to check |
| --- | --- |
| Missing input assertion | Required private input fields, distinct team references, full expected commit SHAs and the real EE digest |
| Authentication or Gateway URL failure | Same HTTPS origin/token for both clients, token permissions and no `/api/...` suffix in the origin |
| TLS verification failure | Gateway hostname, certificate chain and readable trusted CA bundle; keep verification enabled |
| Project revision or playbook assertion | Successful synchronization, expected revision, disabled branch overrides/launch updates and required paths in that revision |
| Inventory import failure | Absolute local path, valid static YAML/INI, adjacent variable directories and no competing inventory source |
| EE binding assertion | Existing EE name, organization/global visibility and exact digest-pinned Image field |
| Team or role lookup failure | Existing teams in the selected organization, unique names or numeric IDs, native role-definition names and bootstrap account permissions |
| Active managed job blocks setup | Complete/cancel requests and pause schedules and other launchers before reapplying configuration |

For failures after launching jobs, use [operation troubleshooting](OPERATIONS.md#approval-concurrency-and-retries).

## Remove the AAP templates

Use `cleanup.yml` when you want to remove the integration's AAP templates. It uses the
same organization and authentication as setup, but does not require a working Project,
runtime EE or Inventory Writer credential. Keep the administration Collections installed.

Stop new launches, disable webhook delivery and pause schedules first. Complete or cancel
pending/running jobs, including workflows waiting for approval. Cleanup refuses active managed
jobs; this check is not a lock against another user launching a new request.

With `EVPN_AAP_DIR` set as in the setup steps, preview the exact names and deletion changes:
```bash
ansible-playbook -i localhost, "$EVPN_AAP_DIR/cleanup.yml" \
  -e @"/path/to/user_inputs.yml" --check
```
After reviewing the preview, execute the same command without `--check`:
```bash
ansible-playbook -i localhost, "$EVPN_AAP_DIR/cleanup.yml" \
  -e @"/path/to/user_inputs.yml"
```

This removes the two lifecycle Workflow Job Templates, all six operation/internal Job
Templates (including Inventory Sync if present), and schedules attached to those templates.
The name list comes from `vars/lifecycle.yml`, including templates left by a previous inventory
mode. Native AAP handles deletion of the workflow graph and object associations. Names identify
managed objects, so review the preview if other administrators have reused those names.
Review custom workflows that reference these Job Templates before deleting them.

Projects, inventories and their saved desired state, credentials, teams, organizations, EEs
and Container Groups are retained. No gateway operation or infrastructure teardown runs.
Cleanup does not reconstruct direct grants previously removed by configuration. Verify the
remaining Team Access in AAP after removal. Repeating cleanup is safe when the templates are
already absent. Run `configure.yml` again if you want to recreate the integration.
For SCM Add-Stretch after recreation, provide the reviewed `aap_evpn_add_stretch_baseline` in
inventory Git if successful-run evidence is no longer available through the recreated templates.
