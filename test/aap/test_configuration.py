"""Offline AAP resource and survey-adapter contracts with synthetic boundaries.

No test contacts AAP, Kubernetes, or managed gateway hosts.
"""

import json
import os
from pathlib import Path
import subprocess
import tarfile

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
CAC = ROOT / 'ansible/aap'
ROLE = ROOT / 'ansible/roles/evpn_cloud_infra'


def load(path):
    return yaml.safe_load(path.read_text())


@pytest.mark.parametrize('path', [
    CAC / 'requirements.yml', CAC / 'vars/user_inputs.yml', CAC / 'tasks/inventory-local.yml',
    CAC / 'tasks/scm.yml', CAC / 'tasks/execution-context.yml', CAC / 'tasks/workload-peers.yml', CAC / 'playbooks/sync-inventory.yml',
    CAC / 'vars/lifecycle.yml', CAC / 'configure.yml', CAC / 'cleanup.yml', CAC / 'playbooks/deploy.yml',
    CAC / 'playbooks/health-check.yml', CAC / 'playbooks/validate-targets.yml',
    ROOT / 'ansible/meta/execution-environment.yml', ROOT / 'ansible/galaxy.yml',
    ROLE / 'meta/argument_specs.yml',
])
def test_yaml_parses(path):
    assert isinstance(load(path), (dict, list))


@pytest.mark.parametrize('scenario', ['populated', 'empty', 'busy-job', 'busy-workflow', 'missing-org', 'preview'])
def test_cleanup_is_scoped_ordered_and_blocks_active_work(tmp_path, scenario):
    modules = tmp_path / 'collections/ansible_collections/ansible/controller/plugins'
    for module in ['schedule', 'workflow_job_template', 'job_template']:
        for kind in ['action', 'modules']:
            directory = modules / kind
            directory.mkdir(parents=True, exist_ok=True)
            (directory / (module + '.py')).write_text(CAC_ACTION if kind == 'action' else '# recording boundary\n')
    lookup = modules / 'lookup'
    lookup.mkdir()
    (lookup / 'controller_api.py').write_text('''
import json, os
from ansible.plugins.lookup import LookupBase
class LookupModule(LookupBase):
    def run(self, terms, variables=None, **kwargs):
        resource = terms[0]
        case = os.environ['CLEANUP_CASE']
        if resource == 'organizations':
            return [] if case == 'missing-org' else [{'id': 1}]
        if resource in ['workflow_job_templates', 'job_templates']:
            params = kwargs['query_params']
            assert params['organization'] == 1
            rows = json.loads(os.environ['CLEANUP_TEMPLATES'])
            return [] if case == 'empty' else [row for row in rows if row['type'] + 's' == resource and
                row['organization'] == params['organization'] and row['name'] in params['name__in'].split(',')]
        if resource.endswith(('/workflow_jobs/', '/jobs/')):
            assert kwargs['query_params']['status__in'] == 'new,pending,waiting,running'
            busy = (case == 'busy-workflow' and resource.startswith('workflow_job_templates/')) or (
                    case == 'busy-job' and resource.startswith('job_templates/'))
            return [{'id': 900}] if busy else []
        if resource == 'schedules':
            owner = kwargs['query_params']['unified_job_template']
            return [{'id': owner + 100, 'extra_data': {'private': 'SYNTHETIC-CLEANUP-SECRET'}}]
        raise RuntimeError('Unexpected cleanup API boundary')
''')
    definitions = load(CAC / 'vars/lifecycle.yml')
    targets = [{'id': index + 10, 'name': row['name'], 'type': kind, 'organization': 1,
                'webhook_key': 'SYNTHETIC-CLEANUP-SECRET'}
               for index, (kind, row) in enumerate(
                   [('workflow_job_template', row) for row in definitions['aap_evpn_workflows']] +
                   [('job_template', row) for row in definitions['aap_evpn_job_templates']])]
    unrelated = [{'id': 999, 'name': targets[0]['name'], 'type': 'workflow_job_template', 'organization': 2},
                 {'id': 998, 'name': 'Unrelated', 'type': 'job_template', 'organization': 1}]
    log = tmp_path / 'calls.json'
    env = os.environ | {'ANSIBLE_COLLECTIONS_PATH': str(tmp_path / 'collections'),
        'ANSIBLE_HOME': str(tmp_path / 'home'), 'ANSIBLE_LOCAL_TEMP': str(tmp_path / 'local'),
        'ANSIBLE_REMOTE_TEMP': str(tmp_path / 'remote'), 'ANSIBLE_NOCOLOR': '1', 'ANSIBLE_LOG_PATH': '/dev/null',
        'AAP_HOSTNAME': 'https://gateway.example.invalid', 'CONTROLLER_HOST': 'https://gateway.example.invalid',
        'AAP_TOKEN': 'synthetic-test-token', 'CONTROLLER_OAUTH_TOKEN': 'synthetic-test-token',
        'AAP_VALIDATE_CERTS': 'true', 'CONTROLLER_VERIFY_SSL': 'true', 'CAC_TEST_SCENARIO': 'cleanup',
        'CAC_TEST_LOG': str(log), 'CLEANUP_CASE': scenario, 'CLEANUP_TEMPLATES': json.dumps(targets + unrelated)}
    command = ['ansible-playbook', '-i', 'localhost,', str(CAC / 'cleanup.yml'), '-e', 'aap_evpn_organization=test']
    if scenario == 'preview':
        command.append('--check')
    result = subprocess.run(command, cwd=ROOT, env=env, capture_output=True, text=True, timeout=30)
    assert 'SYNTHETIC-CLEANUP-SECRET' not in result.stdout + result.stderr
    assert 'synthetic-test-token' not in result.stdout + result.stderr
    calls = json.loads(log.read_text()) if log.exists() else []
    if scenario in ['busy-job', 'busy-workflow', 'missing-org']:
        assert result.returncode != 0
        assert not calls
        return
    assert_success(result)
    if scenario == 'empty':
        assert not calls
        return
    # Native modules own actual deletion/check-mode behavior; test the real task
    # flow's scope and ordering without an AAP server or destructive requests.
    assert [row['module'] for row in calls] == ['ansible.controller.schedule'] * len(targets) + [
        'ansible.controller.workflow_job_template'] * 2 + ['ansible.controller.job_template'] * 6
    assert all(row['args']['state'] == 'absent' for row in calls)
    assert {row['args']['name'] for row in calls[:len(targets)]} == {str(row['id'] + 100) for row in targets}
    assert {row['args']['name'] for row in calls[len(targets):]} == {str(row['id']) for row in targets}
    assert all(row['args']['organization'] == '1' for row in calls[len(targets):])


def test_three_operations_reuse_the_two_existing_canonical_playbooks():
    jobs = load(CAC / 'vars/lifecycle.yml')['aap_evpn_job_templates']
    assert {job['operation'] for job in jobs} == {'deploy', 'add-stretch', 'health-check'}
    assert {job['playbook'] for job in jobs} == {
        'ansible/aap/playbooks/deploy.yml', 'ansible/aap/playbooks/health-check.yml',
        'ansible/aap/playbooks/sync-inventory.yml'}
    for job in jobs:
        assert (ROOT / job['playbook']).is_file()
        assert job['ask_limit_on_launch'] is False
        assert job['survey_enabled'] is (job['operation'] != 'health-check' and not job.get('api_only', False))
        assert ('survey_spec' in job) is job['survey_enabled']
        assert job['webhook_service'] == ''


def test_created_resource_names_are_not_consumer_inputs():
    inputs = load(CAC / 'vars/user_inputs.yml')
    assert not any(name in inputs for name in [
        'aap_evpn_deploy_template_name', 'aap_evpn_health_template_name', 'aap_evpn_day1_workflow_name',
        'aap_evpn_day2_workflow_name', 'aap_evpn_health_schedule_name', 'aap_evpn_deploy_survey_name',
        'aap_evpn_day1_approval_name', 'aap_evpn_day2_approval_name',
    ])
    assert 'aap_evpn_deploy_defaults' not in inputs
    survey = load(CAC / 'vars/lifecycle.yml')['aap_evpn_deploy_survey']
    assert all(q['required'] and 'default' not in q for q in survey['spec'])
    assert 'aap_evpn_survey_mtu_mode' not in {q['variable'] for q in survey['spec']}
    assert {item['name'] for item in load(CAC / 'vars/lifecycle.yml')['aap_evpn_job_templates']} == {
        'EVPN Gateway - Deploy', 'EVPN Gateway - Deploy Preflight', 'EVPN Gateway - Inventory Sync',
        'EVPN Gateway - Add-Stretch', 'EVPN Gateway - Add-Stretch Preflight', 'EVPN Gateway - Health-Check'}


def test_workflow_graphs_are_success_only_and_approval_gated():
    data = load(CAC / 'vars/lifecycle.yml')
    jobs = {job['name'] for job in data['aap_evpn_job_templates']}
    assert len(data['aap_evpn_workflows']) == 2
    for workflow, operation in zip(data['aap_evpn_workflows'], ['deploy', 'add-stretch']):
        nodes = {node['identifier']: node for node in workflow['nodes']}
        assert set(nodes) == {'sync', 'approval', operation, 'preflight'}
        assert {name: node.get('success_nodes', []) for name, node in nodes.items()} == {
            'sync': ['preflight'], 'preflight': ['approval'], 'approval': [operation], operation: [],
        }
        assert workflow['webhook_enabled'] is (operation == 'deploy')
        for node in nodes.values():
            assert ('approval_node' in node) != ('unified_job_template' in node)
            assert not node.get('failure_nodes') and not node.get('always_nodes')
            if 'unified_job_template' in node:
                assert node['unified_job_template'] in jobs
            for edge in ['success_nodes', 'failure_nodes', 'always_nodes']:
                assert set(node.get(edge, [])) <= nodes.keys()


def test_rbac_uses_native_controller_content_types():
    data = load(CAC / 'vars/lifecycle.yml')
    for grant in data['aap_evpn_rbac'] + data['aap_evpn_rbac_absent']:
        for target in grant['assignment_objects']:
            assert target['type'] in {'awx.jobtemplate', 'awx.workflowjobtemplate'}
            assert target['organization'] == '{{ aap_evpn_organization }}'


@pytest.mark.parametrize('operation,preflight,flag,owner', [
    ('deploy', False, None, None), ('deploy', True, None, None),
    ('add-stretch', False, None, None), ('add-stretch', True, None, None),
    ('deploy', False, 'evpn_validate_only', 'all'),
    ('deploy', False, 'evpn_add_stretch', 'all'),
    ('add-stretch', False, 'evpn_validate_only', 'all'),
    ('deploy', False, 'evpn_validate_only', 'appliance'),
    ('deploy', False, 'evpn_add_stretch', 'appliance'),
    ('add-stretch', False, 'evpn_validate_only', 'relay'),
    ('deploy', True, 'evpn_preflight_complete', 'all'),
    ('add-stretch', True, 'evpn_preflight_complete', 'appliance'),
])
def test_native_job_mode_rejects_inventory_control_flags(tmp_path, operation, preflight, flag, owner):
    guard = next(task for task in load(CAC / 'tasks/execution-context.yml')
                 if task['name'] == 'Reject inventory overrides of the configured execution mode')
    job_vars = {'evpn_add_stretch': True} if operation == 'add-stretch' else {}
    if preflight:
        job_vars['evpn_validate_only'] = True
    job_vars['test_secret'] = 'SYNTHETIC-JOB-SECRET'
    inputs = tmp_path / 'inputs.json'
    inputs.write_text(json.dumps(job_vars))
    data = {'all': {'vars': {}, 'children': {
        'cloud_infra': {'hosts': {'relay': {}}},
        'onprem_appliances': {'hosts': {'appliance': {}}},
    }}}
    if flag:
        if owner == 'all':
            data['all']['vars'][flag] = True
        else:
            group = 'cloud_infra' if owner == 'relay' else 'onprem_appliances'
            data['all']['children'][group]['hosts'][owner][flag] = True
    inventory = tmp_path / 'hosts.yml'
    inventory.write_text(yaml.safe_dump(data))
    marker = tmp_path / 'after-guard'
    play = tmp_path / 'guard.yml'
    play.write_text(yaml.safe_dump([{
        'hosts': 'localhost', 'connection': 'local', 'gather_facts': False,
        'vars': {'_aap_evpn_job': {'extra_vars': json.dumps(job_vars)}},
        'tasks': [guard, {'ansible.builtin.copy': {
            'dest': str(marker), 'content': 'guard passed', 'mode': '0600'}}],
    }]))
    env = os.environ | {'ANSIBLE_HOME': str(tmp_path / 'home'), 'ANSIBLE_LOCAL_TEMP': str(tmp_path / 'tmp'),
                        'ANSIBLE_REMOTE_TEMP': str(tmp_path / 'remote'), 'ANSIBLE_LOG_PATH': '/dev/null'}
    result = subprocess.run(['ansible-playbook', '-i', str(inventory), str(play), '-e', '@' + str(inputs)],
                            cwd=tmp_path, env=env, capture_output=True, text=True, timeout=25)
    assert 'SYNTHETIC-JOB-SECRET' not in result.stdout + result.stderr
    if flag:
        assert result.returncode != 0
        assert not marker.exists()
    else:
        assert_success(result)
        assert marker.exists()


def requirement_lines(path):
    return {line.strip() for line in path.read_text().splitlines()
            if line.strip() and not line.lstrip().startswith('#')}


def test_runtime_metadata_keeps_administration_and_test_dependencies_separate():
    collection = ROOT / 'ansible'
    # Consumers use the Collection's canonical metadata with their own EE build
    # process; CaC ships neither a second dependency list nor a runtime image.
    metadata = load(collection / 'meta/execution-environment.yml')
    python = requirement_lines(collection / metadata['dependencies']['python'])
    assert {'boto3', 'botocore', 'netaddr>=0.10.1'} <= python
    assert 'wireguard-tools [platform:rpm]' in requirement_lines(collection / metadata['dependencies']['system'])
    galaxy = load(collection / 'galaxy.yml')
    assert {'ansible.utils', 'kubernetes.core'} <= galaxy['dependencies'].keys()
    assert not {'ansible.platform', 'ansible.controller', 'network.evpn_gateway_test'} & galaxy['dependencies'].keys()
    assert 'extensions' in galaxy['build_ignore']


def test_built_and_installed_collection_contains_the_aap_administration_layer(tmp_path):
    """Exercise publication packaging, not merely source-tree path existence."""
    env = os.environ | {
        'ANSIBLE_HOME': str(tmp_path / 'home'),
        'ANSIBLE_LOCAL_TEMP': str(tmp_path / 'ansible-tmp'),
        'ANSIBLE_LOG_PATH': '/dev/null',
    }
    built = subprocess.run([
        'ansible-galaxy', 'collection', 'build', str(ROOT / 'ansible'),
        '--output-path', str(tmp_path),
    ], env=env, capture_output=True, text=True)
    assert built.returncode == 0, built.stdout + built.stderr
    artifact, = tmp_path.glob('network-evpn_gateway-*.tar.gz')
    checked = subprocess.run([
        'bash', str(ROOT / 'ansible/tools/check-collection-tarball.sh'), str(artifact),
    ], capture_output=True, text=True)
    assert checked.returncode == 0, checked.stdout + checked.stderr
    with tarfile.open(artifact) as archive:
        names = set(archive.getnames())
    required = {str(path.relative_to(ROOT / 'ansible'))
                for path in CAC.rglob('*') if path.is_file()}
    assert required <= names
    assert not any(name.split('/')[0] in {'extensions', 'inventory', '.wg-keys', 'ansible.cfg', 'tools'}
                   for name in names)
    installed = subprocess.run([
        'ansible-galaxy', 'collection', 'install', str(artifact), '--no-deps',
        '-p', str(tmp_path / 'collections'),
    ], env=env, capture_output=True, text=True)
    assert installed.returncode == 0, installed.stdout + installed.stderr
    collection = tmp_path / 'collections/ansible_collections/network/evpn_gateway'
    for relative in required:
        assert (collection / relative).read_bytes() == (ROOT / 'ansible' / relative).read_bytes()
    for name in ['configure.yml', 'cleanup.yml']:
        entrypoint = collection / 'aap' / name
        for play in load(entrypoint):
            for variables in play.get('vars_files', []):
                assert (entrypoint.parent / variables).is_file()
    for adapter in (collection / 'aap/playbooks').glob('*.yml'):
        for play in load(adapter):
            imported = play.get('ansible.builtin.import_playbook')
            if imported:
                assert (adapter.parent / imported).resolve().is_file()


def assert_success(result):
    assert result.returncode == 0, result.stdout + result.stderr


CAC_ACTION = '''
import json, os
from pathlib import Path
from ansible.plugins.action import ActionBase
class ActionModule(ActionBase):
    def run(self, tmp=None, task_vars=None):
        if os.environ['CAC_TEST_SCENARIO'] == 'multi-organization':
            if self._task.action in ['ansible.controller.job_template', 'ansible.controller.workflow_job_template']:
                assert str(self._task.args['inventory']).isdigit(), 'Inventory binding must use its resolved ID'
            if self._task.action == 'ansible.controller.job_template':
                assert all(str(value).isdigit() for value in self._task.args['credentials']), 'Credential bindings must use resolved IDs'
        if self._task.action == 'ansible.controller.workflow_job_template_node' and 'approval_node' in self._task.args:
            # The installed Controller module forwards associations to the
            # approval template too; even empty edge lists cause invalid API GETs.
            associations = {'success_nodes', 'failure_nodes', 'always_nodes', 'credentials', 'instance_groups', 'labels'}
            if associations & self._task.args.keys():
                return {'failed': True, 'msg': 'Approval creation must not receive association parameters'}
        path = Path(os.environ['CAC_TEST_LOG'])
        entries = json.loads(path.read_text()) if path.exists() else []
        entries.append({'module': self._task.action, 'args': self._task.args, 'id': len(entries) + 1})
        path.write_text(json.dumps(entries))
        return {'changed': False, 'id': entries[-1]['id']}
'''

CAC_LOOKUP = '''
import json, os
from pathlib import Path
from ansible.plugins.lookup import LookupBase
class LookupModule(LookupBase):
    def run(self, terms, variables=None, **kwargs):
        resource = terms[0]
        if resource == 'credentials':
            assert kwargs['query_params']['organization'] == 1
            name = kwargs['query_params']['name']
            if name == 'test_webhook_credential':
                scenario = os.environ['CAC_TEST_SCENARIO']
                if scenario == 'webhook-disabled': raise RuntimeError('Disabled webhook credentials must not be resolved')
                if scenario == 'webhook-missing': return []
                rows = [{'id': 35, 'organization': 1}, {'id': 36, 'organization': 2}]
                if scenario == 'webhook-foreign': rows = rows[1:]
                if scenario == 'webhook-duplicate': rows.append({'id': 37, 'organization': 1})
                return [row for row in rows if row['organization'] == kwargs['query_params']['organization']]
            return [{'id': 32 if name == 'EVPN Gateway - Inventory Writer' else 34, 'credential_type': 33}]
        if resource == 'credential_types/33/': return [{'name': 'Red Hat Ansible Automation Platform'}]
        if resource == 'inventories/5/hosts/' and os.environ['CAC_TEST_SCENARIO'] == 'local-host-removed':
            return [{'name': 'retired-relay'}]
        if resource == 'inventories/5/groups/' and os.environ['CAC_TEST_SCENARIO'] in {'local-member-moved', 'local-child-removed', 'local-same-members'}:
            return [{'id': 55, 'name': 'cloud_infra'}]
        if resource == 'groups/55/hosts/':
            if os.environ['CAC_TEST_SCENARIO'] == 'local-same-members': return [{'name': 'infra-router'}]
            return [{'name': 'retired-relay'}] if os.environ['CAC_TEST_SCENARIO'] == 'local-member-moved' else []
        if resource == 'groups/55/children/':
            return [] if os.environ['CAC_TEST_SCENARIO'] == 'local-same-members' else [{'name': 'retired-group'}]
        if resource.endswith(('/hosts/', '/groups/')): return []
        if resource == 'organizations': return [{'id': 1}]
        if resource == 'instance_groups': return [{'id': 2, 'is_container_group': True, 'max_concurrent_jobs': 1}]
        if resource == 'execution_environments':
            scenario = os.environ['CAC_TEST_SCENARIO']
            if scenario == 'ee-missing': return []
            organization = None if scenario == 'ee-global' else (2 if scenario == 'ee-wrong-organization' else 1)
            digest = ('d' if scenario == 'ee-image-mismatch' else 'c') * 64
            found = [{'id': 3, 'organization': organization, 'image': 'registry.example.invalid/ee@sha256:' + digest}]
            if scenario == 'multi-organization':
                found += [{'id': 99, 'organization': 2, 'image': 'registry.example.invalid/other@sha256:' + 'd'*64}]
            return found
        if resource == 'projects':
            return [{'id': 4, 'scm_branch': os.environ['CAC_TEST_AUTOMATION_REF'],
                     'scm_revision': os.environ['CAC_TEST_AUTOMATION_REVISION'],
                     'scm_update_on_launch': os.environ['CAC_TEST_AUTO_UPDATE'] == 'automation',
                     'status': 'successful', 'allow_override': False}]
        if resource == 'inventories':
            assert kwargs['query_params']['organization'] == 1
            scenario = os.environ['CAC_TEST_SCENARIO']
            if scenario == 'local-new': return []
            variables = {'stretches': [{'vlan': 100, 'name': 'example'}, {'vlan': 300, 'name': 'workflow-added'}]} if scenario == 'local-owned' else {}
            return [{'id': 5, 'variables': json.dumps(variables)}]
        if resource.endswith('/playbooks/'):
            return [['ansible/playbooks/deploy.yml', 'ansible/playbooks/health_check.yml',
                     'ansible/playbooks/validate_inputs.yml',
                     'ansible/aap/playbooks/deploy.yml',
                     'ansible/aap/playbooks/health-check.yml',
                     'ansible/aap/playbooks/validate-targets.yml', 'ansible/aap/playbooks/sync-inventory.yml']]
        if resource == 'inventory_sources':
            if os.environ['CAC_TEST_SCENARIO'].startswith('local-'):
                return [{'id': 6}] if os.environ['CAC_TEST_SCENARIO'] == 'local-competing-source' else []
            if os.environ['CAC_TEST_SCENARIO'] == 'existing':
                raise RuntimeError('Existing mode must not resolve SCM sources')
            return [{'id': 6, 'source': 'scm', 'source_project': 7, 'update_on_launch': False,
                     'overwrite': True, 'overwrite_vars': True}]
        if resource == 'projects/7/':
            return [{'scm_branch': os.environ['CAC_TEST_INVENTORY_REF'],
                     'scm_revision': os.environ['CAC_TEST_INVENTORY_REVISION'],
                     'scm_update_on_launch': os.environ['CAC_TEST_AUTO_UPDATE'] == 'inventory',
                     'status': 'successful', 'scm_url': 'https://git.example.invalid/team/inventory.git',
                     'allow_override': False}]
        if resource == 'inventory_updates': return [{'status': 'successful', 'scm_revision': 'b'*40}]
        if resource == 'workflow_job_templates':
            name = kwargs['query_params']['name']
            scenario = os.environ['CAC_TEST_SCENARIO']
            if (scenario in {'busy-approval', 'busy-queue'} and name == 'EVPN Gateway - Deploy Workflow') or (
                scenario == 'legacy-migration' and name.startswith('Prod Workflow - ')) or (
                scenario == 'busy-add-workflow' and name == 'EVPN Gateway - Add-Stretch Workflow'):
                return [{'id': 900, 'name': name, 'webhook_key': 'SYNTHETIC-KEY-MUST-NOT-APPEAR'}]
            return []
        if resource.endswith('/workflow_jobs/'):
            assert kwargs['query_params']['status__in'] == 'new,pending,waiting,running'
            scenario = os.environ['CAC_TEST_SCENARIO']
            if scenario in {'busy-approval', 'busy-queue', 'busy-add-workflow'}:
                return [{'status': 'running' if scenario == 'busy-approval' else 'pending'}]
            return []
        if resource == 'job_templates':
            expected = {'busy-raw': 'EVPN Gateway - Deploy', 'busy-health': 'EVPN Gateway - Health-Check', 'busy-add-job': 'EVPN Gateway - Add-Stretch'}.get(os.environ['CAC_TEST_SCENARIO'])
            return [{'id': 901, 'name': expected}] if expected == kwargs['query_params']['name'] else []
        if resource.endswith('/jobs/'):
            assert kwargs['query_params']['status__in'] == 'new,pending,waiting,running'
            return [{'status': 'running'}] if os.environ['CAC_TEST_SCENARIO'] in {'busy-raw', 'busy-health', 'busy-add-job'} else []
        if resource.endswith('/workflow_nodes/'):
            if os.environ['CAC_TEST_SCENARIO'] == 'approval-repointed':
                return [{'identifier': 'approval', 'summary_fields': {'unified_job_template': {'unified_job_type': 'job'}}}]
            if os.environ['CAC_TEST_SCENARIO'] == 'approval-unbound':
                return [{'identifier': 'approval', 'summary_fields': {}}]
            if os.environ['CAC_TEST_SCENARIO'] == 'approval-valid':
                return [{'identifier': 'approval', 'summary_fields': {'unified_job_template': {'unified_job_type': 'workflow_approval'}}}]
            return []
        if resource.startswith('workflow_job_templates/'):
            identifier = int(resource.split('/')[1])
            item = next(x for x in json.loads(Path(os.environ['CAC_TEST_LOG']).read_text()) if x['id'] == identifier)
            return [{'id': identifier, 'name': item['args']['name'], 'webhook_service': item['args'].get('webhook_service', ''),
                     'webhook_key': 'SYNTHETIC-KEY-MUST-NOT-APPEAR',
                     'related': {'webhook_receiver': '/api/controller/v2/workflow_job_templates/' + str(identifier) + '/github/'}}]
        raise RuntimeError('Unexpected API boundary: ' + resource)
'''


@pytest.mark.parametrize('scenario', [
    'main', 'pinned', 'fixed-names', 'schedule-interval', 'schedule-disabled', 'schedule-invalid',
    'team-collision', 'team-missing', 'ee-global', 'ee-missing', 'ee-image-mismatch', 'ee-wrong-organization',
    'legacy-migration', 'busy-approval', 'busy-queue', 'busy-raw', 'busy-health', 'busy-add-workflow', 'busy-add-job',
    'automation-moved', 'inventory-moved', 'approval-repointed', 'approval-unbound', 'approval-valid', 'multi-organization',
    'automation-auto-update', 'inventory-auto-update',
    'existing', 'local-yaml', 'local-ini', 'local-ini-noextension', 'local-new', 'local-owned', 'local-malformed',
    'local-empty', 'local-missing-file', 'local-competing-source',
    'local-host-removed', 'local-member-moved', 'local-child-removed', 'local-same-members',
    'gateway-team-missing', 'gateway-team-duplicate',
    'gateway-team-ids', 'gateway-team-mixed', 'gateway-team-alias', 'gateway-team-foreign-id', 'gateway-team-unknown-id',
    'numeric-resource-names', 'webhook-credential', 'webhook-missing', 'webhook-foreign', 'webhook-duplicate', 'webhook-disabled',
])
def test_cac_renders_native_resources_without_leaking_webhook_keys(tmp_path, scenario):
    collections = tmp_path / 'collections'
    for collection, modules in {
        'controller': ['job_template', 'workflow_job_template', 'workflow_job_template_node', 'schedule',
                       'inventory', 'host', 'group'],
        'platform': ['organization', 'role_team_assignment'],
    }.items():
        for kind in ['action', 'modules']:
            directory = collections / ('ansible_collections/ansible/' + collection + '/plugins/' + kind)
            directory.mkdir(parents=True)
            for module in modules:
                (directory / (module + '.py')).write_text(CAC_ACTION if kind == 'action' else '# recording boundary\n')
    lookup = collections / 'ansible_collections/ansible/controller/plugins/lookup'
    lookup.mkdir()
    (lookup / 'controller_api.py').write_text(CAC_LOOKUP)
    gateway_lookup = collections / 'ansible_collections/ansible/platform/plugins/lookup'
    gateway_lookup.mkdir()
    (gateway_lookup / 'gateway_api.py').write_text('''
import os
from ansible.plugins.lookup import LookupBase
class LookupModule(LookupBase):
    def run(self, terms, variables=None, **kwargs):
        if terms[0] == 'organizations': return [{'id': 101}]
        assert terms[0] == 'teams'
        assert kwargs['query_params']['organization'] == 101
        if os.environ['CAC_TEST_SCENARIO'] == 'gateway-team-missing': return []
        if os.environ['CAC_TEST_SCENARIO'] == 'gateway-team-duplicate': return [{'id': 10}, {'id': 99}]
        names = ['test_operators_team', 'test_healthcheck_team', 'test_approvers_team', 'test_admins_team']
        teams = [{'id': 10 + i, 'name': name, 'organization': 101} for i, name in enumerate(names)]
        teams += [{'id': 90, 'name': names[0], 'organization': 202},
                  {'id': 91, 'name': '10', 'organization': 101}]
        params = kwargs['query_params']
        return [team for team in teams if team['organization'] == params['organization'] and
                (str(team['id']) == str(params['id']) if 'id' in params else team['name'] == params['name'])]
''')
    config = load(CAC / 'vars/user_inputs.yml')
    for name in ['organization', 'project', 'inventory', 'inventory_source', 'execution_environment',
                 'instance_group', 'machine_credential', 'operators_team', 'healthcheck_team', 'approvers_team', 'admins_team']:
        config['aap_evpn_' + name] = 'test_' + name
    config.update(aap_evpn_project_revision='a'*40, aap_evpn_inventory_revision='b'*40,
                  aap_evpn_execution_environment_image='registry.example.invalid/ee@sha256:' + 'c'*64,
                  aap_evpn_webhook_service='github',
                  aap_evpn_inventory_mode='scm')
    if scenario == 'numeric-resource-names':
        config.update(aap_evpn_project='42', aap_evpn_instance_group='43')
    if scenario.startswith('webhook-') or scenario == 'multi-organization':
        config['aap_evpn_webhook_credential'] = 'test_webhook_credential'
        if scenario == 'webhook-disabled':
            config['aap_evpn_webhook_service'] = ''
    if scenario == 'team-collision':
        config['aap_evpn_healthcheck_team'] = config['aap_evpn_operators_team']
    elif scenario == 'team-missing':
        config['aap_evpn_healthcheck_team'] = ''
    elif scenario == 'gateway-team-ids':
        for index, name in enumerate(['operators', 'healthcheck', 'approvers', 'admins']):
            config['aap_evpn_' + name + '_team'] = str(10 + index)
    elif scenario == 'gateway-team-mixed':
        config['aap_evpn_healthcheck_team'] = '11'
        config['aap_evpn_admins_team'] = '13'
    elif scenario == 'gateway-team-alias':
        config['aap_evpn_healthcheck_team'] = '10'
    elif scenario == 'gateway-team-foreign-id':
        config['aap_evpn_operators_team'] = '90'
    elif scenario == 'gateway-team-unknown-id':
        config['aap_evpn_operators_team'] = '999'
    if scenario == 'fixed-names':
        # Obsolete inputs cannot prefill the UI or create hidden fallback values.
        config['aap_evpn_deploy_defaults'] = {'obsolete': 'must not become a launch value'}
        for name in ['deploy_template', 'health_template', 'day1_workflow', 'day2_workflow',
                     'health_schedule', 'deploy_survey', 'day1_approval', 'day2_approval']:
            config['aap_evpn_' + name + '_name'] = 'Custom ' + name
        config['aap_evpn_healthcheck_rrule'] = 'DTSTART:20300101T000000Z RRULE:FREQ=HOURLY;INTERVAL=1'
    if scenario == 'schedule-interval':
        config['aap_evpn_healthcheck_interval_minutes'] = 15
    elif scenario == 'schedule-disabled':
        config['aap_evpn_healthcheck_rrule'] = ''
    elif scenario == 'schedule-invalid':
        config['aap_evpn_healthcheck_interval_minutes'] = 0
    if scenario == 'existing':
        config.update(aap_evpn_inventory_mode='existing', aap_evpn_inventory_source='', aap_evpn_inventory_revision='')
    if scenario.startswith('local-'):
        inventory_dir = tmp_path / 'private-inventory'
        inventory_dir.mkdir()
        filename = 'hosts' if scenario == 'local-ini-noextension' else ('hosts.ini' if scenario == 'local-ini' else 'hosts.yml')
        inventory_file = inventory_dir / filename
        if scenario in {'local-ini', 'local-ini-noextension'}:
            inventory_file.write_text('''orphan
[fabric:children]
cloud_infra
onprem_appliances
[cloud_infra]
infra-router ansible_host=192.0.2.10
bare-host
[onprem_appliances]
appliance-a ansible_host=192.0.2.20
''')
        else:
            inventory_file.write_text(yaml.safe_dump({'all': {'hosts': {'orphan': {}}, 'children': {
                'fabric': {'children': {
                    'cloud_infra': {'hosts': {'infra-router': {'ansible_host': '192.0.2.10'}, 'bare-host': {}}},
                    'onprem_appliances': {'hosts': {'appliance-a': {'ansible_host': '192.0.2.20'}}},
                }}}}}))
        group_vars = inventory_dir / 'group_vars'
        (group_vars / 'cloud_infra').mkdir(parents=True)
        (group_vars / 'all.yml').write_text(yaml.safe_dump({'shared_setting': 'all-level',
            'bgp': {'infra_asn': 65100}, 'stretches': [{'vlan': 100, 'name': 'example'}]}))
        (group_vars / 'fabric.yml').write_text('fabric_setting: parent\nansible_group_priority: 20\n')
        (group_vars / 'cloud_infra/10-base.yml').write_text('group_setting: base\n')
        (group_vars / 'cloud_infra/20-override.yml').write_text('group_setting: override\n')
        (group_vars / 'ungrouped.yml').write_text('ungrouped_setting: orphan-only\n')
        host_vars = inventory_dir / 'host_vars'
        host_vars.mkdir()
        (host_vars / 'infra-router.yml').write_text(yaml.safe_dump({
            'private_ip': '192.0.2.10', 'group_setting': 'host-override', 'literal': '{{ inventory_hostname }}'}))
        if scenario == 'local-malformed':
            inventory_file.write_text('all: [broken\n')
        if scenario == 'local-empty':
            inventory_file.write_text('all: {}\n')
        if scenario == 'local-missing-file':
            inventory_file.unlink()
        config.update(aap_evpn_inventory_mode='local_file', aap_evpn_inventory_file=str(inventory_file),
                      aap_evpn_inventory_source='', aap_evpn_inventory_revision='')
    source = tmp_path / 'config.json'
    source.write_text(json.dumps(config))
    log = tmp_path / 'calls.json'
    env = os.environ | {'ANSIBLE_COLLECTIONS_PATH': str(collections),
        'ANSIBLE_HOME': str(tmp_path / 'home'), 'ANSIBLE_LOCAL_TEMP': str(tmp_path / 'ansible-tmp'),
        'ANSIBLE_REMOTE_TEMP': str(tmp_path / 'module-tmp'),
        'CAC_TEST_LOG': str(log), 'AAP_HOSTNAME': 'https://gateway.example.invalid',
        'CONTROLLER_HOST': 'https://gateway.example.invalid', 'AAP_TOKEN': 'synthetic-test-token',
        'CONTROLLER_OAUTH_TOKEN': 'synthetic-test-token', 'AAP_VALIDATE_CERTS': 'true',
        'CONTROLLER_VERIFY_SSL': 'true', 'ANSIBLE_NOCOLOR': '1',
        'CAC_TEST_AUTOMATION_REF': 'a'*40 if scenario == 'pinned' else 'main',
        'CAC_TEST_INVENTORY_REF': 'b'*40 if scenario == 'pinned' else 'main',
        'CAC_TEST_AUTOMATION_REVISION': 'd'*40 if scenario == 'automation-moved' else 'a'*40,
        'CAC_TEST_INVENTORY_REVISION': 'e'*40 if scenario == 'inventory-moved' else 'b'*40,
        'CAC_TEST_AUTO_UPDATE': scenario.removesuffix('-auto-update') if scenario.endswith('-auto-update') else ''}
    env['CAC_TEST_SCENARIO'] = scenario
    env.pop('ANSIBLE_LOG_PATH', None)
    result = subprocess.run(['ansible-playbook', '-i', 'localhost,', str(CAC / 'configure.yml'),
                             '-e', '@' + str(source)], env=env, cwd=ROOT,
                            capture_output=True, text=True, timeout=60)
    assert 'SYNTHETIC-KEY-MUST-NOT-APPEAR' not in result.stdout + result.stderr
    assert 'synthetic-test-token' not in result.stdout + result.stderr
    calls = json.loads(log.read_text()) if log.exists() else []
    successful = {'main', 'pinned', 'ee-global', 'fixed-names', 'schedule-interval', 'schedule-disabled', 'legacy-migration', 'existing', 'local-yaml', 'local-ini', 'local-ini-noextension', 'local-new', 'local-owned', 'multi-organization', 'approval-valid', 'local-same-members'}
    successful.update({'gateway-team-ids', 'gateway-team-mixed'})
    successful.update({'numeric-resource-names', 'webhook-credential', 'webhook-disabled'})
    if scenario in {'approval-repointed', 'approval-unbound'}:
        assert result.returncode != 0
        assert 'restore native approval nodes' in result.stdout
        assert not any(call['module'] == 'ansible.controller.workflow_job_template_node' for call in calls)
        return
    if scenario not in successful:
        assert result.returncode != 0
        assert not any(call['module'].startswith('ansible.controller.') for call in calls)
        if scenario.startswith('busy-'):
            assert 'Complete or cancel pending/running EVPN jobs and workflows' in result.stdout
        elif scenario == 'schedule-invalid':
            assert 'Set a positive integer health-check interval' in result.stdout
            assert not calls
        elif scenario.startswith('ee-'):
            assert 'BYOI requires a unique organization' in result.stdout
        elif scenario in {'webhook-missing', 'webhook-foreign', 'webhook-duplicate'}:
            assert 'Supply unique machine and optional cloud/webhook credentials' in result.stdout
            assert not any(call['module'] == 'ansible.platform.role_team_assignment' for call in calls)
        elif scenario in {'team-collision', 'team-missing'}:
            assert not calls
        elif scenario == 'gateway-team-alias':
            assert 'four distinct Gateway teams' in result.stdout
            assert not any(call['module'] == 'ansible.platform.role_team_assignment' for call in calls)
        elif scenario in {'gateway-team-missing', 'gateway-team-duplicate', 'gateway-team-foreign-id', 'gateway-team-unknown-id'}:
            assert 'Resolve unique Gateway teams' in result.stdout and 'censored' in result.stdout
            assert not any(call['module'] == 'ansible.platform.role_team_assignment' for call in calls)
        elif not scenario.startswith('local-'):
            expected = ('Synchronize the BYOI automation Project' if scenario.startswith('automation-')
                        else 'Synchronize the BYOI inventory')
            assert expected in result.stdout
        return
    assert_success(result)
    # Platform action plugins read task args rather than module env fallbacks.
    # Exercise actual Ansible module_defaults expansion for both native modules.
    platform_calls = [x for x in calls if x['module'].startswith('ansible.platform.')]
    assert {x['module'] for x in platform_calls} == {
        'ansible.platform.organization', 'ansible.platform.role_team_assignment'}
    for call in platform_calls:
        assert call['args']['aap_hostname'] == env['AAP_HOSTNAME']
        assert call['args']['aap_token'] == env['AAP_TOKEN']
        assert call['args']['aap_validate_certs'] is True
    tasks = load(CAC / 'configure.yml')[0]['tasks']
    assert all(task.get('no_log') is True for task in tasks
               if any(name in task for name in {
                   'ansible.platform.organization', 'ansible.platform.role_team_assignment'}))
    inventory_calls = [x['args'] for x in calls if x['module'] == 'ansible.controller.inventory']
    if scenario.startswith('local-'):
        assert len(inventory_calls) == 1
        assert inventory_calls[0]['name'] == 'EVPN Gateway - Inventory'
        expected_stretches = [{'vlan': 100, 'name': 'example'}]
        if scenario == 'local-owned':
            expected_stretches.append({'vlan': 300, 'name': 'workflow-added'})
        assert inventory_calls[0]['variables'] == {'shared_setting': 'all-level',
            'bgp': {'infra_asn': 65100}, 'stretches': expected_stretches}
        hosts = {x['args']['name']: x['args'] for x in calls if x['module'] == 'ansible.controller.host'}
        assert set(hosts) == {'infra-router', 'bare-host', 'appliance-a', 'orphan'}
        assert hosts['bare-host']['variables'] == {}
        assert hosts['orphan']['variables'] == {'ungrouped_setting': 'orphan-only'}
        assert hosts['infra-router']['variables'] == {
            'ansible_host': '192.0.2.10', 'private_ip': '192.0.2.10',
            'group_setting': 'host-override', 'literal': '{{ inventory_hostname }}'}
        groups = [x['args'] for x in calls if x['module'] == 'ansible.controller.group']
        definitions = {x['name']: x for x in groups if 'variables' in x}
        links = {x['name']: x for x in groups if 'children' in x}
        assert set(definitions) == {'fabric', 'cloud_infra', 'onprem_appliances'}
        assert definitions['fabric']['variables'] == {'fabric_setting': 'parent', 'ansible_group_priority': 20}
        assert definitions['cloud_infra']['variables'] == {'group_setting': 'override'}
        assert set(definitions['cloud_infra']['hosts']) == {'infra-router', 'bare-host'}
        assert all(x['preserve_existing_hosts'] for x in definitions.values())
        assert set(links['fabric']['children']) == {'cloud_infra', 'onprem_appliances'}
        assert all(x['preserve_existing_children'] for x in links.values())
        assert all(x['state'] == 'present' for x in [*inventory_calls, *hosts.values(), *groups])
    else:
        assert not inventory_calls
    native = config['aap_evpn_inventory_mode'] != 'scm'
    jobs = [x['args'] for x in calls if x['module'] == 'ansible.controller.job_template' and x['args']['state'] == 'present']
    expected_jobs = {'EVPN Gateway - Deploy', 'EVPN Gateway - Deploy Preflight', 'EVPN Gateway - Health-Check',
                     'EVPN Gateway - Add-Stretch', 'EVPN Gateway - Add-Stretch Preflight'}
    expected_workflows = {'EVPN Gateway - Deploy Workflow', 'EVPN Gateway - Add-Stretch Workflow'}
    if not native:
        expected_jobs.add('EVPN Gateway - Inventory Sync')
    assert {job['name'] for job in jobs} == expected_jobs
    deploy = next(job for job in jobs if job['name'] == 'EVPN Gateway - Deploy')
    health = next(job for job in jobs if job['name'] == 'EVPN Gateway - Health-Check')
    assert deploy['survey_enabled'] and len(deploy['survey_spec']['spec']) == 10
    assert all(q['required'] and 'default' not in q for q in deploy['survey_spec']['spec'])
    assert not health['survey_enabled'] and 'survey_spec' not in health
    assert health['extra_vars'] == {}
    assert deploy['extra_vars']['aap_evpn_governed'] is True
    for job in jobs:
        assert job['project'] == '4'
        assert job['instance_groups'] == ['2']
        assert job['execution_environment'] == '3'
        assert job['prevent_instance_group_fallback'] and job['job_slice_count'] == 1
        assert not job['allow_simultaneous'] and not job['ask_variables_on_launch']
        assert not job['ask_execution_environment_on_launch'] and not job['webhook_service']
        assert job['limit'] == '' and not job['ask_limit_on_launch']
        if 'Add-Stretch' in job['name']:
            assert job['playbook'] == deploy['playbook']
            assert len(job['survey_spec']['spec']) == 5
            assert all(q['required'] and 'default' not in q for q in job['survey_spec']['spec'])
            assert job['extra_vars']['evpn_add_stretch'] is True
            assert job['extra_vars']['aap_evpn_approval_timeout'] == config['aap_evpn_approval_timeout']
            assert job['extra_vars'].get('evpn_validate_only', False) is job['name'].endswith('Preflight')
            assert '32' in job['credentials']
        if job['name'] != 'EVPN Gateway - Health-Check':
            assert '32' in job['credentials']
        else:
            assert '32' not in job['credentials']
    assert not any(call['module'] == 'ansible.controller.execution_environment' for call in calls)
    workflows = [x['args'] for x in calls if x['module'] == 'ansible.controller.workflow_job_template' and x['args']['state'] == 'present']
    assert {wf['name'] for wf in workflows} == expected_workflows
    for wf in workflows:
        assert wf['survey_enabled'] and not wf['ask_variables_on_launch']
        assert not wf['allow_simultaneous'] and not wf['ask_limit_on_launch'] and wf['limit'] == ''
        assert wf['extra_vars'] == {}
        has_webhook = not native and wf['name'] == 'EVPN Gateway - Deploy Workflow' and bool(config['aap_evpn_webhook_service'])
        assert wf.get('webhook_service', '') == (config['aap_evpn_webhook_service'] if has_webhook else '')
        assert wf.get('webhook_credential') == ('35' if has_webhook and config['aap_evpn_webhook_credential'] else None)
    schedule = next(x['args'] for x in calls if x['module'] == 'ansible.controller.schedule')
    assert schedule['unified_job_template'] == 'EVPN Gateway - Health-Check'
    assert schedule['limit'] == '' and schedule['extra_data'] == {}
    assert schedule['state'] == ('absent' if scenario == 'schedule-disabled' else 'present')
    if scenario != 'schedule-disabled':
        expected_rule = ('DTSTART:20300101T000000Z RRULE:FREQ=HOURLY;INTERVAL=1' if scenario == 'fixed-names'
                         else 'DTSTART:20260101T000000Z RRULE:FREQ=MINUTELY;INTERVAL=' +
                         ('15' if scenario == 'schedule-interval' else '5'))
        assert schedule['rrule'] == expected_rule
    assignments = [x['args'] for x in platform_calls if x['module'] == 'ansible.platform.role_team_assignment']
    assert {target['name'] for grant in assignments for target in grant['assignment_objects']} == expected_jobs | expected_workflows
    team_names = {str(10 + index): config['aap_evpn_' + name + '_team']
                  for index, name in enumerate(['operators', 'healthcheck', 'approvers', 'admins'])}
    assert all(a['team'] in team_names for a in assignments)
    permissions = {state: {(team_names[a['team']], a['role_definition'], obj['name']) for a in assignments if a['state'] == state
                          for obj in a['assignment_objects']} for state in ['present', 'absent']}
    assert not permissions['present'] & permissions['absent']
    assert {x[1:] for x in permissions['present'] if x[0] == config['aap_evpn_healthcheck_team']} == {
        (config['aap_evpn_role_definitions']['job_execute'], 'EVPN Gateway - Health-Check')}
    assert {x[1:] for x in permissions['present'] if x[0] == config['aap_evpn_operators_team']} == {
        (config['aap_evpn_role_definitions']['workflow_execute'], name) for name in expected_workflows}
    inventory_id = next(call['id'] for call in calls if call['module'] == 'ansible.controller.inventory') if scenario.startswith('local-') else 5
    assert all(job['inventory'] == str(inventory_id) for job in jobs)
    nodes = [x['args'] for x in calls if x['module'] == 'ansible.controller.workflow_job_template_node' and x['args']['state'] == 'present']
    assert len(nodes) == (12 if native else 16)
    creations = [node for node in nodes if 'approval_node' in node or 'unified_job_template' in node]
    links = [node for node in nodes if 'success_nodes' in node]
    assert len(creations) == len(links)
    assert all(not {'success_nodes', 'failure_nodes', 'always_nodes'} & node.keys() for node in creations)
    assert all(not node['failure_nodes'] and not node['always_nodes'] for node in links)
    assert all('approval_node' not in node and 'unified_job_template' not in node for node in links)
    assert ('https://gateway.example.invalid/api/controller/v2/workflow_job_templates/' in result.stdout) is (not native and bool(config['aap_evpn_webhook_service']))


@pytest.mark.parametrize('case', [
    'valid', 'literal-template', 'invalid-json', 'object', 'empty', 'string-vlan', 'unsupported-transport',
    'missing-all', 'missing-asn', 'blank-asn', 'blank-stretches', 'null-address',
    'inventory-mismatch', 'inventory-tunnel-mismatch', 'inventory-missing-state', 'inventory-host-mismatch', 'reordered-stretches',
    'inventory-default-max-prefix', 'inventory-default-network-cidr', 'inventory-quoted-numbers',
    'inventory-max-prefix-mismatch', 'inventory-network-cidr-mismatch', 'inventory-invalid-asn', 'inventory-invalid-port',
    'no-mtu', 'safe-mtu', 'missing-workload', 'missing-peer-ip', 'blank-peer-ip', 'invalid-peer-ip-type',
    'missing-cloud-gateway', 'blank-cloud-gateway', 'whitespace-cloud-gateway',
    'null-cloud-gateway', 'numeric-cloud-gateway', 'missing-second-cloud-gateway',
    'missing-relay-reference', 'unknown-relay-reference', 'missing-relay-address',
    'blank-relay-address', 'null-relay-address', 'numeric-relay-address', 'hostname-relay-address',
])
def test_survey_adapter_maps_inputs_and_stops_invalid_requests_before_deploy(tmp_path, case):
    """Run the real adapter with a recording canonical-playbook boundary, no hosts/API."""
    import shutil

    source = tmp_path / 'ansible/aap/playbooks'
    source.mkdir(parents=True)
    shutil.copy2(CAC / 'playbooks/deploy.yml', source / 'deploy.yml')
    shutil.copy2(CAC / 'playbooks/validate-targets.yml', source / 'validate-targets.yml')
    (source.parent / 'tasks').mkdir()
    shutil.copy2(CAC / 'tasks/workload-peers.yml', source.parent / 'tasks/workload-peers.yml')
    canonical = tmp_path / 'ansible/playbooks'
    canonical.mkdir()
    marker = tmp_path / 'canonical-called'
    (canonical / 'deploy.yml').write_text(yaml.safe_dump([{
        'name': 'Record canonical deployment invocation only', 'hosts': 'cloud_infra:onprem_appliances',
        'gather_facts': False, 'connection': 'local', 'tasks': [
            {'name': 'Require normalized types at the canonical boundary', 'ansible.builtin.assert': {'that': [
                'bgp.onprem_asn is integer', 'tunnel.port is integer', 'stretches is sequence',
                'not (evpn_add_stretch | default(false)) or evpn_requested_stretch in stretches',
            ]}},
            {'name': 'Record invocation in a private fixture directory', 'ansible.builtin.copy': {
                'dest': str(marker), 'content': 'called', 'mode': '0600'}, 'run_once': True},
            {'name': 'Capture model at the canonical boundary', 'ansible.builtin.set_stats': {
                'data': {'stretches': '{{ stretches }}', 'bgp': '{{ bgp }}', 'tunnel': '{{ tunnel }}'},
                'per_host': False, 'aggregate': False}, 'run_once': True},
        ],
    }]))
    callbacks = tmp_path / 'callbacks'
    callbacks.mkdir()
    (callbacks / 'capture.py').write_text('''
import json, os
from pathlib import Path
from ansible.plugins.callback import CallbackBase
class CallbackModule(CallbackBase):
    CALLBACK_VERSION = 2.0
    CALLBACK_TYPE = 'aggregate'
    CALLBACK_NAME = 'capture'
    CALLBACK_NEEDS_ENABLED = True
    def v2_runner_on_ok(self, result):
        data = result._result.get('ansible_stats', {}).get('data')
        if data:
            Path(os.environ['SURVEY_TEST_ARTIFACTS']).write_text(json.dumps(data))
''')
    inventory = tmp_path / 'hosts.yml'
    inventory.write_text(yaml.safe_dump({'all': {'vars': {
        'bgp': {'onprem_asn': 65001}, 'tunnel': {'port': 1}, 'stretches': [],
    }, 'children': {
        'cloud_infra': {'hosts': {'relay': {'ansible_connection': 'local'}}},
        'onprem_appliances': {'hosts': {'appliance': {'ansible_connection': 'local'}}},
        'cloud_workload': {'hosts': {'workload': {'private_ip': '192.0.2.30'}}},
    }}}))
    # Synthetic user-entered UI answers; production configuration supplies none.
    model = {
        'stretches': [{'vlan': 100, 'name': 'configuration-test', 'subnet': '198.51.100.0/24',
                       'onprem_gateway': '198.51.100.1', 'cloud_gateway': '198.51.100.2'}],
        'bgp': {'onprem_asn': 65044, 'infra_asn': 65100, 'workload_asn': 65200, 'max_prefix': 1000},
        'tunnel': {'type': 'wireguard', 'mtu_mode': 'unsafe', 'onprem_ip': '10.44.44.1',
                   'cloud_ip': '10.44.44.2', 'network_cidr': '10.44.44.0/24', 'port': 51820},
    }
    if case == 'no-mtu':
        del model['tunnel']['mtu_mode']
    elif case == 'safe-mtu':
        model['tunnel']['mtu_mode'] = 'safe'
    if case == 'reordered-stretches':
        model['stretches'].append({'vlan': 200, 'name': 'second-stretch', 'subnet': '203.0.113.0/24',
                                   'onprem_gateway': '203.0.113.1', 'cloud_gateway': '203.0.113.2'})
    if case == 'literal-template':
        model['stretches'][0]['name'] = '{{ 7 * 7 }}'
    if case == 'missing-second-cloud-gateway':
        model['stretches'].append({'vlan': 200, 'name': 'second-stretch', 'subnet': '203.0.113.0/24',
                                  'onprem_gateway': '203.0.113.1'})
    elif case == 'missing-cloud-gateway':
        del model['stretches'][0]['cloud_gateway']
    elif case in {'blank-cloud-gateway', 'whitespace-cloud-gateway', 'null-cloud-gateway', 'numeric-cloud-gateway'}:
        model['stretches'][0]['cloud_gateway'] = {
            'blank-cloud-gateway': '', 'whitespace-cloud-gateway': '   ',
            'null-cloud-gateway': None, 'numeric-cloud-gateway': 123,
        }[case]
    answers = {'aap_evpn_survey_stretches': json.dumps(model['stretches'])}
    for key, value in model['bgp'].items():
        answers['aap_evpn_survey_' + key] = str(value)
    for key, value in model['tunnel'].items():
        if key == 'mtu_mode':
            continue
        variable = {'type': 'transport', 'port': 'wireguard_port'}.get(key, key)
        answers['aap_evpn_survey_' + variable] = value
    if case in {'invalid-json', 'object', 'empty'}:
        answers['aap_evpn_survey_stretches'] = {'invalid-json': '[broken', 'object': '{}', 'empty': '[]'}[case]
    if case == 'unsupported-transport':
        answers['aap_evpn_survey_transport'] = 'ipsec'
    if case == 'string-vlan':
        answers['aap_evpn_survey_stretches'] = json.dumps([dict(model['stretches'][0], vlan='100')])
    if case == 'missing-all':
        answers = {}
    elif case == 'missing-asn':
        del answers['aap_evpn_survey_onprem_asn']
    elif case == 'blank-asn':
        answers['aap_evpn_survey_onprem_asn'] = ''
    elif case == 'blank-stretches':
        answers['aap_evpn_survey_stretches'] = '   '
    elif case == 'null-address':
        answers['aap_evpn_survey_onprem_ip'] = None
    saved_model = json.loads(json.dumps(model))
    if case == 'reordered-stretches':
        saved_model['stretches'].reverse()
    if case == 'inventory-mismatch':
        saved_model['bgp']['infra_asn'] = 65400
    elif case == 'inventory-tunnel-mismatch':
        saved_model['tunnel']['port'] = int(model['tunnel']['port']) + 1
    elif case == 'inventory-missing-state':
        saved_model = {}
    elif case == 'inventory-default-max-prefix':
        del saved_model['bgp']['max_prefix']
    elif case == 'inventory-default-network-cidr':
        del saved_model['tunnel']['network_cidr']
    elif case == 'inventory-quoted-numbers':
        saved_model['bgp'] = {key: str(value) for key, value in saved_model['bgp'].items()}
        saved_model['tunnel']['port'] = str(saved_model['tunnel']['port'])
    elif case == 'inventory-max-prefix-mismatch':
        saved_model['bgp']['max_prefix'] = 2000
    elif case == 'inventory-network-cidr-mismatch':
        saved_model['tunnel']['network_cidr'] = '10.44.44.0/25'
    elif case == 'inventory-invalid-asn':
        saved_model['bgp']['onprem_asn'] = 'not-an-asn'
    elif case == 'inventory-invalid-port':
        saved_model['tunnel']['port'] = 'not-a-port'
    inventory.write_text(yaml.safe_dump({'all': {'vars': saved_model, 'children': {
        'cloud_infra': {'hosts': {'relay': {'ansible_connection': 'local', 'ansible_host': '192.0.2.10'}}},
        'onprem_appliances': {'hosts': {'appliance': {'ansible_connection': 'local', 'infra_relay_host': 'relay'}}},
        'cloud_workload': {'hosts': {'workload': {'private_ip': '192.0.2.30'}}},
    }}}))
    if 'relay-reference' in case or 'relay-address' in case:
        data = yaml.safe_load(inventory.read_text())
        appliance = data['all']['children']['onprem_appliances']['hosts']['appliance']
        relay = data['all']['children']['cloud_infra']['hosts']['relay']
        if case == 'missing-relay-reference':
            del appliance['infra_relay_host']
        elif case == 'unknown-relay-reference':
            appliance['infra_relay_host'] = 'unknown-relay'
        elif case == 'missing-relay-address':
            del relay['ansible_host']
        else:
            relay['ansible_host'] = {'blank-relay-address': '   ', 'null-relay-address': None,
                                    'numeric-relay-address': 123, 'hostname-relay-address': 'relay.example.test'}[case]
        inventory.write_text(yaml.safe_dump(data))
    if case == 'inventory-host-mismatch':
        data = yaml.safe_load(inventory.read_text())
        data['all']['children']['onprem_appliances']['hosts']['appliance']['bgp'] = dict(model['bgp'], infra_asn=65400)
        inventory.write_text(yaml.safe_dump(data))
    if case in {'missing-workload', 'missing-peer-ip', 'blank-peer-ip', 'invalid-peer-ip-type'}:
        data = yaml.safe_load(inventory.read_text())
        if case == 'missing-workload':
            del data['all']['children']['cloud_workload']
        else:
            peer = data['all']['children']['cloud_workload']['hosts']['workload']
            if case == 'missing-peer-ip':
                peer.clear()
            else:
                peer['private_ip'] = '' if case == 'blank-peer-ip' else 123
        inventory.write_text(yaml.safe_dump(data))
    if case == 'literal-template':
        # Both reviewed inventory and UI answers carry literal text, not templates.
        inventory.write_text(inventory.read_text().replace(
            "name: '{{ 7 * 7 }}'", "name: !unsafe '{{ 7 * 7 }}'"))
    inputs = tmp_path / 'answers.json'
    if case == 'literal-template':
        # Controller marks survey text unsafe: embedded Jinja must stay data.
        inputs.write_text(yaml.safe_dump(answers).replace(
            'aap_evpn_survey_stretches: ', 'aap_evpn_survey_stretches: !unsafe ', 1))
    else:
        inputs.write_text(json.dumps(answers))
    artifacts = tmp_path / 'artifacts.json'
    env = os.environ | {
        'ANSIBLE_HOME': str(tmp_path / 'home'), 'ANSIBLE_LOCAL_TEMP': str(tmp_path / 'tmp'),
        'ANSIBLE_REMOTE_TEMP': str(tmp_path / 'modules'), 'ANSIBLE_NOCOLOR': '1',
        'ANSIBLE_CALLBACK_PLUGINS': str(callbacks), 'ANSIBLE_CALLBACKS_ENABLED': 'capture',
        'SURVEY_TEST_ARTIFACTS': str(artifacts), 'ANSIBLE_LOG_PATH': '/dev/null',
    }
    result = subprocess.run(['ansible-playbook', '-i', str(inventory), str(source / 'deploy.yml'),
                             '-e', '@' + str(inputs)], cwd=tmp_path, env=env,
                            capture_output=True, text=True, timeout=45)
    if case in {'valid', 'literal-template', 'reordered-stretches', 'no-mtu', 'safe-mtu', 'hostname-relay-address',
                'inventory-default-max-prefix', 'inventory-default-network-cidr', 'inventory-quoted-numbers'}:
        assert_success(result)
        assert marker.exists()
        assert json.loads(artifacts.read_text()) == model
    else:
        assert result.returncode != 0
        if 'cloud-gateway' in case:
            assert 'Every stretch requires a nonempty cloud_gateway' in result.stdout
        if 'relay-reference' in case or 'relay-address' in case:
            assert 'Set infra_relay_host to an existing cloud_infra host' in result.stdout
        assert not marker.exists()
        assert not artifacts.exists()


def test_native_rbac_target_lists_cover_every_enabled_operation():
    data = load(CAC / 'vars/lifecycle.yml')
    jobs = data['aap_evpn_job_templates']
    def names(targets):
        return {item['name'] for item in targets}
    assert names(data['aap_evpn_job_targets']) == names(jobs)
    assert names(data['aap_evpn_mutation_targets']) == {job['name'] for job in jobs if job['operation'] != 'health-check'}
    assert names(data['aap_evpn_health_targets']) == {job['name'] for job in jobs if job['operation'] == 'health-check'}
    assert names(data['aap_evpn_workflow_targets']) == names(data['aap_evpn_workflows'])
    grants = data['aap_evpn_rbac']
    assert not any(grant['role_definition'] == '{{ aap_evpn_role_definitions.job_execute }}' and
                   names(grant['assignment_objects']) & names(data['aap_evpn_mutation_targets']) for grant in grants)


@pytest.mark.parametrize('case', ['valid', 'empty', 'missing-relay', 'missing-appliance', 'overlap', 'duplicate-address'])
def test_health_scope_stops_false_green_jobs_before_the_canonical_boundary(tmp_path, case):
    """Real AAP wrapper/scope checks, recording health boundary, no managed hosts."""
    import shutil

    source = tmp_path / 'ansible/aap/playbooks'
    source.mkdir(parents=True)
    for name in ['health-check.yml', 'validate-targets.yml']:
        shutil.copy2(CAC / 'playbooks' / name, source / name)
    canonical = tmp_path / 'ansible/playbooks'
    canonical.mkdir()
    marker = tmp_path / 'health-called'
    (canonical / 'health_check.yml').write_text(yaml.safe_dump([{
        'name': 'Record canonical health invocation only', 'hosts': 'cloud_infra:onprem_appliances',
        'connection': 'local', 'gather_facts': False, 'tasks': [{
            'name': 'Record the boundary in a private test directory',
            'ansible.builtin.copy': {'dest': str(marker), 'content': 'called', 'mode': '0600'},
            'changed_when': False,
        }],
    }]))
    groups = {
        'cloud_infra': {'hosts': {'relay': {'ansible_connection': 'local', 'ansible_host': '192.0.2.10'}}},
        'onprem_appliances': {'hosts': {'appliance': {'ansible_connection': 'local', 'ansible_host': '192.0.2.20'}}},
    }
    if case == 'empty':
        groups = {}
    elif case == 'missing-relay':
        del groups['cloud_infra']
    elif case == 'missing-appliance':
        del groups['onprem_appliances']
    elif case == 'overlap':
        groups['onprem_appliances'] = groups['cloud_infra']
    elif case == 'duplicate-address':
        groups['onprem_appliances']['hosts']['appliance']['ansible_host'] = '192.0.2.10'
    inventory = tmp_path / 'hosts.yml'
    inventory.write_text(yaml.safe_dump({'all': {'children': groups}}))
    env = os.environ | {
        'ANSIBLE_HOME': str(tmp_path / 'home'), 'ANSIBLE_LOCAL_TEMP': str(tmp_path / 'tmp'),
        'ANSIBLE_REMOTE_TEMP': str(tmp_path / 'modules'), 'ANSIBLE_NOCOLOR': '1', 'ANSIBLE_LOG_PATH': '/dev/null',
    }
    result = subprocess.run(['ansible-playbook', '-i', str(inventory), str(source / 'health-check.yml')],
                            cwd=tmp_path, env=env, capture_output=True, text=True, timeout=45)
    if case == 'valid':
        assert_success(result)
        assert marker.exists()
        assert 'changed=1' not in result.stdout
    else:
        assert result.returncode != 0
        assert not marker.exists()


@pytest.mark.parametrize('case', [
    'legacy', 'legacy-empty', 'observe', 'observe-empty', 'observe-duplicate',
    'observe-conflict', 'observe-malformed', 'observe-collision', 'observe-no-env',
])
def test_real_peer_discovery_reports_no_change_and_requires_a_peer(tmp_path, case):
    """Real discovery tasks: normal authentication remains optional, observations never add hosts."""
    plugins = tmp_path / 'collections/ansible_collections/kubernetes/core/plugins'
    (plugins / 'action').mkdir(parents=True)
    (plugins / 'modules').mkdir()
    (plugins / 'modules/k8s_info.py').write_text('# recording boundary\n')
    (plugins / 'action/k8s_info.py').write_text("""
import os
from ansible.plugins.action import ActionBase
class ActionModule(ActionBase):
    def run(self, tmp=None, task_vars=None):
        case = os.environ['PEER_CASE']
        assert not {'host', 'api_key', 'validate_certs'} & self._task.args.keys()
        pod = {'spec': {'nodeName': 'workload'}, 'status': {'hostIP': '192.0.2.30'}}
        pods = [pod]
        if case.endswith('empty'): pods = []
        elif case.endswith('duplicate'): pods += [pod]
        elif case.endswith('conflict'): pods += [{'spec': pod['spec'], 'status': {'hostIP': '192.0.2.31'}}]
        elif case.endswith('malformed'): pods = [{'spec': {}, 'status': {}}]
        elif case.endswith('collision'): pods = [{'spec': {'nodeName': 'localhost'}, 'status': pod['status']}]
        return {'changed': False, 'resources': pods}
""")
    observe = case.startswith('observe')
    playbook = tmp_path / 'observe.yml'
    playbook.write_text(yaml.safe_dump([{
        'hosts': 'localhost', 'connection': 'local', 'gather_facts': False,
        'vars': {'evpn_peer_observation_only': observe},
        'tasks': [
            {'name': 'Execute the real Collection discovery tasks',
             'ansible.builtin.include_tasks': str(ROLE / 'tasks/discover_peers.yml')},
            {'name': 'Require normalized nonsecret observations', 'ansible.builtin.assert': {'that': [
                "_evpn_cloud_infra_observed_workload_peers == [{'name': 'workload', 'private_ip': '192.0.2.30'}]",
                "groups.get('cloud_workload', []) == []" if observe else "groups['cloud_workload'] == ['workload']",
            ]}},
        ],
    }]))
    inventory = tmp_path / 'inventory.yml'
    inventory.write_text(yaml.safe_dump({'all': {'children': {'cloud_infra': {'hosts': {'localhost': {}}}}}}))
    env = {k: v for k, v in os.environ.items() if not k.startswith('K8S_AUTH_')}
    env.update({
        'ANSIBLE_COLLECTIONS_PATH': str(tmp_path / 'collections'),
        'ANSIBLE_HOME': str(tmp_path / 'home'), 'ANSIBLE_LOCAL_TEMP': str(tmp_path / 'tmp'),
        'ANSIBLE_REMOTE_TEMP': str(tmp_path / 'modules'), 'ANSIBLE_LOG_PATH': '/dev/null', 'ANSIBLE_NOCOLOR': '1',
        'PEER_CASE': case,
    })
    if observe and case != 'observe-no-env':
        env.update(K8S_AUTH_HOST='https://kube.example.invalid', K8S_AUTH_API_KEY='SYNTHETIC-KUBE-SECRET')
    result = subprocess.run(['ansible-playbook', '-i', str(inventory), str(playbook)],
                            cwd=tmp_path, env=env, capture_output=True, text=True, timeout=30)
    assert 'SYNTHETIC-KUBE-SECRET' not in result.stdout + result.stderr
    if case in {'legacy', 'observe', 'observe-duplicate', 'observe-no-env'}:
        assert_success(result)
        assert 'changed=0' in result.stdout
    else:
        assert result.returncode != 0
        if case.endswith('empty'):
            assert 'No running frr-k8s pods' in result.stdout


@pytest.mark.parametrize('case', [
    'addition', 'readonly-checkout', 'repeat', 'conflict', 'stale', 'expired', 'failed-apply', 'save-failure', 'independent',
    'addition-defaults', 'addition-quoted-numbers',
    'scm-addition', 'scm-legacy-artifact', 'scm-repeat', 'scm-independent', 'scm-unreviewed', 'scm-removal', 'scm-edit',
    'scm-no-baseline', 'scm-reviewed-baseline', 'scm-baseline-conflict', 'scm-pending', 'scm-combined-stale', 'scm-shared-change', 'scm-advanced', 'scm-sync', 'scm-sync-failure',
    'webhook', 'webhook-gitlab', 'webhook-wrong-repo', 'webhook-wrong-ref', 'webhook-stale',
    'webhook-defaults', 'webhook-quoted-numbers',
    'webhook-delete', 'webhook-event', 'webhook-stretch-only', 'webhook-advanced',
    'governed-deploy', 'governed-deploy-stale', 'governed-deploy-expired', 'governed-deploy-tunnel-mismatch',
    'governed-deploy-peer-change', 'governed-deploy-peer-added', 'governed-deploy-peer-removal',
    'governed-deploy-peer-context', 'scm-peer-change',
    'governed-deploy-discovery', 'governed-deploy-discovery-added', 'governed-deploy-discovery-removed',
    'governed-deploy-discovery-address', 'governed-deploy-discovery-namespace', 'governed-deploy-discovery-selector',
    'governed-deploy-discovery-late-change', 'governed-deploy-discovery-empty', 'governed-deploy-discovery-api-failure',
    'governed-deploy-discovery-native-auth', 'governed-deploy-discovery-mode-change',
    'discovery-addition', 'scm-discovery', 'scm-discovery-baseline-change',
])
def test_add_stretch_uses_native_inventory_and_approval_artifacts(tmp_path, case):
    """Run both real adapter phases with a native API boundary, never a cluster."""
    import shutil

    source = tmp_path / 'ansible/aap'
    shutil.copytree(CAC, source)
    if case == 'readonly-checkout':
        # Reproduce Dockerfile.ci's source modes on the test-owned copy only.
        for path in source.rglob('*'):
            path.chmod(0o555 if path.is_dir() else 0o444)
        source.chmod(0o555)
    canonical = tmp_path / 'ansible/playbooks'
    canonical.mkdir(parents=True)
    mutation = tmp_path / 'mutation'
    (canonical / 'deploy.yml').write_text(yaml.safe_dump([{
        'hosts': 'cloud_infra:onprem_appliances', 'connection': 'local', 'gather_facts': False,
        'tasks': [
            {'ansible.builtin.assert': {'that': ['not (evpn_add_stretch | default(false)) or evpn_requested_stretch in stretches',
                'stretches | length >= 1']}},
            {'ansible.builtin.fail': {'msg': 'synthetic mutation failure'},
             'when': "test_case == 'failed-apply' and not (evpn_validate_only | default(false))"},
            {'ansible.builtin.copy': {'dest': str(mutation), 'content': 'applied', 'mode': '0600'},
             'when': 'not (evpn_validate_only | default(false))'},
        ]}]))
    # Replace only the HTTP boundary in the fixture; all real task logic runs.
    for helper in (source / 'tasks').glob('*.yml'):
        # copytree preserves CI's read-only modes; only these temporary copies may be edited.
        helper.chmod(0o600)
        helper.write_text(helper.read_text().replace('ansible.builtin.uri:', 'test.native.api:'))
    collections = tmp_path / 'collections'
    roles = tmp_path / 'roles/evpn_cloud_infra'
    (roles / 'tasks').mkdir(parents=True)
    (roles / 'meta').mkdir()
    shutil.copy2(ROLE / 'tasks/discover_peers.yml', roles / 'tasks/discover_peers.yml')
    shutil.copy2(ROLE / 'meta/argument_specs.yml', roles / 'meta/argument_specs.yml')
    kube = collections / 'ansible_collections/kubernetes/core/plugins'
    (kube / 'action').mkdir(parents=True)
    (kube / 'modules').mkdir()
    (kube / 'modules/k8s_info.py').write_text('# read-only Kubernetes boundary\n')
    (kube / 'action/k8s_info.py').write_text('''
import json, os
from pathlib import Path
from ansible.plugins.action import ActionBase
class ActionModule(ActionBase):
    def run(self, tmp=None, task_vars=None):
        assert not {'host', 'api_key', 'validate_certs'} & self._task.args.keys()
        path = Path(os.environ['NATIVE_API_STATE'])
        state = json.loads(path.read_text())
        job = str(task_vars['awx_job_id'])
        reads = state.setdefault('peer_reads', {})
        reads[job] = reads.get(job, 0) + 1
        path.write_text(json.dumps(state))
        if os.environ['NATIVE_CASE'].endswith('api-failure'):
            return {'failed': True, 'msg': 'synthetic discovery unavailable'}
        peers = state['discovery_peers']
        if os.environ['NATIVE_CASE'].endswith('late-change') and job == '12' and reads[job] > 1:
            peers = dict(peers, **{'unexpected': '192.0.2.99'})
        return {'changed': False, 'resources': [
            {'spec': {'nodeName': name}, 'status': {'hostIP': ip}} for name, ip in peers.items()]}
''')
    actions = collections / 'ansible_collections/test/native/plugins/action'
    actions.mkdir(parents=True)
    modules = actions.parent / 'modules'
    modules.mkdir()
    (modules / 'api.py').write_text('# native HTTP boundary\n')
    (actions / 'api.py').write_text('''
import json, os
from pathlib import Path
from urllib.parse import urlsplit
from ansible.plugins.action import ActionBase
class ActionModule(ActionBase):
    def run(self, tmp=None, task_vars=None):
        path = Path(os.environ['NATIVE_API_STATE'])
        state = json.loads(path.read_text())
        url = urlsplit(self._task.args['url']).path.rstrip('/')
        method = self._task.args.get('method', 'GET')
        if method == 'PATCH':
            if os.environ['NATIVE_CASE'] == 'save-failure':
                return {'failed': True, 'msg': 'synthetic API failure'}
            state['variables'] = json.loads(self._task.args['body']['variables'])
            state['writes'] += 1
            path.write_text(json.dumps(state))
            return {'status': 200, 'json': {'id': 5}, 'changed': True}
        scm = state.get('scm', False)
        if method == 'POST':
            state.setdefault('sync_calls', []).append(url)
            path.write_text(json.dumps(state))
            return {'status': 202, 'json': {'id': 70}, 'changed': True}
        if '/project_updates/' in url:
            data = {'status': 'successful', 'scm_revision': state.get('head', 'b'*40)}
        elif url.endswith('/inventory_updates') or '/inventory_updates/' in url:
            update = {'status': 'failed' if os.environ['NATIVE_CASE'] == 'scm-sync-failure' else 'successful',
                      'scm_revision': 'b'*40}
            data = {'results': [update]} if url.endswith('/inventory_updates') else update
        elif '/inventory_sources/6' in url:
            data = {'source': 'scm', 'source_project': 7, 'update_on_launch': False,
                     'overwrite': True, 'overwrite_vars': True}
        elif url.endswith('/script'):
            peers = state.get('peers', {'workload': '192.0.2.30'})
            data = {'all': {'vars': state['variables']}, 'cloud_workload': {'hosts': list(peers)},
                    '_meta': {'hostvars': {'relay': {}, 'appliance': {},
                        **{name: {'private_ip': address} for name, address in peers.items()}}}}
        elif url.endswith('/inventory_sources'):
            data = {'count': 1 if scm else 0, 'results': [{'id': 6}] if scm else []}
        elif '/workflow_jobs/' in url:
            data = {'launch_type': 'webhook' if state.get('webhook') else 'manual',
                    'extra_vars': json.dumps(state.get('event', {}))}
        elif url.endswith('/credentials'): data = {'results': [{'id': 8}, {'id': 9}]}
        elif url.endswith('/jobs'):
            data = {'results': [] if os.environ['NATIVE_CASE'] in {'scm-no-baseline', 'scm-reviewed-baseline', 'scm-baseline-conflict'} else
                    [{'artifacts': {('cac_applied_state' if os.environ['NATIVE_CASE'] == 'scm-legacy-artifact' else 'aap_evpn_applied_state'): state['baseline']}}]}
        elif '/jobs/' in url:
            job_vars = {} if state.get('webhook') or os.environ['NATIVE_CASE'].startswith('governed-deploy') else {'evpn_add_stretch': True}
            if task_vars['awx_job_id'] == 11:
                job_vars['evpn_validate_only'] = True
            data = {'inventory': 5, 'project': 4, 'execution_environment': 3, 'scm_revision': 'a'*40,
                    'extra_vars': json.dumps(job_vars)}
        elif url.endswith('/projects/7'):
            data = {'scm_url': 'https://git.example.invalid/team/inventory.git', 'scm_branch': 'main',
                    'scm_revision': 'b'*40, 'status': 'successful', 'allow_override': False, 'scm_update_on_launch': False}
        elif '/projects/' in url:
            data = {'scm_revision': 'a'*40, 'status': 'successful', 'allow_override': False, 'scm_update_on_launch': False}
        elif '/execution_environments/' in url: data = {'image': 'example.invalid/ee@sha256:' + 'c'*64}
        elif '/inventories/' in url: data = {'variables': json.dumps(state['variables'])}
        else: return {'failed': True, 'msg': 'Unexpected synthetic API request'}
        return {'status': 200, 'json': data, 'changed': False}
''')
    callbacks = tmp_path / 'callbacks'
    callbacks.mkdir()
    (callbacks / 'capture.py').write_text('''
import json, os
from pathlib import Path
from ansible.plugins.callback import CallbackBase
class CallbackModule(CallbackBase):
    CALLBACK_VERSION = 2.0
    CALLBACK_TYPE = 'aggregate'
    CALLBACK_NAME = 'capture'
    CALLBACK_NEEDS_ENABLED = True
    def v2_runner_on_ok(self, result):
        data = result._result.get('ansible_stats', {}).get('data')
        if data:
            Path(os.environ['NATIVE_ARTIFACTS']).write_text(json.dumps(data))
''')
    old = {'vlan': 100, 'name': 'existing', 'subnet': '198.51.100.0/24',
           'onprem_gateway': '198.51.100.1', 'cloud_gateway': '198.51.100.2'}
    addition = {'vlan': 300, 'name': 'new', 'subnet': '192.0.2.0/24',
                'onprem_gateway': '192.0.2.1', 'cloud_gateway': '192.0.2.2'}
    second = {'vlan': 400, 'name': 'independent', 'subnet': '203.0.113.0/24',
              'onprem_gateway': '203.0.113.1', 'cloud_gateway': '203.0.113.2'}
    desired = [old, addition] if case == 'repeat' else [old, second] if case == 'independent' else [old]
    if case == 'conflict':
        desired.append(dict(addition, name='conflicting-existing'))
    scm = case.startswith(('scm-', 'webhook'))
    discovery = 'discovery' in case
    webhook = case.startswith('webhook')
    baseline = [old]
    if scm:
        desired = [old, addition]
        if case == 'scm-repeat':
            baseline = [old, addition]
        elif case == 'scm-independent':
            baseline = [old, second]
            desired = [old, addition, second]
        elif case in {'scm-pending', 'scm-combined-stale'}:
            desired = [old, addition, second]
        elif case == 'scm-unreviewed':
            desired = [old]
        elif case == 'scm-removal':
            desired = [addition]
        elif case == 'scm-edit':
            desired = [dict(old, name='changed-existing'), addition]
    product_vars = {'stretches': desired,
        'bgp': {'onprem_asn': 65001, 'infra_asn': 65002, 'workload_asn': 65003, 'max_prefix': 1000},
        'tunnel': {'type': 'wireguard', 'port': 51820, 'mtu_mode': 'safe',
                   'onprem_ip': '10.44.44.1', 'cloud_ip': '10.44.44.2', 'network_cidr': '10.44.44.0/24'}}
    if case.endswith('-defaults'):
        del product_vars['bgp']['max_prefix']
        del product_vars['tunnel']['network_cidr']
    elif case.endswith('-quoted-numbers'):
        product_vars['bgp'] = {key: str(value) for key, value in product_vars['bgp'].items()}
        product_vars['tunnel']['port'] = str(product_vars['tunnel']['port'])
    if scm:
        product_vars['aap_evpn_inventory_operation'] = 'deploy' if webhook else 'add-stretch'
    if case in {'scm-reviewed-baseline', 'scm-baseline-conflict'}:
        product_vars['aap_evpn_add_stretch_baseline'] = [dict(old, name='wrong')] if case == 'scm-baseline-conflict' else [old]
    if case == 'webhook-stretch-only':
        product_vars['aap_evpn_inventory_operation'] = 'add-stretch'
    models = [{'name': name, 'address': '192.0.2.10' if name == 'relay' else name,
               'bgp': product_vars['bgp'], 'tunnel': product_vars['tunnel'],
               'private_ip': '', 'trunk': '', 'relay': 'relay' if name == 'appliance' else ''} for name in ['appliance', 'relay']]
    if case == 'scm-shared-change':
        models[0] = dict(models[0], address='changed-target')
    event = {'awx_webhook_event_type': 'push', 'awx_webhook_payload': {
        'ref': 'refs/heads/main', 'after': 'b'*40,
        'repository': {'html_url': 'https://git.example.invalid/team/inventory'}}}
    if case == 'webhook-gitlab':
        event = {'awx_webhook_event_type': 'Push Hook', 'awx_webhook_payload': {
            'ref': 'refs/heads/main', 'after': 'b'*40,
            'project': {'web_url': 'https://git.example.invalid/team/inventory'}}}
    if case == 'webhook-wrong-repo':
        event['awx_webhook_payload']['repository']['html_url'] = 'https://git.example.invalid/other/inventory'
    elif case == 'webhook-wrong-ref':
        event['awx_webhook_payload']['ref'] = 'refs/heads/unreviewed'
    elif case in {'webhook-stale', 'webhook-delete'}:
        event['awx_webhook_payload']['after'] = ('c' if case == 'webhook-stale' else '0')*40
    elif case == 'webhook-event':
        event['awx_webhook_event_type'] = 'pull_request'
    state = tmp_path / 'api.json'
    baseline_evidence = {'inventory': 5, 'targets': models, 'target': baseline}
    if case == 'scm-discovery-baseline-change':
        baseline_evidence['workload_peers'] = [{'name': 'other', 'private_ip': '192.0.2.99'}]
    state.write_text(json.dumps({'variables': product_vars | {'private_setting': 'SYNTHETIC-INVENTORY-SECRET'},
        'writes': 0, 'scm': scm, 'webhook': webhook, 'event': event,
        'peers': {} if discovery else {'workload': '192.0.2.30'},
        'discovery_peers': {} if case.endswith('discovery-empty') else {'workload': '192.0.2.30'},
        'baseline': baseline_evidence}))
    inventory = tmp_path / 'hosts.yml'
    inventory.write_text(yaml.safe_dump({'all': {'vars': product_vars, 'children': {
        'cloud_infra': {'hosts': {'relay': {'ansible_connection': 'local', 'ansible_host': '192.0.2.10'}}},
        'onprem_appliances': {'hosts': {'appliance': {'ansible_connection': 'local', 'infra_relay_host': 'relay'}}},
        'cloud_workload': {'hosts': {} if discovery else {'workload': {'private_ip': '192.0.2.30'}}},
    }}}))
    answers = {'evpn_add_stretch': True, 'test_case': case, 'awx_job_id': 11, 'awx_workflow_job_id': 99,
               'evpn_validate_only': True, 'aap_evpn_approval_timeout': 3600,
               **{'aap_evpn_survey_stretch_' + {'onprem_gateway': 'gateway'}.get(key, key): value for key, value in addition.items()}}
    if scm:
        answers.update(aap_evpn_governed=True, aap_evpn_inventory_source_id=6, aap_evpn_inventory_project_id=7,
                       aap_evpn_inventory_repository='https://git.example.invalid/team/inventory.git',
                       aap_evpn_inventory_branch='main', aap_evpn_automation_revision='a'*40)
    if webhook:
        answers['evpn_add_stretch'] = False
    if case.startswith('governed-deploy'):
        answers.update(aap_evpn_governed=True, evpn_add_stretch=False, aap_evpn_survey_stretches=json.dumps(desired))
        answers.update({'aap_evpn_survey_' + k: v for k, v in product_vars['bgp'].items()})
        answers.update({'aap_evpn_survey_' + {'type': 'transport', 'port': 'wireguard_port'}.get(k, k): v
                        for k, v in product_vars['tunnel'].items() if k != 'mtu_mode'})
    inputs = tmp_path / 'inputs.json'
    artifacts = tmp_path / 'artifacts.json'
    env = {k: v for k, v in os.environ.items() if not k.startswith('K8S_AUTH_')} | {
        'ANSIBLE_HOME': str(tmp_path / 'home'), 'ANSIBLE_LOCAL_TEMP': str(tmp_path / 'tmp'),
        'ANSIBLE_REMOTE_TEMP': str(tmp_path / 'remote'), 'ANSIBLE_LOG_PATH': '/dev/null',
        'ANSIBLE_COLLECTIONS_PATH': str(collections), 'ANSIBLE_CALLBACK_PLUGINS': str(callbacks),
        'ANSIBLE_CALLBACKS_ENABLED': 'capture', 'NATIVE_API_STATE': str(state), 'NATIVE_CASE': case,
        'NATIVE_ARTIFACTS': str(artifacts), 'CONTROLLER_HOST': 'https://gateway.example.invalid',
        'CONTROLLER_OAUTH_TOKEN': 'SYNTHETIC-API-TOKEN', 'CONTROLLER_VERIFY_SSL': 'true',
        'ANSIBLE_ROLES_PATH': str(tmp_path / 'roles')}

    def run(values):
        inputs.write_text(json.dumps(values))
        result = subprocess.run(['ansible-playbook', '-v', '-i', str(inventory), str(source / 'playbooks/deploy.yml'),
                                 '-e', '@' + str(inputs)], env=env, cwd=tmp_path,
                                capture_output=True, text=True, timeout=35)
        assert 'SYNTHETIC-INVENTORY-SECRET' not in result.stdout + result.stderr
        assert 'SYNTHETIC-API-TOKEN' not in result.stdout + result.stderr
        assert 'SYNTHETIC-KUBE-SECRET' not in result.stdout + result.stderr
        return result

    if case.startswith('scm-sync'):
        inputs.write_text(json.dumps(answers))
        sync = subprocess.run(['ansible-playbook', '-i', 'localhost,', str(source / 'playbooks/sync-inventory.yml'),
                               '-e', '@' + str(inputs)], env=env, cwd=tmp_path,
                              capture_output=True, text=True, timeout=35)
        if case == 'scm-sync-failure':
            assert sync.returncode != 0 and not mutation.exists()
            return
        assert_success(sync)
        assert any('/inventory_sources/6/update' in url for url in json.loads(state.read_text())['sync_calls'])
    if case == 'governed-deploy-tunnel-mismatch':
        answers['aap_evpn_survey_wireguard_port'] = int(answers['aap_evpn_survey_wireguard_port']) + 1
    preflight = run(answers)
    rejected = {'conflict', 'scm-unreviewed', 'scm-removal', 'scm-edit', 'scm-no-baseline', 'scm-baseline-conflict', 'scm-shared-change',
                'webhook-wrong-repo', 'webhook-wrong-ref', 'webhook-stale', 'webhook-delete', 'webhook-event',
                'webhook-stretch-only', 'governed-deploy-discovery-empty', 'governed-deploy-discovery-api-failure',
                'scm-discovery-baseline-change', 'governed-deploy-tunnel-mismatch'}
    if case in rejected:
        assert preflight.returncode != 0
        assert not artifacts.exists() and not mutation.exists()
        return
    assert_success(preflight)
    assert not mutation.exists() and json.loads(state.read_text())['writes'] == 0
    evidence = json.loads(artifacts.read_text())
    assert evidence['aap_evpn_approved_stretch']['context']['workload_peers'] == [
        {'name': 'workload', 'private_ip': '192.0.2.30'}]
    assert 'SYNTHETIC-INVENTORY-SECRET' not in artifacts.read_text()
    if case in {'scm-pending', 'scm-combined-stale'}:
        assert evidence['aap_evpn_approved_stretch']['context']['additions'] == [addition, second]
        assert evidence['aap_evpn_approved_stretch']['context']['existing'] == [old]
    if case == 'scm-reviewed-baseline':
        assert evidence['aap_evpn_approved_stretch']['context']['existing'] == [old]
    if case == 'governed-deploy-peer-context':
        evidence['aap_evpn_approved_stretch']['context']['workload_peers'][0]['private_ip'] = '192.0.2.99'
    if discovery:
        assert evidence['aap_evpn_approved_stretch']['context']['workload_peer_source'] == {
            'mode': 'discovery',
            'namespace': 'openshift-frr-k8s', 'label': 'app=frr-k8s', 'field': 'status.phase=Running'}
        changed = json.loads(state.read_text())
        if case.endswith('discovery-added'):
            changed['discovery_peers']['workload-2'] = '192.0.2.31'
        elif case.endswith('discovery-removed'):
            changed['discovery_peers'].clear()
        elif case.endswith('discovery-address'):
            changed['discovery_peers']['workload'] = '192.0.2.31'
        elif case.endswith('discovery-namespace'):
            data = yaml.safe_load(inventory.read_text())
            data['all']['children']['cloud_infra']['hosts']['relay']['frr_kubernetes_namespace'] = 'different-frr'
            inventory.write_text(yaml.safe_dump(data))
        elif case.endswith('discovery-selector'):
            data = yaml.safe_load(inventory.read_text())
            data['all']['children']['cloud_infra']['hosts']['relay']['frr_kubernetes_label'] = 'app=other'
            inventory.write_text(yaml.safe_dump(data))
        elif case.endswith('discovery-mode-change'):
            data = yaml.safe_load(inventory.read_text())
            data['all']['children']['cloud_workload']['hosts']['workload'] = {'private_ip': '192.0.2.30'}
            inventory.write_text(yaml.safe_dump(data))
            changed['peers'] = {'workload': '192.0.2.30'}
        state.write_text(json.dumps(changed))
    if case in {'governed-deploy-peer-change', 'governed-deploy-peer-added', 'governed-deploy-peer-removal', 'scm-peer-change'}:
        data = yaml.safe_load(inventory.read_text())
        peers = data['all']['children']['cloud_workload']['hosts']
        if case.endswith('peer-added'):
            peers['workload-2'] = {'private_ip': '192.0.2.31'}
        elif case.endswith('peer-removal'):
            peers.clear()
        else:
            peers['workload']['private_ip'] = '192.0.2.31'
        inventory.write_text(yaml.safe_dump(data))
        changed = json.loads(state.read_text())
        changed['peers'] = {name: values['private_ip'] for name, values in peers.items()}
        state.write_text(json.dumps(changed))
    if case == 'scm-combined-stale':
        evidence['aap_evpn_approved_stretch']['context']['additions'] = [addition]
    if case in {'expired', 'governed-deploy-expired'}:
        evidence['aap_evpn_approved_stretch']['created_at'] = '2000-01-01T00:00:00Z'
    elif case in {'scm-advanced', 'webhook-advanced'}:
        changed = json.loads(state.read_text())
        changed['head'] = 'c'*40
        state.write_text(json.dumps(changed))
    elif case in {'stale', 'governed-deploy-stale'}:
        changed = json.loads(state.read_text())
        changed['variables']['stretches'].append(second)
        state.write_text(json.dumps(changed))
    execution = run(answers | evidence | {'evpn_validate_only': False, 'awx_job_id': 12})
    if case in {'expired', 'stale', 'failed-apply', 'save-failure', 'scm-advanced', 'scm-combined-stale', 'webhook-advanced', 'governed-deploy-stale', 'governed-deploy-expired',
                'governed-deploy-peer-change', 'governed-deploy-peer-added', 'governed-deploy-peer-removal',
                'governed-deploy-peer-context', 'scm-peer-change',
                'governed-deploy-discovery-added', 'governed-deploy-discovery-removed',
                'governed-deploy-discovery-address', 'governed-deploy-discovery-namespace',
                'governed-deploy-discovery-selector', 'governed-deploy-discovery-late-change',
                'governed-deploy-discovery-mode-change'}:
        assert execution.returncode != 0
        assert json.loads(state.read_text())['writes'] == 0
        assert mutation.exists() is (case == 'save-failure')
    else:
        assert_success(execution)
        saved = json.loads(state.read_text())
        assert saved['variables']['private_setting'] == 'SYNTHETIC-INVENTORY-SECRET'
        assert saved['variables']['stretches'] == sorted(desired + ([] if case == 'repeat' or scm or case.startswith('governed-deploy') else [addition]), key=lambda item: item['vlan'])
        assert saved['writes'] == (0 if case == 'repeat' or scm or case.startswith('governed-deploy') else 1)
        assert mutation.exists()


@pytest.mark.parametrize('operation_mode', [None, False, 'false', True, 'true'])
def test_additive_templates_preserve_existing_resources_and_keep_full_deploy_behavior(operation_mode, tmp_path, monkeypatch):
    from jinja2 import Environment, StrictUndefined
    environment = Environment(undefined=StrictUndefined, keep_trailing_newline=True)
    # nmstate uses only the existing ipaddr prefix filter here; address/schema
    # validation remains covered by the Collection's existing validation lane.
    environment.filters['ansible.utils.ipaddr'] = lambda value, query: int(value.split('/')[1])
    environment.filters['combine'] = lambda original, update: original | update
    environment.filters['to_json'] = json.dumps
    environment.filters['extract'] = lambda name, hosts, path: hosts[name][path[0]][path[1]]
    monkeypatch.setenv('ANSIBLE_LOCAL_TEMP', str(tmp_path / 'ansible-tmp'))
    from ansible.plugins.filter.core import to_bool
    environment.filters['bool'] = to_bool
    old = {'vlan': 100, 'name': 'old', 'subnet': '198.51.100.0/24', 'onprem_gateway': '198.51.100.1'}
    addition = {'vlan': 300, 'name': 'new', 'subnet': '192.0.2.0/24', 'onprem_gateway': '192.0.2.1'}
    values = {'inventory_hostname': 'appliance', 'stretches': [old, addition], 'evpn_requested_stretch': addition, 'trunk_interface': 'eth1',
              'tunnel': {'type': 'wireguard', 'onprem_ip': '10.44.44.1', 'cloud_ip': '10.44.44.2'},
              'bgp': {'onprem_asn': 65001, 'infra_asn': 65002, 'workload_asn': 65003},
              '_evpn_onprem_appliance_multihoming': False, '_evpn_onprem_appliance_trunk_port': 'eth1',
              '_evpn_onprem_appliance_trunk_profile': 'ega-trunk-eth1',
              'groups': {'onprem_appliances': ['appliance']}, 'hostvars': {'appliance': {'bgp': {'onprem_asn': 65001}}},
              '_evpn_onprem_appliance_trunk_tags': [{'id': 100}, {'id': 777}],
              '_evpn_onprem_appliance_bridge_ports': [
                  {'name': 'vxlan10100', 'vlan': {'mode': 'access', 'tag': 100}, 'stp-hairpin-mode': True},
                  {'name': 'eth1', 'vlan': {'mode': 'trunk', 'trunk-tags': [{'id': 100}, {'id': 777}]}, 'stp-path-cost': 42},
              ]}
    directory = ROOT / 'ansible/roles/evpn_onprem_appliance/templates'
    nmstate = environment.from_string((directory / 'nmstate.yml.j2').read_text())
    additive = yaml.safe_load(nmstate.render(values, evpn_add_stretch=True))['interfaces']
    assert {item['name'] for item in additive} == {'trunk-br', 'trunk.300', 'vxlan10300'}
    trunk = next(item for item in additive if item['name'] == 'trunk-br')
    assert trunk['bridge']['port'][0] == values['_evpn_onprem_appliance_bridge_ports'][0]
    assert trunk['bridge']['port'][1] == values['_evpn_onprem_appliance_bridge_ports'][1] | {
        'vlan': {'mode': 'trunk', 'trunk-tags': [{'id': 100}, {'id': 777}, {'id': 300}]}}
    assert trunk['bridge']['port'][2] == {'name': 'vxlan10300', 'vlan': {'mode': 'access', 'tag': 300}}
    svi = next(item for item in additive if item['name'] == 'trunk.300')
    assert svi['ipv4']['address'] == [{'ip': '192.0.2.1', 'prefix-length': 24}]
    retry_values = values | {'_evpn_onprem_appliance_bridge_ports': trunk['bridge']['port'],
                            '_evpn_onprem_appliance_trunk_tags': trunk['bridge']['port'][1]['vlan']['trunk-tags']}
    assert yaml.safe_load(nmstate.render(retry_values, evpn_add_stretch=True))['interfaces'] == additive
    assert 'ipv4' not in trunk and 'options' not in trunk['bridge']
    combined = yaml.safe_load(nmstate.render(values | {
        'stretches': [old, addition, dict(addition, vlan=400)],
        'evpn_stretch_additions': [addition, dict(addition, vlan=400)],
    }, evpn_add_stretch=True))['interfaces']
    assert {item['name'] for item in combined} == {
        'trunk-br', 'trunk.300', 'vxlan10300', 'trunk.400', 'vxlan10400'}
    full = yaml.safe_load(nmstate.render(values, evpn_add_stretch=False))['interfaces']
    assert {'trunk.100', 'vxlan10100'} <= {item['name'] for item in full}
    assert not any(item['name'].startswith('br-vni') for item in full)
    assert next(item for item in full if item['name'] == 'trunk.100')['ipv4']['address'][0]['ip'] == old['onprem_gateway']
    assert next(item for item in full if item['name'] == 'trunk-br')['bridge']['port'] == [
        {'name': 'eth1', 'vlan': {'mode': 'trunk', 'trunk-tags': [{'id': 100}, {'id': 300}]}},
        {'name': 'vxlan10100', 'vlan': {'mode': 'access', 'tag': 100}},
        {'name': 'vxlan10300', 'vlan': {'mode': 'access', 'tag': 300}},
    ]
    multihoming = yaml.safe_load(nmstate.render(values | {
        '_evpn_onprem_appliance_multihoming': True, '_evpn_onprem_appliance_trunk_port': 'trunk-bond1',
        '_evpn_onprem_appliance_bond_profile': 'ega-bond-trunk1', '_evpn_onprem_appliance_es_sys_mac': '02:65:67:61:00:01',
    }, evpn_add_stretch=False))['interfaces']
    assert next(item for item in multihoming if item.get('type') == 'bond')['link-aggregation']['port'] == ['eth1']
    assert next(item for item in multihoming if item['name'] == 'trunk.100')['mac-address'] == '02:00:5e:00:00:01'
    teardown = yaml.safe_load(nmstate.render(values | {
        'stretches': [], '_evpn_onprem_appliance_absent': ['vxlan10100', 'trunk.100'],
        '_evpn_onprem_appliance_detach': ['eth1'],
    }))['interfaces']
    assert teardown == [{'name': 'eth1', 'controller': ''}, {'name': 'vxlan10100', 'state': 'absent'},
                        {'name': 'trunk.100', 'state': 'absent'}]
    dispatcher = environment.from_string((directory / 'nm-dispatch-trunk-vlans.j2').read_text())
    assert 'bridge vlan del' not in dispatcher.render(values, evpn_add_stretch=True)
    assert 'bridge vlan del' in dispatcher.render(values, evpn_add_stretch=False)
    mode_values = {} if operation_mode is None else {'evpn_add_stretch': operation_mode}
    if operation_mode in (True, 'true'):
        assert yaml.safe_load(nmstate.render(values | mode_values))['interfaces'] == additive
        assert 'bridge vlan del' not in dispatcher.render(values | mode_values)
    else:
        # Full Deploy has not collected any additive-only observations.
        full_values = {key: value for key, value in values.items() if key not in {
            '_evpn_onprem_appliance_trunk_tags', '_evpn_onprem_appliance_bridge_ports', 'evpn_requested_stretch'}}
        assert yaml.safe_load(nmstate.render(full_values | mode_values))['interfaces'] == full
        assert 'bridge vlan del' in dispatcher.render(full_values | mode_values)
    frr = environment.from_string((directory / 'frr-onprem-appliance.conf.j2').read_text())
    fragment = frr.render(values, _evpn_frr_additions=[addition])
    assert 'vni 10300' in fragment and 'vni 10100' not in fragment
    assert 'no bgp' not in fragment and 'no ipv6' not in fragment
    full_frr = frr.render(values)
    assert 'vni 10100' in full_frr and 'vni 10300' in full_frr


@pytest.mark.parametrize(('cloud_gateway', 'valid'), [
    ('192.0.2.2', True), ('192.0.2.2/24', False), ('192.0.2.1/24', False),
    ('192.0.2.0/24', False), ('192.0.2.255/24', False),
    ('192.0.2.0', False), ('192.0.2.255', False), ('192.0.2.1', False),
    ('203.0.113.2', False), ('not-an-address', False),
])
def test_additive_cloud_gateway_requires_a_plain_distinct_usable_address(cloud_gateway, valid):
    from ipaddress import ip_interface, ip_network
    from jinja2 import Environment, StrictUndefined

    task = next(task for task in load(ROOT / 'ansible/roles/evpn_onprem_appliance/tasks/validate.yml')
                if task['name'] == 'Require usable distinct requested gateway addresses in the new subnet')

    def ipaddr(value, query):
        try:
            interface = ip_interface(value)
            if query == 'address':
                return str(interface.ip) if interface.version == 4 else False
            if query == 'network':
                return str(interface.network.network_address)
            if query == 'broadcast':
                return str(interface.network.broadcast_address)
            return value if interface.ip in ip_network(query) else False
        except ValueError:
            return False

    environment = Environment(undefined=StrictUndefined)
    environment.filters['ansible.utils.ipaddr'] = ipaddr
    environment.filters['ansible.utils.ipv4'] = ipaddr
    environment.tests['truthy'] = bool
    item = {'subnet': '192.0.2.0/24', 'onprem_gateway': '192.0.2.1', 'cloud_gateway': cloud_gateway}
    assert all(environment.compile_expression(expression)(item=item) for expression in task['ansible.builtin.assert']['that']) is valid


@pytest.mark.parametrize('case', [
    'valid', 'missing-tag', 'missing-profile', 'repeat-missing-tag', 'multiple',
    'empty-additions', 'foreign-addition', 'baseline-edit',
])
def test_additive_trunk_guard_rejects_existing_drift_before_mutation(tmp_path, case):
    tasks = load(ROOT / 'ansible/roles/evpn_onprem_appliance/tasks/nm_networking.yml')
    guard = next(task for task in tasks if task['name'] == 'Validate relevant live ownership before additive networking')
    assertion = next(task for task in guard['block'] if task['name'] == 'Reject missing existing profiles or an unrelated trunk change')
    subset = next(task for task in load(ROOT / 'ansible/roles/evpn_onprem_appliance/tasks/validate.yml')
                  if task['name'] == 'Require additive inputs to preserve the baseline within the complete target')
    old = {'vlan': 100}
    additions = [old] if case == 'repeat-missing-tag' else [{'vlan': 300}]
    if case == 'multiple':
        additions.append({'vlan': 400})
    profiles = ['ega-bridge-trunk', 'ega-vxlan-10100', 'ega-vlan-100']
    requested = [{'name': prefix + str(item['vlan']), 'profile-name': prefix + str(item['vlan'])}
                 for item in additions for prefix in ['ega-vxlan-10', 'ega-vlan-']]
    live = [{'name': profile, 'profile-name': profile} for profile in profiles
            if not (case == 'missing-profile' and profile == 'ega-vlan-100')]
    marker = tmp_path / 'mutation'
    play = tmp_path / 'guard.yml'
    variables = {
        'evpn_add_stretch': True,
        'evpn_existing_stretches': [old], 'evpn_stretch_additions': additions,
        'evpn_requested_stretch': additions[0], 'stretches': [old] + ([] if additions == [old] else additions),
        'trunk_interface': 'eth1', '_evpn_onprem_appliance_trunk_port': 'eth1', '_evpn_onprem_appliance_absent': [], '_evpn_onprem_appliance_detach': [],
        '_evpn_onprem_appliance_desired_conns': profiles + [item['profile-name'] for item in requested],
        '_evpn_onprem_appliance_add_interfaces': requested,
        '_evpn_onprem_appliance_trunk_tags': [{'id': 777}] if case in {'missing-tag', 'repeat-missing-tag'} else [{'id': 100}, {'id': 777}],
    }
    variables['_evpn_onprem_appliance_state'] = {'stdout': yaml.safe_dump({'interfaces': live + [{
        'name': 'trunk-br', 'type': 'linux-bridge', 'profile-name': 'ega-bridge-trunk',
        'bridge': {'port': [{'name': 'eth1', 'vlan': {'mode': 'trunk'}}, {'name': 'vxlan10100', 'vlan': {'mode': 'access', 'tag': 100}}]}}]})}
    if case == 'empty-additions':
        variables['evpn_stretch_additions'] = []
    elif case == 'foreign-addition':
        variables['stretches'] = [old]
    elif case == 'baseline-edit':
        variables['stretches'] = [dict(old, name='changed-existing')] + additions
    play.write_text(yaml.safe_dump([{
        'hosts': 'localhost', 'connection': 'local', 'gather_facts': False, 'vars': variables,
        'tasks': [subset, {'block': [assertion], 'vars': guard['vars']},
                  {'ansible.builtin.copy': {'dest': str(marker), 'content': 'mutation reached', 'mode': '0600'}}],
    }]))
    env = os.environ | {'ANSIBLE_HOME': str(tmp_path / 'home'), 'ANSIBLE_LOCAL_TEMP': str(tmp_path / 'tmp'),
                        'ANSIBLE_REMOTE_TEMP': str(tmp_path / 'remote'),
                        'ANSIBLE_LOG_PATH': '/dev/null'}
    result = subprocess.run(['ansible-playbook', '-i', 'localhost,', str(play)], cwd=tmp_path,
                            env=env, capture_output=True, text=True, timeout=25)
    if case in {'valid', 'multiple'}:
        assert_success(result)
        assert marker.exists()
    else:
        assert result.returncode != 0
        message = ('must preserve existing stretches' if case in {'empty-additions', 'foreign-addition', 'baseline-edit'}
                   else 'cannot prune or repair unrelated resources')
        assert message in result.stdout
        assert not marker.exists()


@pytest.mark.parametrize('read_only', [True, False])
def test_additive_role_skips_full_deploy_cleanup_and_service_helpers(tmp_path, read_only):
    role = tmp_path / 'roles/appliance/tasks'
    role.mkdir(parents=True)
    tasks = load(ROOT / 'ansible/roles/evpn_onprem_appliance/tasks/main.yml')

    def forbid_mutation(items):
        for task in items:
            for action in list(task):
                if action.startswith('ansible.') and action not in {
                    'ansible.builtin.include_tasks', 'ansible.builtin.include_role', 'ansible.builtin.meta',
                }:
                    del task[action]
                    task['ansible.builtin.fail'] = {'msg': 'Unexpected full-deploy mutation in additive mode'}
            forbid_mutation(task.get('block', []))

    forbid_mutation(tasks)
    (role / 'main.yml').write_text(yaml.safe_dump(tasks))
    for name in ['validate.yml', 'preflight.yml', 'nm_networking.yml']:
        (role / name).write_text('- ansible.builtin.assert:\n    that: evpn_add_stretch | bool\n')
    frr = tmp_path / 'roles/evpn_frr/tasks'
    frr.mkdir(parents=True)
    (frr / 'main.yml').write_text('- ansible.builtin.assert:\n    that: evpn_add_stretch | bool\n')
    play = tmp_path / 'play.yml'
    play.write_text(yaml.safe_dump([{
        'hosts': 'localhost', 'connection': 'local', 'gather_facts': False,
        'vars': {'evpn_add_stretch': True, 'evpn_validate_only': read_only, 'tunnel': {'type': 'wireguard'},
                 '_evpn_onprem_appliance_multihoming': False},
        'roles': ['appliance'],
    }]))
    env = os.environ | {'ANSIBLE_HOME': str(tmp_path / 'home'), 'ANSIBLE_LOCAL_TEMP': str(tmp_path / 'tmp'),
                        'ANSIBLE_REMOTE_TEMP': str(tmp_path / 'remote'), 'ANSIBLE_LOG_PATH': '/dev/null'}
    result = subprocess.run(['ansible-playbook', '-i', 'localhost,', str(play)], cwd=tmp_path,
                            env=env, capture_output=True, text=True, timeout=25)
    assert_success(result)


@pytest.mark.parametrize('case', [
    'new', 'partial', 'repeat', 'missing-port', 'wrong-port-vlan', 'foreign-port',
    'wrong-address', 'wrong-owner', 'wrong-vni', 'subnet-collision', 'legacy-bridge',
    'route-exact', 'route-broader', 'route-narrower', 'route-host', 'route-blackhole',
    'route-default', 'route-unrelated', 'route-retry', 'route-retry-static',
    'route-many-unrelated', 'route-multiple-safe', 'route-multiple-conflict',
    'wg-infra', 'wg-workload', 'wg-pods', 'wg-containing', 'wg-custom', 'wg-invalid', 'wg-empty',
])
def test_additive_networking_checks_shared_bridge_and_vlan_svi_before_writes(tmp_path, case):
    """Run the real networking preflight with synthetic state and route observations."""
    import shlex
    import shutil

    source = ROOT / 'ansible/roles/evpn_onprem_appliance'
    role = tmp_path / 'roles/appliance'
    (role / 'tasks').mkdir(parents=True)
    shutil.copytree(source / 'templates', role / 'templates')
    tasks = load(source / 'tasks/nm_networking.yml')
    def mock_commands(items):
        for item in items:
            if 'ansible.builtin.command' in item:
                args = item.pop('ansible.builtin.command')
                item['test.native.command'] = {'argv': shlex.split(args)} if isinstance(args, str) else args
            mock_commands(item.get('block', []))
    mock_commands(tasks)
    (role / 'tasks/main.yml').write_text(yaml.safe_dump(tasks))
    plugins = tmp_path / 'collections/ansible_collections/test/native/plugins'
    (plugins / 'action').mkdir(parents=True)
    (plugins / 'modules').mkdir()
    (plugins / 'modules/command.py').write_text('# synthetic nmstate boundary\n')
    (plugins / 'action/command.py').write_text('''
import json, os
from ipaddress import ip_network
from pathlib import Path
from ansible.plugins.action import ActionBase
class ActionModule(ActionBase):
    def run(self, tmp=None, task_vars=None):
        argv = self._task.args.get('argv', [])
        if argv[:7] == ['ip', '-j', '-4', 'route', 'show', 'table', 'main']:
            assert len(argv) == 9 and argv[7] in ['root', 'match'], 'Full routing-table dumps are forbidden'
            requested = ip_network(argv[8])
            selected = []
            for route in json.loads(task_vars['live_routes']):
                prefix = ip_network('0.0.0.0/0' if route['dst'] == 'default' else route['dst'])
                if (prefix.subnet_of(requested) if argv[7] == 'root' else requested.subnet_of(prefix)):
                    selected.append(route)
            log = Path(os.environ['ROUTE_QUERY_LOG'])
            calls = json.loads(log.read_text()) if log.exists() else []
            log.write_text(json.dumps(calls + [{'selector': argv[7], 'subnet': argv[8], 'returned': len(selected)}]))
            return {'rc': 0, 'stdout': json.dumps(selected), 'changed': False}
        if self._task.args.get('argv') == ['wg', 'show', 'wg0', 'allowed-ips']:
            return {'rc': 0, 'stdout': task_vars['live_allowed_ips'],
                    'stdout_lines': task_vars['live_allowed_ips'].splitlines(), 'changed': False}
        assert self._task.args.get('argv') == ['nmstatectl', 'show'], 'Unexpected mutating command'
        return {'rc': 0, 'stdout': task_vars['live_network'], 'changed': False}
''')
    filters = tmp_path / 'collections/ansible_collections/ansible/utils/plugins/filter'
    filters.mkdir(parents=True)
    (filters / 'ipaddr.py').write_text('''
from ipaddress import ip_interface, ip_network
def ipaddr(value, query):
    if isinstance(value, list): return [item for item in value if ipaddr(item, query)]
    if query == 'ipv4':
        try: return value if ip_interface(value).version == 4 else False
        except ValueError: return False
    if query == 'prefix': return ip_interface(value).network.prefixlen
    if query == 'network': return str(ip_network(value, strict=False).network_address)
    return value if ip_interface(value).ip in ip_network(query, strict=False) else False
class FilterModule:
    def filters(self): return {'ipaddr': ipaddr}
''')
    old = {'name': 'old', 'vlan': 100, 'subnet': '198.51.100.0/24', 'onprem_gateway': '198.51.100.1'}
    addition = {'name': 'new', 'vlan': 300, 'subnet': '192.0.2.0/24', 'onprem_gateway': '192.0.2.1'}
    additions = [addition]
    if case.startswith('route-multiple'):
        additions.append({'name': 'second', 'vlan': 400, 'subnet': '203.0.113.0/24', 'onprem_gateway': '203.0.113.1'})
    ports = [{'name': 'vxlan10100', 'vlan': {'mode': 'access', 'tag': 100}},
             {'name': 'eth1', 'vlan': {'mode': 'trunk', 'trunk-tags': [{'id': 100}]}}]
    live = [{'name': 'trunk-br', 'type': 'linux-bridge', 'profile-name': 'ega-bridge-trunk', 'bridge': {'port': ports}},
            {'name': 'eth1', 'type': 'ethernet', 'profile-name': 'ega-trunk-eth1'}]
    for stretch in [old] + ([addition] if case in {'partial', 'repeat', 'wrong-address', 'wrong-owner', 'wrong-vni',
                                                               'route-retry', 'route-retry-static'} else []):
        vlan = stretch['vlan']
        live.append({'name': f'trunk.{vlan}', 'type': 'vlan', 'profile-name': f'ega-vlan-{vlan}',
                     'vlan': {'base-iface': 'trunk-br', 'id': vlan},
                     'ipv4': {'address': [{'ip': stretch['onprem_gateway'], 'prefix-length': 24}]}})
        if case == 'partial' and vlan == 300:
            continue
        live.append({'name': f'vxlan{10000+vlan}', 'type': 'vxlan', 'profile-name': f'ega-vxlan-{10000+vlan}',
                     'controller': 'trunk-br', 'vxlan': {'id': 10000+vlan, 'local': '10.44.44.1', 'destination-port': 4789}})
        if vlan == 300:
            ports.append({'name': 'vxlan10300', 'vlan': {'mode': 'access', 'tag': 300}})
            ports[1]['vlan']['trunk-tags'].append({'id': 300})
    if case == 'missing-port':
        ports.pop(0)
    elif case == 'wrong-port-vlan':
        ports[0]['vlan']['tag'] = 777
    elif case == 'foreign-port':
        ports.append({'name': 'customer-port', 'vlan': {'mode': 'access', 'tag': 100}})
    elif case == 'wrong-address':
        next(item for item in live if item['name'] == 'trunk.300')['ipv4']['address'][0]['ip'] = '192.0.2.99'
    elif case == 'wrong-owner':
        next(item for item in live if item['name'] == 'trunk.300')['profile-name'] = 'customer-vlan'
    elif case == 'wrong-vni':
        next(item for item in live if item['name'] == 'vxlan10300')['vxlan']['id'] = 10301
    elif case == 'subnet-collision':
        live.append({'name': 'customer-interface', 'type': 'ethernet', 'ipv4': {'address': [{'ip': '192.0.2.50', 'prefix-length': 24}]}})
    elif case == 'legacy-bridge':
        live.append({'name': 'br-vni10100', 'type': 'linux-bridge', 'profile-name': 'ega-bridge-vni10100'})
    routes = []
    allowed_ips = 'fixture-key 10.44.44.2/32 10.100.0.0/16 10.200.0.0/16 10.128.0.0/16'
    if case.startswith('wg-'):
        allowed_ips = 'fixture-key ' + {
            'wg-infra': '192.0.0.0/16', 'wg-workload': '192.0.2.0/24',
            'wg-pods': '192.0.2.0/25', 'wg-containing': '192.0.2.50/32',
            'wg-custom': '192.0.2.0/23', 'wg-invalid': 'not-a-prefix', 'wg-empty': '(none)',
        }[case]
    if case.startswith('route-'):
        routes = [{
            'dst': {'route-broader': '192.0.0.0/16', 'route-narrower': '192.0.2.0/25',
                    'route-host': '192.0.2.50', 'route-default': 'default',
                    'route-unrelated': '203.0.113.0/24'}.get(case, addition['subnet']),
            'dev': 'management0', 'gateway': '198.51.100.254',
        }]
        if case == 'route-blackhole':
            routes = [{'dst': addition['subnet'], 'type': 'blackhole'}]
        elif case in {'route-retry', 'route-retry-static'}:
            routes = [{'dst': addition['subnet'], 'dev': 'trunk.300', 'scope': 'link',
                       'protocol': 'kernel' if case == 'route-retry' else 'static'}]
        elif case == 'route-many-unrelated':
            routes = [{'dst': f'172.16.{index // 256}.{index % 256}/32', 'dev': 'management0'} for index in range(8192)]
        elif case.startswith('route-multiple'):
            routes = ([{'dst': additions[1]['subnet'], 'dev': 'management0'}]
                      if case == 'route-multiple-conflict' else [])
    play = tmp_path / 'test.yml'
    marker = tmp_path / 'after-preflight'
    play.write_text(yaml.safe_dump([{
        'hosts': 'localhost', 'connection': 'local', 'gather_facts': False,
        'vars': {'evpn_add_stretch': True, 'evpn_validate_only': True, 'evpn_existing_stretches': [old],
                 'evpn_requested_stretch': addition, 'evpn_stretch_additions': additions, 'stretches': [old] + additions,
                 'trunk_interface': 'eth1', '_evpn_onprem_appliance_trunk_port': 'eth1',
                 '_evpn_onprem_appliance_trunk_profile': 'ega-trunk-eth1', '_evpn_onprem_appliance_trunk_profile_pattern': 'ega-trunk-',
                 '_evpn_onprem_appliance_multihoming': False, 'tunnel': {'onprem_ip': '10.44.44.1'},
                 'live_network': yaml.safe_dump({'interfaces': live}), 'live_routes': json.dumps(routes),
                 'live_allowed_ips': allowed_ips},
        'roles': ['appliance'],
        'tasks': [{'ansible.builtin.copy': {'dest': str(marker), 'content': 'passed', 'mode': '0600'}}],
    }]))
    route_queries = tmp_path / 'route-queries.json'
    env = os.environ | {'ANSIBLE_HOME': str(tmp_path / 'home'), 'ANSIBLE_LOCAL_TEMP': str(tmp_path / 'tmp'),
                        'ANSIBLE_REMOTE_TEMP': str(tmp_path / 'remote'), 'ANSIBLE_LOG_PATH': '/dev/null',
                        'ANSIBLE_COLLECTIONS_PATH': str(tmp_path / 'collections'), 'ROUTE_QUERY_LOG': str(route_queries)}
    result = subprocess.run(['ansible-playbook', '-i', 'localhost,', str(play)], cwd=tmp_path,
                            env=env, capture_output=True, text=True, timeout=25)
    if case.startswith('route-'):
        calls = json.loads(route_queries.read_text())
        assert [(call['subnet'], call['selector']) for call in calls] == [
            (item['subnet'], selector) for item in additions for selector in ['root', 'match']]
        if case == 'route-many-unrelated':
            assert all(call['returned'] == 0 for call in calls)
    if case in {'new', 'partial', 'repeat', 'route-default', 'route-unrelated', 'route-retry',
                'route-many-unrelated', 'route-multiple-safe'}:
        assert_success(result)
        assert marker.exists()
    else:
        assert result.returncode != 0
        expected = {
            'missing-port': 'cannot prune or repair unrelated resources',
            'wrong-port-vlan': 'cannot prune or repair unrelated resources',
            'foreign-port': 'conflicting VLAN membership',
            'wrong-address': 'conflicting ownership or settings',
            'wrong-owner': 'conflicting ownership or settings',
            'wrong-vni': 'conflicting ownership or settings',
            'subnet-collision': 'overlaps another live host interface',
            'legacy-bridge': 'cannot prune or repair unrelated resources',
        }
        if case.startswith('wg-'):
            # WireGuard observations and assertion arguments are deliberately censored.
            assert 'censored' in result.stdout
            expected_task = ('Require the existing appliance single peer and valid IPv4 prefixes'
                             if case in {'wg-invalid', 'wg-empty'} else
                             'Reject stretches overlapping the appliance live WireGuard prefixes')
            assert expected_task in result.stdout
        else:
            assert expected.get(case, 'overlaps an existing appliance route') in result.stdout
        assert not marker.exists()


@pytest.mark.parametrize('case', [
    'new', 'partial', 'repeat', 'interrupted-save', 'multiple', 'conflict', 'readonly',
    'implicit-local', 'missing-workload', 'multihoming', 'missing-remote-appliance',
])
def test_existing_frr_tasks_preserve_other_vnis_and_always_save_approved_additions(tmp_path, case):
    """Exercise the real task conditions with recording native CLI boundaries."""
    tasks = yaml.safe_load((ROOT / 'ansible/roles/evpn_frr/tasks/main.yml').read_text())
    fixture = yaml.safe_dump(tasks).replace('ansible.builtin.command:', 'test.native.command:')
    fixture = fixture.replace('ansible.builtin.template:', 'test.native.command:')
    collection = tmp_path / 'collections/ansible_collections/test/native/plugins'
    (collection / 'action').mkdir(parents=True)
    (collection / 'modules').mkdir()
    (collection / 'modules/command.py').write_text('# native command boundary\n')
    (collection / 'action/command.py').write_text('''
import json, os
from pathlib import Path
from ansible.plugins.action import ActionBase
class ActionModule(ActionBase):
    def run(self, tmp=None, task_vars=None):
        args = self._task.args.get('argv', [])
        if 'write memory' in args:
            Path(os.environ['FRR_COMMANDS']).write_text(json.dumps(args))
        output = task_vars['frr_running_fixture'] if 'show running-config' in args else '{}'
        return {'rc': 0, 'stdout': output, 'stdout_lines': output.splitlines(), 'changed': False}
''')
    def block(vlan, partial=False, conflict=False, both=False, implicit_local=False):
        vni = 10000 + vlan
        lines = [f'  vni {vni}', f'   rd 10.44.44.1:{vni}']
        if not implicit_local:
            lines += [f'   route-target {"both" if both else "import"} 65001:{vni}']
        if not partial:
            if case != 'missing-workload':
                lines += [f'   route-target import 65003:{vni}']
            if case == 'multihoming':
                lines += [f'   route-target import 65004:{vni}']
            if not both:
                lines += [f'   route-target export 65001:{vni}']
            lines += ['   advertise-svi-ip']
        if conflict:
            lines += [f'   route-target import 666:{vni}']
        return '\n'.join(lines + ['  exit-vni'])
    running = 'router bgp 65001\n bgp router-id 10.44.44.1\n neighbor 10.44.44.2 remote-as 65002\n'
    running += block(100, implicit_local=case in {
        'implicit-local', 'missing-workload', 'multihoming', 'missing-remote-appliance'}) + '\n'
    if case in {'partial', 'repeat', 'interrupted-save', 'conflict'}:
        running += block(300, partial=case == 'partial', conflict=case == 'conflict', both=case == 'repeat') + '\n'
    if case == 'implicit-local':
        running += block(300, implicit_local=True) + '\n'
    addition = {'vlan': 300, 'name': 'new', 'subnet': '192.0.2.0/24', 'onprem_gateway': '192.0.2.1'}
    play = tmp_path / 'test.yml'
    (tmp_path / 'tasks.yml').write_text(fixture)
    play.write_text(yaml.safe_dump([{'hosts': 'localhost', 'connection': 'local', 'gather_facts': False,
        'vars': {'evpn_add_stretch': True, 'evpn_validate_only': case == 'readonly',
                 'evpn_requested_stretch': addition,
                 'evpn_stretch_additions': [addition, dict(addition, vlan=400)] if case == 'multiple' else [addition],
                 'stretches': [dict(addition, vlan=100), addition] + ([dict(addition, vlan=400)] if case == 'multiple' else []),
                 'bgp': {'onprem_asn': 65001, 'infra_asn': 65002, 'workload_asn': 65003},
                 'tunnel': {'type': 'wireguard', 'onprem_ip': '10.44.44.1', 'cloud_ip': '10.44.44.2'},
                 'evpn_frr_config_template': 'frr-onprem-appliance.conf.j2',
                 'ansible_parent_role_paths': [str(ROOT / 'ansible/roles/evpn_onprem_appliance')],
                 '_evpn_onprem_appliance_state': {'stdout': yaml.safe_dump({'interfaces': [{'profile-name': 'ega-vlan-300'}]})},
                 'frr_running_fixture': running},
        'tasks': [{'ansible.builtin.include_tasks': 'tasks.yml'}]}]))
    inventory = tmp_path / 'inventory.yml'
    appliances = {'localhost': {'bgp': {'onprem_asn': 65001}}}
    if case in {'multihoming', 'missing-remote-appliance'}:
        appliances['other-appliance'] = {'bgp': {'onprem_asn': 65004}}
    inventory.write_text(yaml.safe_dump({'all': {'children': {'onprem_appliances': {'hosts': appliances}}}}))
    commands = tmp_path / 'commands.json'
    env = os.environ | {'ANSIBLE_HOME': str(tmp_path / 'home'), 'ANSIBLE_LOCAL_TEMP': str(tmp_path / 'tmp'),
        'ANSIBLE_LOG_PATH': '/dev/null', 'ANSIBLE_COLLECTIONS_PATH': str(tmp_path / 'collections'),
        'FRR_COMMANDS': str(commands)}
    result = subprocess.run(['ansible-playbook', '-i', str(inventory), str(play)], env=env, cwd=tmp_path,
                            capture_output=True, text=True, timeout=25)
    if case in {'conflict', 'missing-workload', 'missing-remote-appliance'}:
        assert result.returncode != 0
        assert 'An existing VNI has missing or conflicting settings' in result.stdout
        assert not commands.exists()
        return
    assert_success(result)
    if case == 'readonly':
        assert not commands.exists()
    else:
        argv = json.loads(commands.read_text())
        assert 'vni 10300' in argv and 'vni 10100' not in argv
        assert '--reload' not in argv and '--overwrite' not in argv
        assert argv[-2:] == ['-c', 'write memory']
        if case == 'multiple':
            assert 'vni 10400' in argv
        # Includes a retry whose live settings exist but previous save was interrupted.
        assert 'rd 10.44.44.1:10300' in argv
        assert 'route-target import 65003:10300' in argv


@pytest.mark.parametrize('case', [
    'inventory', 'baseline', 'extra-vars', 'baseline-extra-vars', 'multiple',
    'health-normal', 'health-additive', 'health-validation', 'health-fabric-only', 'prehealth-workload-false',
])
def test_canonical_health_scope_excludes_pending_vnis_only_during_additive_validation(tmp_path, case):
    """Run the canonical entrypoint; record only the real health task's selected VNIs."""
    standalone_health = case.startswith('health-')
    plays = load(ROOT / ('ansible/playbooks/health_check.yml' if standalone_health else 'ansible/playbooks/deploy.yml'))
    for play in plays:
        if standalone_health:
            play['gather_facts'] = False
        for task in play.get('tasks', []):
            if 'ansible.builtin.pause' in task:
                task['ansible.builtin.pause']['seconds'] = 0
    (tmp_path / 'deploy.yml').write_text(yaml.safe_dump(plays))
    (tmp_path / 'validate_inputs.yml').write_text((ROOT / 'ansible/playbooks/validate_inputs.yml').read_text())
    (tmp_path / 'preflight.yml').write_text((ROOT / 'ansible/playbooks/preflight.yml').read_text())
    (tmp_path / 'health_check.yml').write_text((ROOT / 'ansible/playbooks/health_check.yml').read_text())
    roles = tmp_path / 'roles'
    for name in ['evpn_cloud_infra', 'evpn_onprem_appliance', 'evpn_monitoring', 'evpn_preflight']:
        tasks = roles / name / 'tasks'
        tasks.mkdir(parents=True)
        (tasks / 'main.yml').write_text('[]\n')
        (tasks / 'validate.yml').write_text('[]\n')
        (tasks / 'preflight.yml').write_text('[]\n')
        (tasks / 'health_check.yml').write_text('[]\n')
    health = next(task for task in load(ROOT / 'ansible/roles/evpn_onprem_appliance/tasks/health_check.yml')
                  if task['name'] == 'HEALTH: Per-stretch checks')
    check = next(task for task in health['block'] if task['name'] == 'HEALTH [onprem]: remote VTEP present per VNI')
    # Replace the host command only; keep the production block scope, loop and host condition.
    for field in ['ansible.builtin.shell', 'register', 'failed_when', 'changed_when']:
        check.pop(field)
    marker = tmp_path / 'health-scope'
    check['ansible.builtin.lineinfile'] = {
        'path': str(marker), 'create': True, 'mode': '0600',
        'line': "{{ 'pre' if evpn_validate_only | default(false) | bool else 'post' }}:{{ item.vlan }}",
    }
    (roles / 'evpn_onprem_appliance/tasks/health_check.yml').write_text(yaml.safe_dump([health]))
    (roles / 'evpn_cloud_infra/tasks/health_check.yml').write_text(yaml.safe_dump([{
        'ansible.builtin.assert': {'that': 'evpn_health_check_workload | bool'},
        'when': 'evpn_validate_only | default(false) | bool',
    }]))
    old = {'vlan': 100, 'name': 'old', 'subnet': '198.51.100.0/24',
           'onprem_gateway': '198.51.100.1', 'cloud_gateway': '198.51.100.2'}
    addition = dict(old, vlan=300, name='new', subnet='192.0.2.0/24',
                    onprem_gateway='192.0.2.1', cloud_gateway='192.0.2.2')
    additions = [addition, dict(addition, vlan=400)] if case == 'multiple' else [addition]
    target = [old, *additions]
    variables = {
        'ansible_connection': 'local', 'ansible_become': False, 'evpn_add_stretch': True,
        'evpn_health_check_workload': case not in {'health-fabric-only', 'prehealth-workload-false'},
        'evpn_requested_stretch': addition, 'stretches': target,
        'tunnel': {'type': 'wireguard', 'cloud_ip': '10.44.44.2', 'onprem_ip': '10.44.44.1'},
    }
    if case in {'baseline', 'baseline-extra-vars'}:
        variables['evpn_existing_stretches'] = [old]
    if case == 'multiple':
        variables['evpn_stretch_additions'] = additions
    if standalone_health:
        del variables['evpn_requested_stretch']
        if case != 'health-additive':
            del variables['evpn_add_stretch']
        if case == 'health-validation':
            variables['evpn_validate_only'] = True
    extra = tmp_path / 'extra.yml'
    extra.write_text(yaml.safe_dump({'stretches': variables.pop('stretches')} if 'extra-vars' in case else {}))
    inventory = tmp_path / 'inventory.yml'
    inventory.write_text(yaml.safe_dump({'all': {'vars': variables, 'children': {
        'onprem_appliances': {'hosts': {'appliance': {}}},
    }}}))
    env = os.environ | {'ANSIBLE_HOME': str(tmp_path / 'home'), 'ANSIBLE_LOCAL_TEMP': str(tmp_path / 'tmp'),
                        'ANSIBLE_REMOTE_TEMP': str(tmp_path / 'remote'), 'ANSIBLE_LOG_PATH': '/dev/null'}
    result = subprocess.run(['ansible-playbook', '-i', str(inventory), str(tmp_path / 'deploy.yml'),
                             '-e', '@' + str(extra)], cwd=tmp_path, env=env,
                            capture_output=True, text=True, timeout=30)
    assert_success(result)
    if case == 'health-fabric-only':
        assert not marker.exists()
        return
    prefix = 'pre' if case == 'health-validation' else 'post'
    expected = [f'{prefix}:{item["vlan"]}' for item in target]
    assert marker.read_text().splitlines() == (expected if standalone_health else ['pre:100'])


@pytest.mark.parametrize('operation,declared', [
    ('deploy', False), ('deploy', True), ('health_check', False), ('health_check', True),
])
def test_regular_collection_playbooks_keep_static_and_discovered_peers(tmp_path, operation, declared):
    """Run canonical entrypoints with real discovery/FRR rendering and isolated host-task boundaries."""
    import shutil

    playbooks = tmp_path / 'playbooks'
    playbooks.mkdir()
    for name in ['deploy', 'health_check', 'validate_inputs', 'preflight']:
        plays = load(ROOT / f'ansible/playbooks/{name}.yml')
        # Keep the actual entrypoint/control flow, shortening only its BGP wait.
        for play in plays:
            for task in play.get('tasks', []):
                if 'ansible.builtin.pause' in task:
                    task['ansible.builtin.pause']['seconds'] = 0
        (playbooks / f'{name}.yml').write_text(yaml.safe_dump(plays))
    roles = tmp_path / 'roles'
    for name in ['evpn_cloud_infra', 'evpn_onprem_appliance', 'evpn_monitoring', 'evpn_preflight']:
        tasks = roles / name / 'tasks'
        tasks.mkdir(parents=True)
        (tasks / 'main.yml').write_text('[]\n')
        (tasks / 'validate.yml').write_text('[]\n')
        (tasks / 'preflight.yml').write_text('[]\n')
        (tasks / 'health_check.yml').write_text('[]\n')
    infra = roles / 'evpn_cloud_infra/tasks'
    shutil.copy2(ROLE / 'tasks/discover_peers.yml', infra / 'discover_peers.yml')
    shutil.copy2(ROLE / 'tasks/onprem_peers.yml', infra / 'onprem_peers.yml')
    render = tmp_path / 'relay.conf'
    (infra / 'main.yml').write_text(yaml.safe_dump([
        *[task for task in load(ROLE / 'tasks/main.yml') if task['name'] in {
            'Resolve the on-prem peers', 'Discover OCP frr-k8s workload peers'}],
        {'name': 'Render the actual relay template at the isolated mutation boundary',
         'ansible.builtin.copy': {'dest': str(render), 'mode': '0600',
          'content': "{{ lookup('ansible.builtin.template', '" + str(ROLE / 'templates/frr-infra-relay.conf.j2') + "') }}"}},
    ]))
    for role in ['evpn_cloud_infra', 'evpn_onprem_appliance']:
        health = [*[task for task in load(ROOT / f'ansible/roles/{role}/tasks/health_check.yml') if task['name'] in {
                      'Resolve relay on-prem peers', 'Discover OCP frr-k8s workload peers'}],
                  {'ansible.builtin.assert': {'that': ["groups['cloud_workload'] == ['workload']",
                                                      "hostvars['workload'].private_ip == '192.0.2.30'",
                                                      'awx_job_id is not defined',
                                                      'aap_evpn_approved_stretch is not defined']}}]
        (roles / role / 'tasks/health_check.yml').write_text(yaml.safe_dump(health))
    plugins = tmp_path / 'collections/ansible_collections/kubernetes/core/plugins'
    (plugins / 'action').mkdir(parents=True)
    (plugins / 'modules').mkdir()
    (plugins / 'modules/k8s_info.py').write_text('# read-only Kubernetes fixture\n')
    marker = tmp_path / 'api-called'
    (plugins / 'action/k8s_info.py').write_text("""
import os
from pathlib import Path
from ansible.plugins.action import ActionBase
class ActionModule(ActionBase):
    def run(self, tmp=None, task_vars=None):
        assert not {'host', 'api_key', 'validate_certs'} & self._task.args.keys()
        assert self._task.args['namespace'] == 'fixture-frr'
        assert self._task.args['label_selectors'] == ['app=fixture-frr']
        Path(os.environ['PEER_API_MARKER']).touch()
        return {'changed': False, 'resources': [
            {'spec': {'nodeName': 'workload'}, 'status': {'hostIP': '192.0.2.30'}}]}
""")
    inventory = tmp_path / 'inventory.yml'
    inventory.write_text(yaml.safe_dump({'all': {'vars': {
        'ansible_connection': 'local', 'ansible_become': False,
        'frr_kubernetes_namespace': 'fixture-frr', 'frr_kubernetes_label': 'app=fixture-frr',
        'bgp': {'onprem_asn': 65001, 'infra_asn': 65002, 'workload_asn': 65003},
        'private_ip': '198.51.100.10', 'tunnel': {'type': 'wireguard', 'onprem_ip': '192.0.2.1'},
        '_evpn_cloud_infra_onprem_peers': [{'ip': '192.0.2.1', 'asn': 65001, 'name': 'appliance', 'bfd': False}],
    }, 'children': {
        'cloud_infra': {'hosts': {'relay': {}}},
        'onprem_appliances': {'hosts': {'appliance': {}}},
        'cloud_workload': {'hosts': {'workload': {'private_ip': '192.0.2.30'}} if declared else {}},
    }}}))
    env = {k: v for k, v in os.environ.items() if not k.startswith(('K8S_AUTH_', 'AAP_', 'CONTROLLER_'))}
    env.update(ANSIBLE_HOME=str(tmp_path / 'home'), ANSIBLE_LOCAL_TEMP=str(tmp_path / 'tmp'),
               ANSIBLE_REMOTE_TEMP=str(tmp_path / 'remote'),
               ANSIBLE_LOG_PATH='/dev/null', ANSIBLE_ROLES_PATH=str(roles),
               ANSIBLE_COLLECTIONS_PATH=str(tmp_path / 'collections'), PEER_API_MARKER=str(marker))
    result = subprocess.run(['ansible-playbook', '-i', str(inventory), str(playbooks / f'{operation}.yml')],
                            env=env, cwd=tmp_path, capture_output=True, text=True, timeout=45)
    assert_success(result)
    assert marker.exists() is (not declared)
    if operation == 'deploy':
        assert 'neighbor 192.0.2.30 remote-as 65003' in render.read_text()
    else:
        assert 'changed=0' in result.stdout


@pytest.mark.parametrize('case', [
    'same', 'added', 'removed', 'address', 'saved-match', 'saved-comments',
    'saved-mismatch', 'saved-multiple-peers', 'saved-duplicate-key', 'saved-key-outside-peer',
    'saved-missing-allowed-ips', 'saved-duplicate-allowed-ips', 'saved-indented-allowed-ips',
    'saved-allowed-ips-outside-peer',
])
def test_collection_add_stretch_preserves_live_and_saved_peers_before_writes(tmp_path, case):
    """Real additive guards reject topology/config drift before any of the three writers."""
    plugins = tmp_path / 'collections/ansible_collections/test/native/plugins'
    (plugins / 'action').mkdir(parents=True)
    (plugins / 'modules').mkdir()
    (plugins / 'modules/command.py').write_text('# host-command boundary\n')
    (plugins / 'action/command.py').write_text("""
import base64, json, os
from pathlib import Path
from ansible.plugins.action import ActionBase
class ActionModule(ActionBase):
    def run(self, tmp=None, task_vars=None):
        args = self._task.args
        if 'src' in args:
            assert args['src'] == '/etc/wireguard/wg0.conf'
            return {'changed': False, 'content': base64.b64encode(Path(os.environ['WG_SAVED_CONFIG']).read_bytes()).decode()}
        if args.get('argv', [])[-1:] == ['show running-config']:
            peers = ['192.0.2.30']
            case = os.environ['PEER_TOPOLOGY_CASE']
            if case == 'added': peers += ['192.0.2.31']
            elif case == 'removed': peers = []
            elif case == 'address': peers = ['192.0.2.31']
            output = '\\n'.join(' neighbor ' + ip + ' remote-as 65003' for ip in peers)
        elif args.get('argv') == ['wg', 'show', 'wg0', 'allowed-ips']:
            output = 'fixture-key 192.0.2.1/32,198.51.100.0/24'
        elif args.get('argv') == ['ip', '-j', '-4', 'route', 'show', 'table', 'main']:
            output = '[]'
        else:
            argv = args.get('argv', [])
            if argv[:2] == ['wg', 'set']: operation = 'live-allowed-ips'
            elif argv[:3] == ['ip', 'route', 'add']: operation = 'route'
            elif args.get('path') == '/etc/wireguard/wg0.conf': operation = 'saved-config'
            else: return {'failed': True, 'msg': 'Unexpected command or writer'}
            path = Path(os.environ['WG_WRITES'])
            writes = json.loads(path.read_text()) if path.exists() else []
            path.write_text(json.dumps(writes + [operation]))
            output = ''
        return {'changed': False, 'rc': 0, 'stdout': output, 'stdout_lines': output.splitlines()}
""")
    tasks = tmp_path / 'routing.yml'
    recorded = load(ROLE / 'tasks/add_stretch_wireguard.yml')

    def record_commands(items):
        import shlex

        for task in items:
            if 'ansible.builtin.command' in task:
                command = task.pop('ansible.builtin.command')
                task['test.native.command'] = {'argv': shlex.split(command)} if isinstance(command, str) else command
            for module in ['ansible.builtin.slurp', 'ansible.builtin.lineinfile']:
                if module in task:
                    task['test.native.command'] = task.pop(module)
            for key in ['block', 'rescue', 'always']:
                record_commands(task.get(key, []))

    record_commands(recorded)
    tasks.write_text(yaml.safe_dump(recorded))
    saved = '[Interface]\nPrivateKey = SYNTHETIC-PRIVATE-KEY\n[Peer]\nPublicKey = fixture-key\nAllowedIPs = 192.0.2.1/32, 198.51.100.0/24\n'
    if case == 'saved-mismatch':
        saved = saved.replace('fixture-key', 'other-key')
    elif case == 'saved-multiple-peers':
        saved += '[Peer]\nPublicKey = other-key\nAllowedIPs = 203.0.113.0/24\n'
    elif case == 'saved-duplicate-key':
        saved += 'PublicKey = other-key\n'
    elif case == 'saved-key-outside-peer':
        saved = saved.replace('PublicKey = fixture-key\n', '').replace('[Interface]\n', '[Interface]\nPublicKey = fixture-key\n')
    elif case == 'saved-comments':
        saved = '# [Peer]\n# PublicKey = ignored\n' + saved.replace('[Peer]', '[Peer] # saved peer').replace('fixture-key', 'fixture-key # comment')
    elif case == 'saved-missing-allowed-ips':
        saved = saved[:saved.index('AllowedIPs')]
    elif case == 'saved-duplicate-allowed-ips':
        saved += ' AllowedIPs = 203.0.113.0/24\n'
    elif case == 'saved-indented-allowed-ips':
        saved = saved.replace('AllowedIPs', ' AllowedIPs')
    elif case == 'saved-allowed-ips-outside-peer':
        saved = saved.replace('[Peer]\n', 'AllowedIPs = 192.0.2.1/32\n[Peer]\n')
        saved = saved[:saved.rindex('AllowedIPs')]
    config = tmp_path / 'wg0.conf'
    config.write_text(saved)
    writes = tmp_path / 'writes.json'
    addition = {'subnet': '203.0.113.0/24'}
    play = tmp_path / 'preflight.yml'
    play.write_text(yaml.safe_dump([{
        'hosts': 'relay', 'connection': 'local', 'gather_facts': False,
        'vars': {'evpn_validate_only': not case.startswith('saved-'), 'bgp': {'workload_asn': 65003},
                 'tunnel': {'onprem_ip': '192.0.2.1'},
                 'stretches': [{'subnet': '198.51.100.0/24'}, addition], 'evpn_requested_stretch': addition},
        'tasks': [{'ansible.builtin.include_tasks': str(tasks)}],
    }]))
    inventory = tmp_path / 'hosts.yml'
    inventory.write_text(yaml.safe_dump({'all': {'children': {
        'cloud_infra': {'hosts': {'relay': {}}},
        'cloud_workload': {'hosts': {'workload': {'private_ip': '192.0.2.30'}}},
    }}}))
    env = os.environ | {'ANSIBLE_HOME': str(tmp_path / 'home'), 'ANSIBLE_LOCAL_TEMP': str(tmp_path / 'tmp'),
                        'ANSIBLE_LOG_PATH': '/dev/null', 'ANSIBLE_COLLECTIONS_PATH': str(tmp_path / 'collections'),
                        'PEER_TOPOLOGY_CASE': case, 'WG_SAVED_CONFIG': str(config), 'WG_WRITES': str(writes)}
    result = subprocess.run(['ansible-playbook', '-i', str(inventory), str(play)], env=env,
                            cwd=tmp_path, capture_output=True, text=True, timeout=30)
    assert 'SYNTHETIC-PRIVATE-KEY' not in result.stdout + result.stderr
    operations = json.loads(writes.read_text()) if writes.exists() else []
    if case in {'same', 'saved-match', 'saved-comments', 'saved-indented-allowed-ips'}:
        assert_success(result)
        assert operations == ([] if case == 'same' else ['live-allowed-ips', 'route', 'saved-config'])
        if case == 'same':
            assert 'changed=0' in result.stdout
    else:
        assert result.returncode != 0
        assert not operations
        if case.startswith('saved-'):
            assert 'Require the saved WireGuard peer to match the live peer' in result.stdout
        else:
            assert 'Add-Stretch cannot change relay workload neighbors' in result.stdout
