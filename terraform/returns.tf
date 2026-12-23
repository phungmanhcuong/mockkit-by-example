# Returning goods: claim -> receipt -> decision -> refund workflow -> stock, news, figures. The code is src/returns.

variable "payment_url" {
  description = "Base address of the payment provider's API, without a slash at the end."
  type        = string

  validation {
    condition     = can(regex("^https://.*[^/]$", var.payment_url))
    error_message = "Use an https:// address without a slash at the end."
  }
}

variable "partner" {
  description = "The logistics partner's role, the external id agreed on, and the bucket in the partner's account."
  type        = object({ role_arn = string, external_id = string, bucket = string })
}

locals {
  returns = {
    claims = {
      timeout = 10
      environment = {
        CLAIMS_TABLE      = aws_dynamodb_table.returns["claims"].name
        ORDERS_TABLE      = aws_dynamodb_table.orders.name
        DOCUMENTS_BUCKET  = aws_s3_bucket.documents.bucket
        RECEIPTS_BUCKET   = aws_s3_bucket.receipts.bucket
        STATE_MACHINE_ARN = local.workflow_arn
      }
    }
    scan = {
      timeout = 30
      environment = {
        TEXTS_TOPIC_ARN   = aws_sns_topic.returns["texts"].arn
        TEXTRACT_ROLE_ARN = aws_iam_role.textract.arn
      }
    }
    decide = {
      timeout = 60
      environment = {
        CLAIMS_TABLE      = aws_dynamodb_table.returns["claims"].name
        STATE_MACHINE_ARN = local.workflow_arn
        NEWS_TOPIC_ARN    = aws_sns_topic.returns["news"].arn
      }
    }
    refund = {
      timeout = 60
      environment = {
        CLAIMS_TABLE   = aws_dynamodb_table.returns["claims"].name
        PAYMENT_URL    = var.payment_url
        PAYMENT_SECRET = aws_secretsmanager_secret.payment.name
      }
    }
    webhook = {
      timeout = 10
      environment = {
        CLAIMS_TABLE   = aws_dynamodb_table.returns["claims"].name
        WEBHOOK_KEY    = aws_kms_external_key.webhook.arn
        NEWS_TOPIC_ARN = aws_sns_topic.returns["news"].arn
      }
    }
    restock = {
      timeout = 30
      environment = {
        CLAIMS_TABLE = aws_dynamodb_table.returns["claims"].name
        STOCK_TABLE  = aws_dynamodb_table.returns["stock"].name
      }
    }
    undo = {
      timeout = 60
      environment = {
        CLAIMS_TABLE   = aws_dynamodb_table.returns["claims"].name
        PAYMENT_URL    = var.payment_url
        PAYMENT_SECRET = aws_secretsmanager_secret.payment.name
      }
    }
    tell = {
      timeout = 30
      environment = {
        NEWS_TOPIC_ARN = aws_sns_topic.returns["news"].arn
        FIGURES_STREAM = aws_kinesis_stream.figures.name
      }
    }
    mail = {
      timeout = 30
      environment = {
        MAIL_FROM = var.mail_from
        MAIL_TO   = var.mail_to
      }
    }
    partner = {
      timeout = 60
      environment = {
        PARTNER_ROLE_ARN    = var.partner.role_arn
        PARTNER_EXTERNAL_ID = var.partner.external_id
        PARTNER_BUCKET      = var.partner.bucket
      }
    }
    figures = {
      timeout     = 60
      environment = { FIGURES_TABLE = aws_dynamodb_table.returns["figures"].name }
    }
  }

  # written out: the functions need the workflow's name, and the workflow needs the functions
  workflow_arn = "arn:aws:states:${var.region}:${data.aws_caller_identity.me.account_id}:stateMachine:${var.name}-refund"

  assume = { for service in ["lambda", "states", "textract"] : service => jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Action    = "sts:AssumeRole"
      Principal = { Service = "${service}.amazonaws.com" }
    }]
  }) }
}

# --- functions

resource "aws_cloudwatch_log_group" "returns" {
  for_each          = local.returns
  name              = "/aws/lambda/${var.name}-returns-${each.key}"
  retention_in_days = var.log_days
}

resource "aws_iam_role" "returns" {
  for_each           = local.returns
  name               = "${var.name}-returns-${each.key}"
  assume_role_policy = local.assume["lambda"]
}

resource "aws_iam_role_policy" "returns" {
  for_each = local.returns
  name     = "app"
  role     = aws_iam_role.returns[each.key].id

  policy = templatefile("${path.module}/policies/returns/${each.key}.json.tftpl", {
    claims_arn         = aws_dynamodb_table.returns["claims"].arn
    stock_arn          = aws_dynamodb_table.returns["stock"].arn
    figures_arn        = aws_dynamodb_table.returns["figures"].arn
    orders_arn         = aws_dynamodb_table.orders.arn
    documents_arn      = aws_s3_bucket.documents.arn
    receipts_arn       = aws_s3_bucket.receipts.arn
    news_arn           = aws_sns_topic.returns["news"].arn
    workflow_arn       = local.workflow_arn
    textract_role_arn  = aws_iam_role.textract.arn
    payment_secret_arn = aws_secretsmanager_secret.payment.arn
    webhook_key_arn    = aws_kms_external_key.webhook.arn
    figures_stream_arn = aws_kinesis_stream.figures.arn
    partner_role_arn   = var.partner.role_arn
    partner_queue_arn  = aws_sqs_queue.partner.arn
    failures_arn       = aws_sqs_queue.failures.arn
    log_group_arn      = aws_cloudwatch_log_group.returns[each.key].arn
    mail_identity_arn  = "arn:aws:ses:${var.region}:${data.aws_caller_identity.me.account_id}:identity/*"
  })
}

resource "aws_lambda_function" "returns" {
  for_each         = local.returns
  function_name    = "${var.name}-returns-${each.key}"
  role             = aws_iam_role.returns[each.key].arn
  handler          = "returns.${each.key}.handler"
  runtime          = "python3.13"
  architectures    = ["arm64"]
  memory_size      = 256
  timeout          = each.value.timeout
  filename         = var.package
  source_code_hash = filebase64sha256(var.package)

  environment {
    variables = each.value.environment
  }

  depends_on = [aws_cloudwatch_log_group.returns, aws_iam_role_policy.returns]
}

resource "aws_lambda_function_event_invoke_config" "returns" {
  for_each               = toset(["scan", "decide", "mail"])
  function_name          = aws_lambda_function.returns[each.key].function_name
  maximum_retry_attempts = 2

  destination_config {
    on_failure {
      destination = aws_sqs_queue.failures.arn
    }
  }
}

# --- data

resource "aws_dynamodb_table" "returns" {
  for_each     = { claims = "id", stock = "pk", figures = "pk" }
  name         = "${var.name}-${each.key}"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = each.value

  attribute {
    name = each.value
    type = "S"
  }

  point_in_time_recovery {
    enabled = true
  }
}

resource "aws_s3_bucket" "receipts" {
  bucket = "${var.name}-receipts-${data.aws_caller_identity.me.account_id}"
}

resource "aws_s3_bucket_public_access_block" "receipts" {
  bucket                  = aws_s3_bucket.receipts.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_kinesis_stream" "figures" {
  name            = "${var.name}-returns"
  encryption_type = "KMS"
  kms_key_id      = "alias/aws/kinesis"

  stream_mode_details {
    stream_mode = "ON_DEMAND"
  }
}

# The provider's API key. Its value is set by hand, so it is never in the state.
resource "aws_secretsmanager_secret" "payment" {
  name = "${var.name}/payment-key"
}

# Checks the provider's signatures. The key agreed on with them is imported by hand and cannot be read again.
resource "aws_kms_external_key" "webhook" {
  description = "HMAC of the payment provider's calls"
  key_usage   = "GENERATE_VERIFY_MAC"
  key_spec    = "HMAC_256"
}

# --- requests from outside

resource "aws_apigatewayv2_integration" "returns" {
  for_each               = toset(["claims", "webhook"])
  api_id                 = aws_apigatewayv2_api.http.id
  integration_type       = "AWS_PROXY"
  integration_uri        = aws_lambda_function.returns[each.key].invoke_arn
  payload_format_version = "2.0"
}

resource "aws_apigatewayv2_route" "claims" {
  for_each           = toset(["POST /returns", "POST /returns/{id}/approval"])
  api_id             = aws_apigatewayv2_api.http.id
  route_key          = each.key
  target             = "integrations/${aws_apigatewayv2_integration.returns["claims"].id}"
  authorization_type = "AWS_IAM"
}

resource "aws_apigatewayv2_route" "webhook" {
  api_id             = aws_apigatewayv2_api.http.id
  route_key          = "POST /payments/events"
  target             = "integrations/${aws_apigatewayv2_integration.returns["webhook"].id}"
  authorization_type = "NONE" # open to the internet: the function checks the signature
}

resource "aws_lambda_permission" "returns_http" {
  for_each      = toset(["claims", "webhook"])
  statement_id  = "http-api"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.returns[each.key].function_name
  principal     = "apigateway.amazonaws.com"
  source_arn    = "${aws_apigatewayv2_api.http.execution_arn}/*/*"
}

# --- receipt -> scan -> Textract -> decide

resource "aws_lambda_permission" "scan" {
  statement_id   = "receipts"
  action         = "lambda:InvokeFunction"
  function_name  = aws_lambda_function.returns["scan"].function_name
  principal      = "s3.amazonaws.com"
  source_arn     = aws_s3_bucket.receipts.arn
  source_account = data.aws_caller_identity.me.account_id
}

resource "aws_s3_bucket_notification" "receipts" {
  bucket = aws_s3_bucket.receipts.id

  lambda_function {
    lambda_function_arn = aws_lambda_function.returns["scan"].arn
    events              = ["s3:ObjectCreated:*"]
    filter_prefix       = "receipts/"
    filter_suffix       = ".pdf"
  }

  depends_on = [aws_lambda_permission.scan]
}

resource "aws_iam_role" "textract" {
  name               = "${var.name}-textract"
  assume_role_policy = local.assume["textract"]
}

resource "aws_iam_role_policy" "textract" {
  name = "tell"
  role = aws_iam_role.textract.id
  policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = "sns:Publish", Resource = aws_sns_topic.returns["texts"].arn }]
  })
}

resource "aws_sns_topic" "returns" {
  for_each = toset(["texts", "news"])
  name     = "${var.name}-returns-${each.key}"
}

resource "aws_sns_topic_subscription" "decide" {
  topic_arn = aws_sns_topic.returns["texts"].arn
  protocol  = "lambda"
  endpoint  = aws_lambda_function.returns["decide"].arn
}

resource "aws_lambda_permission" "returns_sns" {
  for_each      = { decide = "texts", mail = "news" }
  statement_id  = "topic"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.returns[each.key].function_name
  principal     = "sns.amazonaws.com"
  source_arn    = aws_sns_topic.returns[each.value].arn
}

# --- the workflow

resource "aws_iam_role" "workflow" {
  name               = "${var.name}-refund-workflow"
  assume_role_policy = local.assume["states"]
}

resource "aws_iam_role_policy" "workflow" {
  name = "steps"
  role = aws_iam_role.workflow.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect   = "Allow"
      Action   = "lambda:InvokeFunction"
      Resource = [for step in ["refund", "restock", "undo", "tell"] : aws_lambda_function.returns[step].arn]
    }]
  })
}

resource "aws_sfn_state_machine" "refund" {
  name     = "${var.name}-refund"
  role_arn = aws_iam_role.workflow.arn

  # the tests run the same file (tests/machine.py)
  definition = templatefile("${path.module}/workflows/refund.asl.json", {
    for step in ["refund", "restock", "undo", "tell"] : step => aws_lambda_function.returns[step].arn
  })
}

# --- the news: who hears what (the tests route with the same file)

locals {
  listeners = jsondecode(file("${path.module}/events/return-news.json"))
}

resource "aws_sns_topic_subscription" "mail" {
  topic_arn     = aws_sns_topic.returns["news"].arn
  protocol      = "lambda"
  endpoint      = aws_lambda_function.returns["mail"].arn
  filter_policy = jsonencode({ kind = local.listeners.mail })
}

resource "aws_sns_topic_subscription" "queues" {
  for_each             = { partner = aws_sqs_queue.partner.arn, staff = aws_sqs_queue.staff.arn }
  topic_arn            = aws_sns_topic.returns["news"].arn
  protocol             = "sqs"
  endpoint             = each.value
  raw_message_delivery = true
  filter_policy        = jsonencode({ kind = local.listeners[each.key] })
}

resource "aws_sqs_queue" "staff" {
  name                      = "${var.name}-staff"
  message_retention_seconds = 1209600
  sqs_managed_sse_enabled   = true
}

resource "aws_sqs_queue" "partner" {
  name                       = "${var.name}-partner"
  visibility_timeout_seconds = 360
  sqs_managed_sse_enabled    = true

  redrive_policy = jsonencode({
    deadLetterTargetArn = aws_sqs_queue.failures.arn
    maxReceiveCount     = 5
  })
}

resource "aws_sqs_queue_policy" "news" {
  for_each  = { partner = aws_sqs_queue.partner, staff = aws_sqs_queue.staff }
  queue_url = each.value.url
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Action    = "sqs:SendMessage"
      Resource  = each.value.arn
      Principal = { Service = "sns.amazonaws.com" }
      Condition = { ArnEquals = { "aws:SourceArn" = aws_sns_topic.returns["news"].arn } }
    }]
  })
}

resource "aws_lambda_event_source_mapping" "partner" {
  event_source_arn        = aws_sqs_queue.partner.arn
  function_name           = aws_lambda_function.returns["partner"].arn
  batch_size              = 5
  function_response_types = ["ReportBatchItemFailures"]
}

# --- the figures

resource "aws_lambda_event_source_mapping" "figures" {
  event_source_arn               = aws_kinesis_stream.figures.arn
  function_name                  = aws_lambda_function.returns["figures"].arn
  starting_position              = "TRIM_HORIZON"
  batch_size                     = 100
  maximum_retry_attempts         = 5
  bisect_batch_on_function_error = true
  function_response_types        = ["ReportBatchItemFailures"]

  destination_config {
    on_failure {
      destination_arn = aws_sqs_queue.failures.arn
    }
  }
}
