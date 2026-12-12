#!/usr/bin/env bash
# Wdrożenie LogTriage w AWS: infrastruktura (Terraform) + obraz Lambdy (ECR).
# Wymaga: terraform, aws CLI (zalogowane: aws sts get-caller-identity), docker lub podman.
# Użycie: ./scripts/deploy_aws.sh        (z głównego katalogu repo)
set -euo pipefail

TF_DIR="infra/terraform"
ENGINE="$(command -v docker || command -v podman)"
TAG="$(git rev-parse --short HEAD)-$(date +%Y%m%d%H%M%S)"

echo "==> 1/4 Infrastruktura bez Lambdy (S3, ECR, sekret, IAM, budżet)"
terraform -chdir="$TF_DIR" init -input=false
terraform -chdir="$TF_DIR" apply -input=false -auto-approve -var image_tag=""

REPO_URL="$(terraform -chdir="$TF_DIR" output -raw ecr_repository_url)"
REGISTRY="${REPO_URL%%/*}"
REGION="$(echo "$REGISTRY" | cut -d. -f4)"

echo "==> 2/4 Logowanie do ECR ($REGISTRY)"
aws ecr get-login-password --region "$REGION" | "$ENGINE" login --username AWS --password-stdin "$REGISTRY"

echo "==> 3/4 Budowanie i wysyłka obrazu $REPO_URL:$TAG"
if "$ENGINE" --version 2>/dev/null | grep -qi podman; then
  "$ENGINE" build --platform linux/amd64 --format docker -f Dockerfile.lambda -t "$REPO_URL:$TAG" .
else
  # --provenance=false: Lambda nie przyjmuje list manifestów z atestacjami buildx
  docker build --platform linux/amd64 --provenance=false -f Dockerfile.lambda -t "$REPO_URL:$TAG" .
fi
"$ENGINE" push "$REPO_URL:$TAG"

echo "==> 4/4 Lambda i wyzwalacz S3"
terraform -chdir="$TF_DIR" apply -input=false -auto-approve -var image_tag="$TAG"

echo
terraform -chdir="$TF_DIR" output -raw try_it
