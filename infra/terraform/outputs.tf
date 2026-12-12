output "bucket" {
  value = aws_s3_bucket.data.bucket
}

output "ecr_repository_url" {
  value = aws_ecr_repository.app.repository_url
}

output "secret_id" {
  value = aws_secretsmanager_secret.anthropic.name
}

output "function_name" {
  value = local.deploy_lambda ? aws_lambda_function.app[0].function_name : "(jeszcze nie wdrożona: brak image_tag)"
}

output "try_it" {
  description = "Polecenia do przetestowania wdrożenia."
  value       = <<-EOT
    aws s3 cp ../../data/samples/tickets.csv s3://${aws_s3_bucket.data.bucket}/incoming/tickets.csv
    aws logs tail /aws/lambda/${local.name} --follow
    aws s3 cp s3://${aws_s3_bucket.data.bucket}/results/tickets.jsonl -
  EOT
}
