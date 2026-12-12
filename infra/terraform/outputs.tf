output "image_tag" {
  description = "Image tag the Lambda runs (empty before the first deploy)."
  value       = var.image_tag
}

output "bucket" {
  value = aws_s3_bucket.data.bucket
}

output "ecr_repository_url" {
  value = aws_ecr_repository.app.repository_url
}

output "secret_id" {
  value = aws_secretsmanager_secret.anthropic.name
}

output "failed_events_queue" {
  description = "Events the Lambda could not process after a retry."
  value       = aws_sqs_queue.failed.url
}

output "function_name" {
  value = local.deploy_lambda ? aws_lambda_function.app[0].function_name : "(not deployed yet: image_tag is empty)"
}

output "try_it" {
  description = "Commands to test the deployment."
  value       = <<-EOT
    aws s3 cp data/samples/tickets.csv s3://${aws_s3_bucket.data.bucket}/incoming/tickets.csv
    aws logs tail /aws/lambda/${local.name} --follow
    aws s3 cp s3://${aws_s3_bucket.data.bucket}/results/tickets.jsonl -
  EOT
}
