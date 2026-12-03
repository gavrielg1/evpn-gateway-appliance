"""Offline CaC contracts and real Ansible key tasks with synthetic boundaries.

No test contacts AAP, Kubernetes, or managed gateway hosts. Synthetic keys and
Secret state stay in pytest's private temporary directories, never in artifacts.
"""

import base64
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
CAC = ROOT / 'ansible/extensions/cac'
EE = ROOT / 'ansible/extensions/ee/production'
ROLE = ROOT / 'ansible/roles/evpn_cloud_infra'


def load(path):
    return yaml.safe_load(path.read_text())


@pytest.mark.parametrize('path', [
    CAC / 'requirements.yml', CAC / 'vars/user_inputs.yml', CAC / 'tasks/inventory-local.yml',
    CAC / 'vars/lifecycle.yml', CAC / 'configure.yml', CAC / 'playbooks/deploy.yml',
    CAC / 'playbooks/health-check.yml', CAC / 'playbooks/validate-targets.yml', EE / 'execution-environment.yml',
    EE / 'requirements.yml', ROLE / 'meta/argument_specs.yml', ROLE / 'defaults/main.yml',
    ROLE / 'tasks/wireguard_keys.yml', ROLE / 'tasks/wireguard_keys_local.yml',
    ROLE / 'tasks/wireguard_keys_secret.yml', ROLE / 'tasks/wireguard_key_pair.yml',
])
def test_yaml_parses(path):
    assert isinstance(load(path), (dict, list))


def test_only_two_existing_canonical_playbooks_are_exposed():
    jobs = load(CAC / 'vars/lifecycle.yml')['cac_job_templates']
    assert {job['operation'] for job in jobs} == {'deploy', 'health-check'}
    assert {job['playbook'] for job in jobs} == {
        'ansible/extensions/cac/playbooks/deploy.yml', 'ansible/extensions/cac/playbooks/health-check.yml'}
    for job in jobs:
        assert (ROOT / job['playbook']).is_file()
        assert job['ask_limit_on_launch'] is False
        assert job['survey_enabled'] is (job['operation'] == 'deploy')
        assert ('survey_spec' in job) is (job['operation'] == 'deploy')
        assert job['webhook_service'] == ''


def test_created_resource_names_are_not_consumer_inputs():
    inputs = load(CAC / 'vars/user_inputs.yml')
    assert not any(name in inputs for name in [
        'aap_deploy_template_name', 'aap_health_template_name', 'aap_day1_workflow_name',
        'aap_day2_workflow_name', 'aap_health_schedule_name', 'aap_deploy_survey_name',
        'aap_day1_approval_name', 'aap_day2_approval_name',
    ])
    assert 'aap_deploy_defaults' not in inputs
    survey = load(CAC / 'vars/lifecycle.yml')['cac_deploy_survey']
    assert all(q['required'] and 'default' not in q for q in survey['spec'])
    assert {item['name'] for item in load(CAC / 'vars/lifecycle.yml')['cac_job_templates']} == {
        'EVPN Gateway - Deploy', 'EVPN Gateway - Health-Check'}


def test_workflow_graphs_are_success_only_and_approval_gated():
    data = load(CAC / 'vars/lifecycle.yml')
    jobs = {job['name'] for job in data['cac_job_templates']}
    assert len(data['cac_workflows']) == 1
    workflow = data['cac_workflows'][0]
    assert workflow['name'] == 'EVPN Gateway - Deploy Workflow'
    nodes = {node['identifier']: node for node in workflow['nodes']}
    assert set(nodes) == {'approval', 'deploy'}
    assert nodes['approval']['success_nodes'] == ['deploy']
    assert nodes['approval']['approval_node']['name'] == 'Approve EVPN deployment'
    for node in nodes.values():
        assert ('approval_node' in node) != ('unified_job_template' in node)
        assert not node.get('failure_nodes') and not node.get('always_nodes')
        if 'unified_job_template' in node:
            assert node['unified_job_template'] in jobs
        for edge in ['success_nodes', 'failure_nodes', 'always_nodes']:
            assert set(node.get(edge, [])) <= nodes.keys()


def test_rbac_uses_native_controller_content_types():
    data = load(CAC / 'vars/lifecycle.yml')
    for grant in data['cac_rbac'] + data['cac_rbac_absent']:
        for target in grant['assignment_objects']:
            assert target['type'] in {'awx.jobtemplate', 'awx.workflowjobtemplate'}
            assert target['organization'] == '{{ aap_organization }}'


def requirement_lines(path):
    return {line.strip() for line in path.read_text().splitlines()
            if line.strip() and not line.lstrip().startswith('#')}


def test_production_ee_has_only_product_and_canonical_runtime_dependencies():
    definition = load(EE / 'execution-environment.yml')
    assert definition['version'] == 3
    assert 'ee-minimal-rhel9' in definition['images']['base_image']['name']
    assert ('ENV ANSIBLE_ROLES_PATH=/usr/share/ansible/collections/ansible_collections/'
            'network/evpn_gateway/roles') in definition['additional_build_steps']['append_final']
    collections = load(EE / 'requirements.yml')['collections']
    dependencies = {item['name']: item['version'] for item in collections if 'version' in item}
    assert dependencies == load(ROOT / 'ansible/galaxy.yml')['dependencies']
    assert [item['name'] for item in collections if item.get('type') == 'file'] == [
        '_collection/network-evpn_gateway.tar.gz']
    assert not any(item['name'] in {'ansible.platform', 'ansible.controller'} for item in collections)
    python = requirement_lines(EE / 'requirements.txt')
    assert python == requirement_lines(ROOT / 'ansible/requirements.txt')
    assert {'boto3', 'botocore', 'netaddr>=0.10.1', 'kubernetes>=24.2.0', 'PyYAML>=3.11', 'jsonpatch'} <= python
    assert 'wireguard-tools [platform:rpm]' in requirement_lines(EE / 'bindep.txt')
    assert 'extensions' in load(ROOT / 'ansible/galaxy.yml')['build_ignore']


def test_secret_tasks_keep_private_data_out_of_logs_and_use_optimistic_versioning():
    block = load(ROLE / 'tasks/wireguard_keys_secret.yml')[0]
    assert block['no_log'] is True
    assert block['diff'] is False
    persist = next(task for task in block['block'] if task['name'].startswith('Persist changed'))
    assert 'resourceVersion' in persist['kubernetes.core.k8s']['definition']['metadata']
    for task in load(ROLE / 'tasks/wireguard_key_pair.yml'):
        assert task['no_log'] is True


WG_SCRIPT = '''#!/usr/bin/python3
import base64, hashlib, os, pathlib, sys
root = pathlib.Path(os.environ['WG_TEST_ROOT'])
counter = root / 'generations'
if sys.argv[1] == 'genkey':
    count = int(counter.read_text()) if counter.exists() else 0
    counter.write_text(str(count + 1))
    print(base64.b64encode(os.urandom(32)).decode())
elif sys.argv[1] == 'pubkey':
    print(base64.b64encode(hashlib.sha256(sys.stdin.read().strip().encode()).digest()).decode())
else:
    raise SystemExit(1)
'''

K8S_ACTION = '''
import json, os
from pathlib import Path
from ansible.plugins.action import ActionBase
class ActionModule(ActionBase):
    def run(self, tmp=None, task_vars=None):
        if os.environ.get('KUBERNETES_SERVICE_HOST'):
            assert self._task.args['host'] == 'https://kubernetes.default.svc'
            assert self._task.args['api_key'] == 'synthetic-serviceaccount-token'
            assert self._task.args['ca_cert'].endswith('/serviceaccount/ca.crt')
        path = Path(os.environ['WG_TEST_ROOT']) / 'secret.json'
        current = json.loads(path.read_text()) if path.exists() else None
        if self._task.action.endswith('k8s_info'):
            return {'changed': False, 'resources': [current] if current else []}
        desired = self._task.args['definition']
        if 'data' not in desired:
            if current:
                return {'changed': False}
            current = dict(desired)
            current['metadata'] = dict(desired['metadata'], resourceVersion='1')
            current['data'] = {}
        else:
            if (os.environ.get('WG_TEST_CONFLICT') == '1' or
                desired['metadata']['resourceVersion'] != current['metadata']['resourceVersion']):
                return {'failed': True, 'msg': 'resourceVersion conflict'}
            current = dict(desired)
            current['metadata'] = dict(desired['metadata'], resourceVersion=str(int(current['metadata']['resourceVersion']) + 1))
        path.write_text(json.dumps(current))
        path.chmod(0o600)
        return {'changed': True}
'''


@pytest.fixture
def key_runner(tmp_path):
    binary = tmp_path / 'bin'
    binary.mkdir()
    wg = binary / 'wg'
    wg.write_text(WG_SCRIPT)
    wg.chmod(0o700)
    collection = tmp_path / 'collections/ansible_collections/kubernetes/core/plugins'
    for kind in ['action', 'modules']:
        directory = collection / kind
        directory.mkdir(parents=True)
        for module in ['k8s', 'k8s_info']:
            (directory / (module + '.py')).write_text(K8S_ACTION if kind == 'action' else '# synthetic boundary\n')
    env = os.environ | {
        'PATH': str(binary) + ':' + os.environ.get('PATH', ''),
        'ANSIBLE_HOME': str(tmp_path / 'home'),
        'ANSIBLE_LOCAL_TEMP': str(tmp_path / 'ansible-tmp'),
        'ANSIBLE_REMOTE_TEMP': str(tmp_path / 'module-tmp'),
        'ANSIBLE_ROLES_PATH': str(ROOT / 'ansible/roles'),
        'ANSIBLE_COLLECTIONS_PATH': str(tmp_path / 'collections'),
        'ANSIBLE_NOCOLOR': '1', 'WG_TEST_ROOT': str(tmp_path),
    }
    env.pop('KUBERNETES_SERVICE_HOST', None)
    env.pop('ANSIBLE_LOG_PATH', None)
    serviceaccount = tmp_path / 'serviceaccount'
    serviceaccount.mkdir()
    (serviceaccount / 'token').write_text('synthetic-serviceaccount-token')
    (serviceaccount / 'ca.crt').write_text('synthetic-ca')
    calls = []

    def run(backend='openshift_secret', job=None, automatic=False, conflict=False):
        directory = tmp_path / (job or ('job-' + str(len(calls))))
        playbooks = directory / 'playbooks'
        playbooks.mkdir(parents=True, exist_ok=True)
        variables = {'wg_keys_secret_namespace': 'test-runtime', 'ansible_python_interpreter': sys.executable}
        if not automatic:
            variables['wg_key_storage_backend'] = backend
        playbook = [{'name': 'Exercise key storage only', 'hosts': 'localhost', 'connection': 'local',
                     'gather_facts': False, 'vars': variables, 'tasks': [
                         {'name': 'Run the actual key entry point', 'ansible.builtin.include_role': {
                             'name': 'evpn_cloud_infra', 'tasks_from': 'wireguard_keys'}}]}]
        source = playbooks / 'keys.yml'
        source.write_text(yaml.safe_dump(playbook))
        run_env = env.copy()
        if automatic and backend == 'openshift_secret':
            run_env['KUBERNETES_SERVICE_HOST'] = 'unused.test.invalid'
            run_env['K8S_AUTH_HOST'] = 'https://unrelated-workload.invalid'
        if conflict:
            run_env['WG_TEST_CONFLICT'] = '1'
        result = subprocess.run(['ansible-playbook', '-i', 'localhost,', str(source),
                                 '-e', json.dumps({'_evpn_wg_serviceaccount_dir': str(serviceaccount)})],
                                env=run_env, cwd=ROOT, capture_output=True, text=True, timeout=45)
        calls.append(result)
        return result, directory

    return run, tmp_path


def assert_success(result):
    assert result.returncode == 0, result.stdout + result.stderr


def key_map(root):
    secret = json.loads((root / 'secret.json').read_text())
    return yaml.safe_load(base64.b64decode(secret['data']['keys.yml']))


def fingerprint(mapping):
    return hashlib.sha256(json.dumps(mapping, sort_keys=True).encode()).hexdigest()


def test_secret_identity_survives_fresh_execution_directories(key_runner):
    run, root = key_runner
    first, first_dir = run(automatic=True)
    assert_success(first)
    before = fingerprint(key_map(root))
    second, second_dir = run(automatic=True)
    assert_success(second)
    assert first_dir != second_dir
    assert fingerprint(key_map(root)) == before
    assert (root / 'generations').read_text() == '2'
    assert not (first_dir / '.wg-keys').exists()
    assert not (second_dir / '.wg-keys').exists()
    assert 'changed=0' in second.stdout
    assert all(value not in first.stdout + second.stdout for value in key_map(root).values())


def test_local_cache_behavior_and_permissions_are_preserved(key_runner):
    run, root = key_runner
    first, directory = run(backend='local_file', job='local', automatic=True)
    assert_success(first)
    cache = directory / '.wg-keys/keys.yml'
    before = hashlib.sha256(cache.read_bytes()).hexdigest()
    assert cache.stat().st_mode & 0o777 == 0o600
    assert cache.parent.stat().st_mode & 0o777 == 0o700
    second, _ = run(backend='local_file', job='local', automatic=True)
    assert_success(second)
    assert hashlib.sha256(cache.read_bytes()).hexdigest() == before
    assert (root / 'generations').read_text() == '2'
    assert not (root / 'secret.json').exists()


def test_missing_public_key_is_derived_without_rotating_private_keys(key_runner):
    run, root = key_runner
    result, _ = run()
    assert_success(result)
    original = key_map(root)
    secret = json.loads((root / 'secret.json').read_text())
    partial = dict(original)
    partial.pop('wg_server_public')
    secret['data']['keys.yml'] = base64.b64encode(yaml.safe_dump(partial).encode()).decode()
    (root / 'secret.json').write_text(json.dumps(secret))
    result, _ = run()
    assert_success(result)
    assert fingerprint(key_map(root)) == fingerprint(original)
    assert (root / 'generations').read_text() == '2'


@pytest.mark.parametrize('broken', ['missing-private', 'mismatched-public'])
def test_corrupt_identity_fails_without_overwriting_the_secret(key_runner, broken):
    run, root = key_runner
    result, _ = run()
    assert_success(result)
    keys = key_map(root)
    if broken == 'missing-private':
        keys.pop('wg_server_private')
    else:
        keys['wg_server_public'] = 'intentionally-invalid-test-public-key'
    secret = json.loads((root / 'secret.json').read_text())
    secret['data']['keys.yml'] = base64.b64encode(yaml.safe_dump(keys).encode()).decode()
    (root / 'secret.json').write_text(json.dumps(secret))
    before = hashlib.sha256((root / 'secret.json').read_bytes()).hexdigest()
    result, _ = run()
    assert result.returncode != 0
    assert hashlib.sha256((root / 'secret.json').read_bytes()).hexdigest() == before
    assert (root / 'generations').read_text() == '2'


def test_secret_write_conflict_stops_before_consuming_a_new_identity(key_runner):
    run, root = key_runner
    result, _ = run(conflict=True)
    assert result.returncode != 0
    assert json.loads((root / 'secret.json').read_text())['data'] == {}


CAC_ACTION = '''
import json, os
from pathlib import Path
from ansible.plugins.action import ActionBase
class ActionModule(ActionBase):
    def run(self, tmp=None, task_vars=None):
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
        if resource == 'organizations': return [{'id': 1}]
        if resource == 'instance_groups': return [{'id': 2, 'is_container_group': True, 'max_concurrent_jobs': 1}]
        if resource == 'execution_environments': return [{'id': 3, 'organization': 1, 'image': 'registry.example.invalid/ee@sha256:' + 'c'*64}]
        if resource == 'projects':
            return [{'id': 4, 'scm_branch': os.environ['CAC_TEST_AUTOMATION_REF'],
                     'scm_revision': os.environ['CAC_TEST_AUTOMATION_REVISION'],
                     'scm_update_on_launch': os.environ['CAC_TEST_AUTO_UPDATE'] == 'automation',
                     'status': 'successful', 'allow_override': False}]
        if resource == 'inventories': return [] if os.environ['CAC_TEST_SCENARIO'] == 'local-new' else [{'id': 5}]
        if resource.endswith('/playbooks/'):
            return [['ansible/playbooks/deploy.yml', 'ansible/playbooks/health-check.yml',
                     'ansible/playbooks/validate_inputs.yml', 'ansible/extensions/cac/playbooks/deploy.yml',
                     'ansible/extensions/cac/playbooks/health-check.yml',
                     'ansible/extensions/cac/playbooks/validate-targets.yml']]
        if resource == 'inventory_sources':
            if os.environ['CAC_TEST_SCENARIO'].startswith('local-'):
                return [{'id': 6}] if os.environ['CAC_TEST_SCENARIO'] == 'local-competing-source' else []
            if os.environ['CAC_TEST_SCENARIO'] == 'existing':
                raise RuntimeError('Existing mode must not resolve SCM sources')
            return [{'id': 6, 'source': 'scm', 'source_project': 7, 'update_on_launch': False}]
        if resource == 'projects/7/':
            return [{'scm_branch': os.environ['CAC_TEST_INVENTORY_REF'],
                     'scm_revision': os.environ['CAC_TEST_INVENTORY_REVISION'],
                     'scm_update_on_launch': os.environ['CAC_TEST_AUTO_UPDATE'] == 'inventory',
                     'status': 'successful'}]
        if resource == 'inventory_updates': return [{'status': 'successful', 'scm_revision': 'b'*40}]
        if resource == 'workflow_job_templates':
            name = kwargs['query_params']['name']
            scenario = os.environ['CAC_TEST_SCENARIO']
            if (scenario in {'busy-approval', 'busy-queue'} and name == 'EVPN Gateway - Deploy Workflow') or (
                scenario == 'legacy-migration' and name.startswith('Prod Workflow - ')):
                return [{'id': 900, 'name': name, 'webhook_key': 'SYNTHETIC-KEY-MUST-NOT-APPEAR'}]
            return []
        if resource.endswith('/workflow_jobs/'):
            assert kwargs['query_params']['status__in'] == 'new,pending,waiting,running'
            scenario = os.environ['CAC_TEST_SCENARIO']
            if scenario in {'busy-approval', 'busy-queue'}:
                return [{'status': 'running' if scenario == 'busy-approval' else 'pending'}]
            return []
        if resource == 'job_templates':
            expected = {'busy-raw': 'EVPN Gateway - Deploy', 'busy-health': 'EVPN Gateway - Health-Check'}.get(os.environ['CAC_TEST_SCENARIO'])
            return [{'id': 901, 'name': expected}] if expected == kwargs['query_params']['name'] else []
        if resource.endswith('/jobs/'):
            assert kwargs['query_params']['status__in'] == 'new,pending,waiting,running'
            return [{'status': 'running'}] if os.environ['CAC_TEST_SCENARIO'] in {'busy-raw', 'busy-health'} else []
        if resource.endswith('/workflow_nodes/'): return []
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
    'team-collision', 'team-missing',
    'legacy-migration', 'busy-approval', 'busy-queue', 'busy-raw', 'busy-health',
    'automation-moved', 'inventory-moved',
    'automation-auto-update', 'inventory-auto-update',
    'existing', 'local-yaml', 'local-ini', 'local-ini-noextension', 'local-new', 'local-malformed',
    'local-empty', 'local-missing-file', 'local-competing-source',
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
    config = load(CAC / 'vars/user_inputs.yml')
    for name in ['organization', 'project', 'inventory', 'inventory_source', 'execution_environment',
                 'instance_group', 'machine_credential', 'operators_team', 'healthcheck_team', 'approvers_team', 'admins_team']:
        config['aap_' + name] = 'test_' + name
    config.update(aap_project_revision='a'*40, aap_inventory_revision='b'*40,
                  aap_execution_environment_image='registry.example.invalid/ee@sha256:' + 'c'*64,
                  wg_keys_secret_namespace='test-runtime', aap_webhook_service='github',
                  aap_inventory_mode='scm')
    if scenario == 'team-collision':
        config['aap_healthcheck_team'] = config['aap_operators_team']
    elif scenario == 'team-missing':
        config['aap_healthcheck_team'] = ''
    if scenario == 'fixed-names':
        # Obsolete inputs cannot prefill the UI or create hidden fallback values.
        config['aap_deploy_defaults'] = {'obsolete': 'must not become a launch value'}
        for name in ['deploy_template', 'health_template', 'day1_workflow', 'day2_workflow',
                     'health_schedule', 'deploy_survey', 'day1_approval', 'day2_approval']:
            config['aap_' + name + '_name'] = 'Custom ' + name
        config['aap_healthcheck_rrule'] = 'DTSTART:20300101T000000Z RRULE:FREQ=HOURLY;INTERVAL=1'
    if scenario == 'schedule-interval':
        config['aap_healthcheck_interval_minutes'] = 15
    elif scenario == 'schedule-disabled':
        config['aap_healthcheck_rrule'] = ''
    elif scenario == 'schedule-invalid':
        config['aap_healthcheck_interval_minutes'] = 0
    if scenario == 'existing':
        config.update(aap_inventory_mode='existing', aap_inventory_source='', aap_inventory_revision='')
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
        config.update(aap_inventory_mode='local_file', aap_inventory_file=str(inventory_file),
                      aap_inventory_source='', aap_inventory_revision='')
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
    successful = {'main', 'pinned', 'fixed-names', 'schedule-interval', 'schedule-disabled', 'legacy-migration', 'existing', 'local-yaml', 'local-ini', 'local-ini-noextension', 'local-new'}
    if scenario not in successful:
        assert result.returncode != 0
        assert not any(call['module'].startswith('ansible.controller.') for call in calls)
        if scenario.startswith('busy-'):
            assert 'Complete or cancel pending/running EVPN jobs and workflows' in result.stdout
        elif scenario == 'schedule-invalid':
            assert 'Set a positive integer health-check interval' in result.stdout
            assert not calls
        elif scenario in {'team-collision', 'team-missing'}:
            assert not calls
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
        assert inventory_calls[0]['variables'] == {'shared_setting': 'all-level',
            'bgp': {'infra_asn': 65100}, 'stretches': [{'vlan': 100, 'name': 'example'}]}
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
    jobs = [x['args'] for x in calls if x['module'] == 'ansible.controller.job_template']
    assert len(jobs) == 2
    deploy = next(job for job in jobs if job['name'] == 'EVPN Gateway - Deploy')
    health = next(job for job in jobs if job['name'] == 'EVPN Gateway - Health-Check')
    assert deploy['survey_enabled'] is True and deploy['survey_spec']['spec']
    assert deploy['survey_spec']['name'] == 'EVPN deployment parameters'
    assert health['survey_enabled'] is False and 'survey_spec' not in health
    questions = {q['variable']: q for q in deploy['survey_spec']['spec']}
    assert len(questions) == 11
    assert all(q['required'] and 'default' not in q for q in questions.values())
    assert set(deploy['extra_vars']) == {
        'wg_key_storage_backend', 'wg_keys_secret_name', 'wg_keys_secret_namespace'}
    assert questions['aap_survey_stretches']['type'] == 'textarea'
    for key in ['onprem_asn', 'infra_asn', 'workload_asn']:
        assert questions['aap_survey_' + key]['type'] == 'integer'
        assert questions['aap_survey_' + key]['max'] == 4294967295
    assert questions['aap_survey_transport']['choices'] == 'wireguard'
    workflows = [x['args'] for x in calls
                 if x['module'] == 'ansible.controller.workflow_job_template' and x['args']['state'] == 'present']
    assert {wf['name'] for wf in workflows} == {'EVPN Gateway - Deploy Workflow'}
    assert all(wf['survey_enabled'] and wf['survey_spec'] == deploy['survey_spec'] for wf in workflows)
    assert all(not item['ask_limit_on_launch'] and item['limit'] == '' for item in [*jobs, *workflows])
    assert all(not wf['ask_variables_on_launch'] for wf in workflows)
    assert all(wf['extra_vars'] == {} for wf in workflows)
    schedule = next(x['args'] for x in calls if x['module'] == 'ansible.controller.schedule')
    assert schedule['name'] == 'EVPN Gateway - Scheduled Health-Check'
    assert schedule['unified_job_template'] == 'EVPN Gateway - Health-Check'
    assert schedule['limit'] == '' and schedule['extra_data'] == {}
    assert schedule['state'] == ('absent' if scenario == 'schedule-disabled' else 'present')
    if scenario == 'schedule-disabled':
        assert 'rrule' not in schedule
    else:
        assert schedule['enabled'] is True
        expected_rule = ('DTSTART:20300101T000000Z RRULE:FREQ=HOURLY;INTERVAL=1' if scenario == 'fixed-names'
                         else 'DTSTART:20260101T000000Z RRULE:FREQ=MINUTELY;INTERVAL=' +
                         ('15' if scenario == 'schedule-interval' else '5'))
        assert schedule['rrule'] == expected_rule
    rbac_targets = {target['name'] for x in platform_calls
                    if x['module'] == 'ansible.platform.role_team_assignment'
                    for target in x['args']['assignment_objects']}
    assert rbac_targets == {'EVPN Gateway - Deploy', 'EVPN Gateway - Health-Check',
                            'EVPN Gateway - Deploy Workflow'}
    assignments = [x['args'] for x in platform_calls if x['module'] == 'ansible.platform.role_team_assignment']
    permissions = {
        state: {(a['team'], a['role_definition'], obj['name']) for a in assignments if a['state'] == state
                for obj in a['assignment_objects']}
        for state in ['present', 'absent']
    }
    assert not permissions['present'] & permissions['absent']
    health_team = config['aap_healthcheck_team']
    deploy_team = config['aap_operators_team']
    assert {x[1:] for x in permissions['present'] if x[0] == health_team} == {
        (config['aap_role_definitions']['job_execute'], 'EVPN Gateway - Health-Check')}
    assert {x[1:] for x in permissions['present'] if x[0] == deploy_team} == {
        (config['aap_role_definitions']['workflow_execute'], 'EVPN Gateway - Deploy Workflow')}
    assert (deploy_team, config['aap_role_definitions']['job_execute'], 'EVPN Gateway - Health-Check') in permissions['absent']
    assert (health_team, config['aap_role_definitions']['job_execute'], 'EVPN Gateway - Deploy') in permissions['absent']
    assert (health_team, config['aap_role_definitions']['workflow_execute'], 'EVPN Gateway - Deploy Workflow') in permissions['absent']
    assert all(job['webhook_service'] == '' for job in jobs)
    assert all(job['extra_vars']['wg_key_storage_backend'] == 'openshift_secret' for job in jobs)
    assert all(job['prevent_instance_group_fallback'] for job in jobs)
    assert all(not job['allow_simultaneous'] and job['job_slice_count'] == 1 for job in jobs)
    assert all(not wf['allow_simultaneous'] for wf in workflows)
    expected_inventory = 'EVPN Gateway - Inventory' if scenario.startswith('local-') else config['aap_inventory']
    assert all(job['inventory'] == expected_inventory for job in jobs)
    assert all(wf['inventory'] == expected_inventory for wf in workflows)
    retired = [x['args']['name'] for x in calls
               if x['module'] == 'ansible.controller.workflow_job_template' and x['args']['state'] == 'absent']
    assert set(retired) == ({'Prod Workflow - EVPN Gateway Day-1 Initial Deploy',
                             'Prod Workflow - EVPN Gateway Day-2 Reconfigure'} if scenario == 'legacy-migration' else set())
    nodes = [x['args'] for x in calls if x['module'] == 'ansible.controller.workflow_job_template_node']
    assert len(nodes) == 4  # approval and deploy, instantiated then linked
    assert all(not node['failure_nodes'] and not node['always_nodes'] for node in nodes)
    assert all(not ('approval_node' in node and 'unified_job_template' in node) for node in nodes)
    assert {node['approval_node']['name'] for node in nodes if 'approval_node' in node} == {
        'Approve EVPN deployment'}
    assert 'https://gateway.example.invalid/api/controller/v2/workflow_job_templates/' in result.stdout


@pytest.mark.parametrize('case', [
    'valid', 'literal-template', 'invalid-json', 'object', 'empty', 'string-vlan', 'unsupported-transport',
    'missing-all', 'missing-asn', 'blank-asn', 'blank-stretches', 'null-address',
    'inventory-mismatch', 'inventory-missing-state', 'inventory-host-mismatch', 'reordered-stretches',
])
def test_survey_adapter_maps_inputs_and_stops_invalid_requests_before_deploy(tmp_path, case):
    """Run the real adapter with a recording canonical-playbook boundary, no hosts/API."""
    import shutil

    source = tmp_path / 'ansible/extensions/cac/playbooks'
    source.mkdir(parents=True)
    shutil.copy2(CAC / 'playbooks/deploy.yml', source / 'deploy.yml')
    shutil.copy2(CAC / 'playbooks/validate-targets.yml', source / 'validate-targets.yml')
    canonical = tmp_path / 'ansible/playbooks'
    canonical.mkdir()
    marker = tmp_path / 'canonical-called'
    (canonical / 'deploy.yml').write_text(yaml.safe_dump([{
        'name': 'Record canonical deployment invocation only', 'hosts': 'cloud_infra:onprem_appliances',
        'gather_facts': False, 'connection': 'local', 'tasks': [
            {'name': 'Require normalized types at the canonical boundary', 'ansible.builtin.assert': {'that': [
                'bgp.onprem_asn is integer', 'tunnel.port is integer', 'stretches is sequence',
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
    }}}))
    # Synthetic user-entered UI answers; production configuration supplies none.
    model = {
        'stretches': [{'vlan': 100, 'name': 'configuration-test', 'subnet': '198.51.100.0/24',
                       'onprem_gateway': '198.51.100.1', 'cloud_gateway': '198.51.100.2'}],
        'bgp': {'onprem_asn': 65044, 'infra_asn': 65100, 'workload_asn': 65200, 'max_prefix': 1000},
        'tunnel': {'type': 'wireguard', 'mtu_mode': 'unsafe', 'onprem_ip': '10.44.44.1',
                   'cloud_ip': '10.44.44.2', 'network_cidr': '10.44.44.0/24', 'port': 51820},
    }
    if case == 'reordered-stretches':
        model['stretches'].append({'vlan': 200, 'name': 'second-stretch', 'subnet': '203.0.113.0/24',
                                   'onprem_gateway': '203.0.113.1', 'cloud_gateway': '203.0.113.2'})
    if case == 'literal-template':
        model['stretches'][0]['name'] = '{{ 7 * 7 }}'
    answers = {'aap_survey_stretches': json.dumps(model['stretches'])}
    for key, value in model['bgp'].items():
        answers['aap_survey_' + key] = str(value)
    for key, value in model['tunnel'].items():
        variable = {'type': 'transport', 'port': 'wireguard_port'}.get(key, key)
        answers['aap_survey_' + variable] = value
    if case in {'invalid-json', 'object', 'empty'}:
        answers['aap_survey_stretches'] = {'invalid-json': '[broken', 'object': '{}', 'empty': '[]'}[case]
    if case == 'unsupported-transport':
        answers['aap_survey_transport'] = 'ipsec'
    if case == 'string-vlan':
        answers['aap_survey_stretches'] = json.dumps([dict(model['stretches'][0], vlan='100')])
    if case == 'missing-all':
        answers = {}
    elif case == 'missing-asn':
        del answers['aap_survey_onprem_asn']
    elif case == 'blank-asn':
        answers['aap_survey_onprem_asn'] = ''
    elif case == 'blank-stretches':
        answers['aap_survey_stretches'] = '   '
    elif case == 'null-address':
        answers['aap_survey_onprem_ip'] = None
    saved_model = json.loads(json.dumps(model))
    if case == 'reordered-stretches':
        saved_model['stretches'].reverse()
    if case == 'inventory-mismatch':
        saved_model['bgp']['infra_asn'] = 65400
    elif case == 'inventory-missing-state':
        saved_model = {}
    inventory.write_text(yaml.safe_dump({'all': {'vars': saved_model, 'children': {
        'cloud_infra': {'hosts': {'relay': {'ansible_connection': 'local'}}},
        'onprem_appliances': {'hosts': {'appliance': {'ansible_connection': 'local'}}},
    }}}))
    if case == 'inventory-host-mismatch':
        data = yaml.safe_load(inventory.read_text())
        data['all']['children']['onprem_appliances']['hosts']['appliance']['bgp'] = dict(model['bgp'], infra_asn=65400)
        inventory.write_text(yaml.safe_dump(data))
    if case == 'literal-template':
        # Both reviewed inventory and UI answers carry literal text, not templates.
        inventory.write_text(inventory.read_text().replace(
            "name: '{{ 7 * 7 }}'", "name: !unsafe '{{ 7 * 7 }}'"))
    inputs = tmp_path / 'answers.json'
    if case == 'literal-template':
        # Controller marks survey text unsafe: embedded Jinja must stay data.
        inputs.write_text(yaml.safe_dump(answers).replace(
            'aap_survey_stretches: ', 'aap_survey_stretches: !unsafe ', 1))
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
    if case in {'valid', 'literal-template', 'reordered-stretches'}:
        assert_success(result)
        assert marker.exists()
        assert json.loads(artifacts.read_text()) == model
    else:
        assert result.returncode != 0
        assert not marker.exists()
        assert not artifacts.exists()


def test_native_rbac_target_lists_cover_every_enabled_operation():
    data = load(CAC / 'vars/lifecycle.yml')
    jobs = data['cac_job_templates']
    def names(targets):
        return {item['name'] for item in targets}
    assert names(data['cac_job_targets']) == names(jobs)
    assert names(data['cac_mutation_targets']) == {job['name'] for job in jobs if job['operation'] != 'health-check'}
    assert names(data['cac_health_targets']) == {job['name'] for job in jobs if job['operation'] == 'health-check'}
    assert names(data['cac_workflow_targets']) == names(data['cac_workflows'])
    grants = data['cac_rbac']
    assert not any(grant['role_definition'] == '{{ aap_role_definitions.job_execute }}' and
                   names(grant['assignment_objects']) & names(data['cac_mutation_targets']) for grant in grants)


@pytest.mark.parametrize('case', ['valid', 'empty', 'missing-relay', 'missing-appliance', 'overlap', 'duplicate-address'])
def test_health_scope_stops_false_green_jobs_before_the_canonical_boundary(tmp_path, case):
    """Real AAP wrapper/scope checks, recording health boundary, no managed hosts."""
    import shutil

    source = tmp_path / 'ansible/extensions/cac/playbooks'
    source.mkdir(parents=True)
    for name in ['health-check.yml', 'validate-targets.yml']:
        shutil.copy2(CAC / 'playbooks' / name, source / name)
    canonical = tmp_path / 'ansible/playbooks'
    canonical.mkdir()
    marker = tmp_path / 'health-called'
    (canonical / 'health-check.yml').write_text(yaml.safe_dump([{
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


def test_real_peer_discovery_reports_no_change_and_requires_a_peer(tmp_path):
    """Use actual Collection discovery/add_host with a synthetic read-only API."""
    plugins = tmp_path / 'collections/ansible_collections/kubernetes/core/plugins'
    (plugins / 'action').mkdir(parents=True)
    (plugins / 'modules').mkdir()
    (plugins / 'modules/k8s_info.py').write_text('# recording boundary\n')
    (plugins / 'action/k8s_info.py').write_text('''
import os
from ansible.plugins.action import ActionBase
class ActionModule(ActionBase):
    def run(self, tmp=None, task_vars=None):
        pods = [{'spec': {'nodeName': 'workload'}, 'status': {'hostIP': '192.0.2.30'}}]
        return {'changed': False, 'resources': [] if os.environ['EMPTY_PEERS'] == '1' else pods}
''')
    playbook = tmp_path / 'observe.yml'
    playbook.write_text(yaml.safe_dump([{
        'hosts': 'localhost', 'connection': 'local', 'gather_facts': False,
        'tasks': [
            {'name': 'Execute the real Collection discovery tasks',
             'ansible.builtin.include_tasks': str(ROLE / 'tasks/discover_peers.yml')},
            {'name': 'Require the observed peer in native in-memory inventory',
             'ansible.builtin.assert': {'that': ["groups['cloud_workload'] == ['workload']",
                                                "hostvars['workload'].private_ip == '192.0.2.30'"]}},
        ],
    }]))
    env = os.environ | {
        'ANSIBLE_COLLECTIONS_PATH': str(tmp_path / 'collections'),
        'ANSIBLE_HOME': str(tmp_path / 'home'), 'ANSIBLE_LOCAL_TEMP': str(tmp_path / 'tmp'),
        'ANSIBLE_REMOTE_TEMP': str(tmp_path / 'modules'), 'ANSIBLE_LOG_PATH': '/dev/null', 'ANSIBLE_NOCOLOR': '1',
    }
    for empty in ['0', '1']:
        result = subprocess.run(['ansible-playbook', '-i', 'localhost,', str(playbook)],
                                cwd=tmp_path, env=env | {'EMPTY_PEERS': empty},
                                capture_output=True, text=True, timeout=30)
        if empty == '0':
            assert_success(result)
            assert 'changed=0' in result.stdout
        else:
            assert result.returncode != 0
            assert 'No running frr-k8s pods' in result.stdout
