# Vendored Ansible collections

The playbook uses `community.general.timezone`, `community.general.ufw` and `community.general.ini_file`. The inventory filtering library is a declared dependency of `community.general`.

| Collection | Version | Upstream source |
| --- | --- | --- |
| `community.general` | 14.1.0 | [cc76122](https://github.com/ansible-collections/community.general/tree/cc761228a823927e5e9e85a6d8b0683aa0269ddd) |
| `community.library_inventory_filtering_v1` | 1.1.5 | [5f70dd8](https://github.com/ansible-collections/community.library_inventory_filtering/tree/5f70dd8678885157cb186e8b64382a30cab3e12f) |

These archives were built with `ansible-galaxy collection build` from unmodified upstream release sources using Ansible Core 2.22.1. Their file lists and SHA-256 file hashes match the manifests shipped in Ansible 15.1.0. Each archive contains the upstream source and license notices, including `COPYING` and `LICENSES/`.

## Updating the archives

1. Select releases compatible with the Pi's Ansible Core. Check `meta/runtime.yml` and the dependencies in `galaxy.yml` for each release.
2. From the repository root, run `ansible-galaxy collection build /path/to/clean/release --output-path ansible/vendor` for each updated collection. Record the new versions and source commits above.
3. Remove superseded archives and update [requirements.yml](../requirements.yml). Use [local files](https://docs.ansible.com/projects/ansible/latest/collections_guide/collections_installing.html#installing-a-collection-from-source-files) with paths relative to the `ansible/` working directory.
4. After verifying the releases, run `(cd ansible && shasum -a 256 vendor/*.tar.gz > vendor/SHA256SUMS)`. Commit the archives and checksums together.
5. Run `make deps`, `make lint` and `make test`. The test container starts with Ansible Core and installs the vendored collections.
