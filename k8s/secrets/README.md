# Static Sealed Secrets (optional)

The default setup does not need this folder: `deploy_sealed_secrets.yml` creates every runtime secret on the cluster.

Use it only if you want to manage the secrets as `SealedSecret` files. They are encrypted for one cluster's key and cannot be decrypted anywhere else, so git ignores everything here except this README.

## Secrets to seal

| Secret | Namespaces |
| --- | --- |
| `minio-root` | `ml-platform`, `ml-data`, `ml-training`, `ml-serving` |
| `grafana-admin` | `monitoring` |
| `chameleon-nip-tls` | `ml-platform`, `monitoring`, `ml-serving`, `zulip` |

## Steps

1. Install the controller and `kubeseal`: see [k8s/addons/sealed-secrets](../addons/sealed-secrets/README.md).
2. Seal each secret into this folder and list the files in a `kustomization.yaml`.
3. Run `kubectl apply -k k8s/secrets/`, or set `APPLY_STATIC_SEALED_SECRETS=true` before running `infra/run-ansible`.

If you rebuild the cluster, seal them again with the new key.
