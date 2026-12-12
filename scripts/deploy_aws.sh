#!/usr/bin/env bash
# Deploys LogTriage to AWS: infrastructure (Terraform) + Lambda image (ECR).
# Needs: terraform, aws CLI (logged in: aws sts get-caller-identity), docker or podman.
# Usage: ./scripts/deploy_aws.sh        (from the repository root)
set -euo pipefail

TF_DIR="infra/terraform"
ENGINE="$(command -v docker || command -v podman)"
TAG="$(git rev-parse --short HEAD)-$(date +%Y%m%d%H%M%S)"

terraform -chdir="$TF_DIR" init -input=false
# On a redeploy keep the running image in step 1, so the Lambda is not removed meanwhile.
CURRENT_TAG="$(terraform -chdir="$TF_DIR" output -raw image_tag 2>/dev/null || true)"

echo "==> 1/4 Base infrastructure (S3, ECR, secret, IAM, SQS, budget)"
terraform -chdir="$TF_DIR" apply -input=false -auto-approve -var image_tag="$CURRENT_TAG"

REPO_URL="$(terraform -chdir="$TF_DIR" output -raw ecr_repository_url)"
REGISTRY="${REPO_URL%%/*}"
REGION="$(echo "$REGISTRY" | cut -d. -f4)"

echo "==> 2/4 Logging in to ECR ($REGISTRY)"
aws ecr get-login-password --region "$REGION" | "$ENGINE" login --username AWS --password-stdin "$REGISTRY"

echo "==> 3/4 Building and pushing $REPO_URL:$TAG"
if "$ENGINE" --version 2>/dev/null | grep -qi podman; then
  "$ENGINE" build --platform linux/amd64 --format docker -f Dockerfile.lambda -t "$REPO_URL:$TAG" .
else
  # --provenance=false: Lambda does not accept manifest lists with buildx attestations
  docker build --platform linux/amd64 --provenance=false -f Dockerfile.lambda -t "$REPO_URL:$TAG" .
fi
"$ENGINE" push "$REPO_URL:$TAG"

echo "==> 4/4 Lambda and S3 trigger"
terraform -chdir="$TF_DIR" apply -input=false -auto-approve -var image_tag="$TAG"

echo
terraform -chdir="$TF_DIR" output -raw try_it
