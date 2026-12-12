# AWS deployment

Architecture: a file with logs or tickets uploaded to `s3://<bucket>/incoming/` triggers
a Lambda (container image from ECR), which classifies the incidents through the Claude API
and writes the result to `results/<name>.jsonl`. The API key lives in AWS Secrets Manager.

```mermaid
flowchart LR
    U[User / system] -->|aws s3 cp| IN[S3 incoming/]
    IN -->|ObjectCreated| L[Lambda: logtriage]
    SM[Secrets Manager: API key] -->|GetSecretValue| L
    L -->|HTTPS| C[Claude API]
    L --> OUT[S3 results/]
    L --> CW[CloudWatch Logs]
    L -.->|failed after retry| Q[SQS: failed events]
```

## Steps

```bash
cp infra/terraform/terraform.tfvars.example infra/terraform/terraform.tfvars   # set alert_email
aws sts get-caller-identity                    # check that you are logged in
./scripts/deploy_aws.sh                        # infrastructure + image + Lambda

# API key into Secrets Manager (not saved in bash history or in tfstate)
read -rsp "Key: " K && aws secretsmanager put-secret-value \
  --secret-id logtriage/anthropic-api-key --secret-string "$K"; unset K; echo

# test (terraform output try_it prints these commands too)
aws s3 cp data/samples/tickets.csv s3://$(terraform -chdir=infra/terraform output -raw bucket)/incoming/tickets.csv
aws logs tail /aws/lambda/logtriage --since 5m
```

Clean-up: `terraform -chdir=infra/terraform destroy -var alert_email=x@example.com`

## Security and costs

- The API key is not in the code, the image, the Lambda environment or `terraform.tfstate`.
- The Lambda role may only: read `incoming/*`, read and write `results/*` (to check whether a
  file was already processed), read one secret, write logs and send to the failed-events queue.
- Bucket: no public access, encryption, HTTPS only, files deleted after 14 days.
- The Lambda reacts only to `incoming/` and writes to `results/`, so it cannot trigger itself.
- At most 50 incidents per file and an AWS budget with an e-mail alert. Set a separate
  spending limit for the API in console.anthropic.com.
- Estimated cost at low traffic: Lambda, S3 and SQS fit in the free tier, Secrets Manager
  about $0.40/month, ECR a few cents a month ($0.10 per GB). Classification on Haiku:
  about $0.0004 per incident.

## Resilience

- An S3 event can arrive twice. The result carries the input file's `source-etag` in its
  metadata, so a repeat for the same file is skipped without any API calls.
- 30 s before the timeout the Lambda stops taking new incidents and writes a partial result
  (unprocessed ones get `"skipped": "time budget"`). A partial result does not block a retry.
- A failed invocation is retried once, then the event goes to an SQS queue
  (free tier: one million requests a month). To inspect it:

```bash
QUEUE=$(terraform -chdir=infra/terraform output -raw failed_events_queue)
aws sqs get-queue-attributes --queue-url "$QUEUE" --attribute-names ApproximateNumberOfMessages
aws sqs receive-message --queue-url "$QUEUE" --max-number-of-messages 1
```

The Lambda runs classification only. The agent needs more time and costs ~200 times more
per incident, so it is meant to run on demand (`logtriage auto` / `triage`), not on every upload.
