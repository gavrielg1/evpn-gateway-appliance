# EVPN Gateway runtime execution environment

This recipe installs the local `network.evpn_gateway` artifact and runtime
dependencies on Red Hat's AAP 2.7 `ee-minimal-rhel9:2.16` base. It retains the
base's supported Ansible Core and Runner. Administration Collections, Molecule
and `network.evpn_gateway_test` are not runtime dependencies.

The existing playbooks use short role names. The image sets `ANSIBLE_ROLES_PATH`
to the installed Collection's roles so Project-root launches resolve those names
without modifying the playbooks or relying on `ansible/ansible.cfg`. Keep this
runtime setting intact and verify resolution in the real AAP job environment.

## Build and publish

Prerequisites: Ansible Builder 3, Podman, ansible-galaxy, access to the Red Hat
base image and approved RPM repositories providing `wireguard-tools`. Authenticate
with `podman login registry.redhat.io` interactively. Do not copy Hub tokens,
registry auth files or private Ansible configuration into the build context.
For AAP 2.5/2.6, select and qualify the matching supported base through
`--build-arg EE_BASE_IMAGE=...`; do not assume the 2.7 image qualifies those versions.

From the repository root, stage only the runtime artifact and build inputs:

```bash
export EE_IMAGE='<YOUR_REGISTRY>/<YOUR_PROJECT>/evpn-gateway-ee:<REVIEWED_TAG>'
ee_definition="$PWD/ansible/extensions/ee/production"
ee_build_dir="$(mktemp -d)"
ansible-galaxy collection build ansible --output-path "$ee_build_dir"
mv "$ee_build_dir"/network-evpn_gateway-*.tar.gz "$ee_build_dir/network-evpn_gateway.tar.gz"
cp "$ee_definition"/execution-environment.yml "$ee_definition"/requirements.yml \
  "$ee_definition"/requirements.txt "$ee_definition"/bindep.txt "$ee_build_dir/"
sha256sum "$ee_build_dir/network-evpn_gateway.tar.gz"
cd "$ee_build_dir"
ansible-builder build --file execution-environment.yml --context context \
  --tag "$EE_IMAGE" --container-runtime podman
podman run --rm "$EE_IMAGE" ansible-galaxy collection list network.evpn_gateway
podman run --rm "$EE_IMAGE" wg --version
podman run --rm "$EE_IMAGE" python3 -c 'import netaddr, boto3, kubernetes, yaml, jsonpatch'
podman push --digestfile "$ee_build_dir/ee.digest" "$EE_IMAGE"
cat "$ee_build_dir/ee.digest"
```

Register the approved digest, not a mutable build tag, in the consumer-owned AAP
EE. Record the source revision, Collection version, artifact hash, base digest and
resolved Collection/Python/RPM versions. The repository's version is a development
version: do not overwrite an existing published release with changed contents.
The minimum dependency ranges are a build starting point; production promotion
requires a reviewed lock compatible with the selected Core/Python stream, a
digest-pinned base and real AAP/managed-host qualification. A successful build
alone does not establish those compatibility or availability guarantees.

## OpenShift internal registry

Use an existing image namespace and an enabled, trusted external registry route
when building outside the cluster. Ask the registry administrator for access if
the route is absent; this recipe does not change cluster registry configuration.

```bash
export IMAGE_NAMESPACE='<EXISTING_IMAGE_NAMESPACE>'
registry_host="$(oc get route default-route -n openshift-image-registry -o jsonpath='{.spec.host}')"
oc whoami -t | podman login "$registry_host" --username "$(oc whoami)" --password-stdin
podman tag "$EE_IMAGE" "$registry_host/$IMAGE_NAMESPACE/evpn-gateway-ee:<REVIEWED_TAG>"
podman push --digestfile "$ee_build_dir/ee.digest" \
  "$registry_host/$IMAGE_NAMESPACE/evpn-gateway-ee:<REVIEWED_TAG>"
```

Keep TLS verification enabled and trust the registry CA. Inside the cluster, AAP
can reference `image-registry.openshift-image-registry.svc:5000/<IMAGE_NAMESPACE>/evpn-gateway-ee@sha256:<DIGEST>`.
Authorize the execution namespace's pull identity for that image namespace and
configure its image-pull secrets. The Kubernetes credential used to create pods
and the job pod's ServiceAccount are separate identities; neither receives AAP
administration credentials from this image.
