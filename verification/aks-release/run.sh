#!/usr/bin/env bash
# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

# Exercise the exported Jenkinsfile against real Deployments without an Azure tenant.
set -euo pipefail
work=$(mktemp -d)
export KUBECONFIG="$work/kubeconfig"
controller=aks-release-jenkins
registry=aks-release-registry
cluster=aks-release
cleanup() {
  docker logs --tail 60 "$controller" 2>/dev/null || true
  if [[ -d "$work/results" ]]; then
    cp -a "$work/results" "${RUNNER_TEMP:-/tmp}/aks-release-results"
  fi
  docker rm -f "$controller" "$registry" >/dev/null 2>&1 || true
  kind delete cluster --name "$cluster"
  rm -rf "$work"
}
trap cleanup EXIT
mkdir -p "$work"/{image,results,bin}
chmod 755 "$work"
chmod 777 "$work/results"
python3 verification/aks-release/fixture.py export "$work"
kind create cluster --name "$cluster" --wait 120s
docker run -d --name "$registry" --network kind -p 127.0.0.1::5000 registry:2.8.3
port=$(docker port "$registry" 5000/tcp | cut -d: -f2)
repository="localhost:$port/ci/aks-probe"
for node in $(kind get nodes --name "$cluster"); do
  hosts="/etc/containerd/certs.d/localhost:$port"
  docker exec "$node" mkdir -p "$hosts"
  printf '[host."http://%s:5000"]\n  capabilities = ["pull", "resolve"]\n' "$registry" |
    docker exec -i "$node" tee "$hosts/hosts.toml" >/dev/null
done
CGO_ENABLED=0 go build -o "$work/image/probe" verification/aks-release/probe.go
cat > "$work/image/Dockerfile" <<'DOCKER'
FROM scratch
ARG version
LABEL org.opencontainers.image.version=$version
COPY probe /probe
ENTRYPOINT ["/probe"]
DOCKER
images=()
for version in stable candidate; do
  docker build --build-arg "version=$version" -t "$repository:$version" "$work/image"
  docker push "$repository:$version"
  images+=("$(docker image inspect --format '{{index .RepoDigests 0}}' "$repository:$version")")
done
[[ "${images[0]}" != "${images[1]}" ]]
openssl genpkey -algorithm EC -pkeyopt ec_paramgen_curve:prime256v1 -out "$work/sign.pem"
openssl pkey -in "$work/sign.pem" -pubout -out "$work/public.pem"
# Only ephemeral fixture credentials are exposed to the disposable controller.
chmod 644 "$work/sign.pem"
python3 verification/aks-release/fixture.py prepare "$work" "${images[@]}"
cp "$(command -v kubectl)" "$work/bin/kubectl"
cat > "$work/bin/az" <<'SH'
#!/bin/sh
set -eu
[ "$#" = 12 ] && [ "$1 $2 $3 $4 $5 $6 $7 $8 $9" = 'aks get-credentials --subscription 00000000-0000-0000-0000-000000000000 --resource-group payments-platform --name payments-aks --format' ] &&
[ "${10} ${11} ${12}" = "exec --file $KUBECONFIG" ] || exit 1
case "${STAGE_NAME:-}" in
  'Promote reviewed release') role=promote ;;
  *) role=canary ;;
esac
cp "/fixture/$role.kubeconfig" "$KUBECONFIG"
SH
cat > "$work/bin/kubelogin" <<'SH'
#!/bin/sh
[ "$#" = 5 ] && [ "$1 $2 $3 $4 $5" = "convert-kubeconfig --login azurecli --kubeconfig $KUBECONFIG" ]
SH
chmod +x "$work/bin/"*
docker build -t aks-release-jenkins-base flow-adapter-jenkins/src/runtimeTest
docker build -t aks-release-controller -f - "$work/bin" <<'DOCKER'
FROM aks-release-jenkins-base
USER root
RUN apt-get update && apt-get install -y --no-install-recommends python3 openssl && rm -rf /var/lib/apt/lists/*
RUN for job in approve reject drift probe; do git config --system --add safe.directory "/fixture/$job/.git"; git config --system --add safe.directory "/fixture/$job"; done
COPY . /usr/local/bin/
USER jenkins
DOCKER
docker run -d --name "$controller" --network host --user 1000:1000 \
  -e AKS_RELEASE_APPROVERS=release-reviewers -e SBOM_PUBLIC_KEY=/fixture/public.pem \
  -e JAVA_OPTS='-Djenkins.install.runSetupWizard=false -Dhudson.plugins.git.GitSCM.ALLOW_LOCAL_CHECKOUT=true' \
  -v "$work:/fixture:ro" -v "$work/results:/results:rw" \
  -v "$PWD/verification/aks-release/controller.groovy:/usr/share/jenkins/ref/init.groovy.d/aks.groovy:ro" \
  aks-release-controller
python3 verification/aks-release/fixture.py observe "$work" "${images[@]}"
