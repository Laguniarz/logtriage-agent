data "aws_caller_identity" "current" {}

locals {
  name          = var.project
  input_prefix  = "incoming/"
  output_prefix = "results/"
  deploy_lambda = var.image_tag != ""
}

# ---------------- S3: wejście (incoming/) i wyniki (results/) ----------------

resource "aws_s3_bucket" "data" {
  bucket_prefix = "${local.name}-"
  force_destroy = true # projekt demonstracyjny: terraform destroy usuwa też pliki
}

resource "aws_s3_bucket_public_access_block" "data" {
  bucket                  = aws_s3_bucket.data.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_server_side_encryption_configuration" "data" {
  bucket = aws_s3_bucket.data.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

resource "aws_s3_bucket_lifecycle_configuration" "data" {
  bucket = aws_s3_bucket.data.id
  rule {
    id     = "expire-old-files"
    status = "Enabled"
    filter {}
    expiration {
      days = var.retention_days
    }
  }
}

# Tylko połączenia szyfrowane (HTTPS) do bucketu.
resource "aws_s3_bucket_policy" "tls_only" {
  bucket = aws_s3_bucket.data.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Sid       = "DenyInsecureTransport"
      Effect    = "Deny"
      Principal = "*"
      Action    = "s3:*"
      Resource  = [aws_s3_bucket.data.arn, "${aws_s3_bucket.data.arn}/*"]
      Condition = { Bool = { "aws:SecureTransport" = "false" } }
    }]
  })
  depends_on = [aws_s3_bucket_public_access_block.data]
}

# ---------------- ECR: rejestr obrazu Lambdy ----------------

resource "aws_ecr_repository" "app" {
  name                 = local.name
  image_tag_mutability = "IMMUTABLE" # tag zawsze wskazuje ten sam obraz
  force_delete         = true

  image_scanning_configuration {
    scan_on_push = true # skan podatności przy każdym pushu
  }
}

resource "aws_ecr_lifecycle_policy" "app" {
  repository = aws_ecr_repository.app.name
  policy = jsonencode({
    rules = [{
      rulePriority = 1
      description  = "Trzymaj 5 ostatnich obrazów"
      selection = {
        tagStatus   = "any"
        countType   = "imageCountMoreThan"
        countNumber = 5
      }
      action = { type = "expire" }
    }]
  })
}

# ---------------- Secrets Manager: klucz API Anthropic ----------------
# Terraform tworzy tylko "pojemnik" na sekret. Wartość wpisujesz poleceniem aws CLI
# (patrz README w tym katalogu), więc klucz nigdy nie trafia do kodu ani do terraform.tfstate.

resource "aws_secretsmanager_secret" "anthropic" {
  name                    = "${local.name}/anthropic-api-key"
  recovery_window_in_days = 0 # demo: pozwala od razu usunąć i odtworzyć sekret
}

# ---------------- IAM: rola Lambdy z minimalnymi uprawnieniami ----------------

resource "aws_iam_role" "lambda" {
  name = "${local.name}-lambda"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "lambda.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })
}

resource "aws_iam_role_policy" "lambda" {
  name = "${local.name}-lambda"
  role = aws_iam_role.lambda.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid      = "ReadInput"
        Effect   = "Allow"
        Action   = "s3:GetObject"
        Resource = "${aws_s3_bucket.data.arn}/${local.input_prefix}*"
      },
      {
        Sid      = "WriteResults"
        Effect   = "Allow"
        Action   = "s3:PutObject"
        Resource = "${aws_s3_bucket.data.arn}/${local.output_prefix}*"
      },
      {
        Sid      = "ReadApiKey"
        Effect   = "Allow"
        Action   = "secretsmanager:GetSecretValue"
        Resource = aws_secretsmanager_secret.anthropic.arn
      },
      {
        Sid      = "WriteLogs"
        Effect   = "Allow"
        Action   = ["logs:CreateLogStream", "logs:PutLogEvents"]
        Resource = "${aws_cloudwatch_log_group.lambda.arn}:*"
      },
    ]
  })
}

# ---------------- Lambda ----------------

resource "aws_cloudwatch_log_group" "lambda" {
  name              = "/aws/lambda/${local.name}"
  retention_in_days = var.retention_days
}

resource "aws_lambda_function" "app" {
  count = local.deploy_lambda ? 1 : 0

  function_name = local.name
  role          = aws_iam_role.lambda.arn
  package_type  = "Image"
  image_uri     = "${aws_ecr_repository.app.repository_url}:${var.image_tag}"
  architectures = ["x86_64"]
  memory_size   = 512
  timeout       = 300 # 5 min: plik z 50 incydentami na Haiku mieści się z zapasem

  environment {
    variables = {
      ANTHROPIC_SECRET_ARN    = aws_secretsmanager_secret.anthropic.arn
      LOGTRIAGE_MODEL         = var.model
      LOGTRIAGE_PROMPT        = "v2"
      LOGTRIAGE_EFFORT        = "low"
      LOGTRIAGE_MAX_INCIDENTS = tostring(var.max_incidents_per_file)
    }
  }

  depends_on = [aws_cloudwatch_log_group.lambda, aws_iam_role_policy.lambda]
}

resource "aws_lambda_permission" "s3" {
  count = local.deploy_lambda ? 1 : 0

  statement_id   = "AllowS3Invoke"
  action         = "lambda:InvokeFunction"
  function_name  = aws_lambda_function.app[0].function_name
  principal      = "s3.amazonaws.com"
  source_arn     = aws_s3_bucket.data.arn
  source_account = data.aws_caller_identity.current.account_id
}

# Wyzwalacz tylko dla incoming/. Wyniki idą do results/, więc Lambda nie wywoła samej siebie.
resource "aws_s3_bucket_notification" "incoming" {
  count  = local.deploy_lambda ? 1 : 0
  bucket = aws_s3_bucket.data.id

  lambda_function {
    lambda_function_arn = aws_lambda_function.app[0].arn
    events              = ["s3:ObjectCreated:*"]
    filter_prefix       = local.input_prefix
  }

  depends_on = [aws_lambda_permission.s3]
}

# ---------------- Budżet: e-mail, gdy koszty AWS rosną ----------------
# Uwaga: to budżet całego konta AWS. Koszt API Claude jest rozliczany przez Anthropic,
# więc limit wydatków trzeba ustawić także w console.anthropic.com.

resource "aws_budgets_budget" "monthly" {
  name         = "${local.name}-monthly"
  budget_type  = "COST"
  limit_amount = tostring(var.monthly_budget_usd)
  limit_unit   = "USD"
  time_unit    = "MONTHLY"

  notification {
    comparison_operator        = "GREATER_THAN"
    threshold                  = 80
    threshold_type             = "PERCENTAGE"
    notification_type          = "ACTUAL"
    subscriber_email_addresses = [var.alert_email]
  }

  notification {
    comparison_operator        = "GREATER_THAN"
    threshold                  = 100
    threshold_type             = "PERCENTAGE"
    notification_type          = "FORECASTED"
    subscriber_email_addresses = [var.alert_email]
  }
}
