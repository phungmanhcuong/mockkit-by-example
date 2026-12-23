data "aws_caller_identity" "me" {}

locals {
  worker_timeout = 90 # five messages, each at most 13 s with the carrier, and some room

  functions = {
    api = {
      handler     = "orders.api.handler"
      timeout     = 10
      environment = { SHIP_QUEUE_URL = aws_sqs_queue.ship.url }
    }
    worker = {
      handler = "orders.worker.handler"
      timeout = local.worker_timeout
      environment = {
        CARRIER_URL             = var.carrier_url
        CARRIER_TOKEN_PARAMETER = var.carrier_token_parameter
      }
    }
    announce = {
      handler     = "orders.announce.handler"
      timeout     = 30
      environment = { BUS_NAME = aws_cloudwatch_event_bus.orders.name }
    }
    invoice = {
      handler = "orders.invoice.handler"
      timeout = 30
      environment = {
        PRICES_TABLE     = aws_dynamodb_table.prices.name
        DOCUMENTS_BUCKET = aws_s3_bucket.documents.bucket
      }
    }
    mail = {
      handler = "orders.mail.handler"
      timeout = 30
      environment = {
        MAIL_FROM = var.mail_from
        MAIL_TO   = var.mail_to
      }
    }
    report = {
      handler     = "orders.report.handler"
      timeout     = 300
      environment = { DOCUMENTS_BUCKET = aws_s3_bucket.documents.bucket }
    }
  }

  # started by an event nobody waits for: Lambda tries three times, then the event goes to the failures queue
  asynchronous = toset(["invoice", "mail", "report"])
}

# --- data

resource "aws_dynamodb_table" "orders" {
  name                        = "${var.name}-orders"
  billing_mode                = "PAY_PER_REQUEST"
  hash_key                    = "pk"
  deletion_protection_enabled = true
  stream_enabled              = true
  stream_view_type            = "NEW_AND_OLD_IMAGES"

  attribute {
    name = "pk"
    type = "S"
  }

  point_in_time_recovery {
    enabled = true
  }

  server_side_encryption {
    enabled = true
  }
}

resource "aws_sqs_queue" "ship_dead" {
  name                      = "${var.name}-ship-dead"
  message_retention_seconds = 1209600 # 14 days, the longest there is
  sqs_managed_sse_enabled   = true
}

resource "aws_sqs_queue" "ship" {
  name                       = "${var.name}-ship"
  visibility_timeout_seconds = 6 * local.worker_timeout # AWS's advice for a queue that feeds a function
  sqs_managed_sse_enabled    = true

  redrive_policy = jsonencode({
    deadLetterTargetArn = aws_sqs_queue.ship_dead.arn
    maxReceiveCount     = 5
  })
}

# --- functions

resource "aws_cloudwatch_log_group" "function" {
  for_each          = local.functions
  name              = "/aws/lambda/${var.name}-${each.key}"
  retention_in_days = var.log_days
}

resource "aws_iam_role" "function" {
  for_each = local.functions
  name     = "${var.name}-${each.key}"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Action    = "sts:AssumeRole"
      Principal = { Service = "lambda.amazonaws.com" }
    }]
  })
}

# The tests run the code under these same files (tests/roles.py): a missing permission fails a test, not a deployment.
resource "aws_iam_role_policy" "function" {
  for_each = local.functions
  name     = "app"
  role     = aws_iam_role.function[each.key].id

  policy = templatefile("${path.module}/policies/${each.key}.json.tftpl", {
    table_arn     = aws_dynamodb_table.orders.arn
    queue_arn     = aws_sqs_queue.ship.arn
    log_group_arn = aws_cloudwatch_log_group.function[each.key].arn
    parameter_arn = "arn:aws:ssm:${var.region}:${data.aws_caller_identity.me.account_id}:parameter${var.carrier_token_parameter}"
    failures_arn  = aws_sqs_queue.failures.arn
    bus_arn       = aws_cloudwatch_event_bus.orders.arn
    prices_arn    = aws_dynamodb_table.prices.arn
    bucket_arn    = aws_s3_bucket.documents.arn

    mail_identity_arn = "arn:aws:ses:${var.region}:${data.aws_caller_identity.me.account_id}:identity/*"
  })
}

resource "aws_lambda_function" "function" {
  for_each         = local.functions
  function_name    = "${var.name}-${each.key}"
  role             = aws_iam_role.function[each.key].arn
  handler          = each.value.handler
  runtime          = "python3.13"
  architectures    = ["arm64"]
  memory_size      = 256
  timeout          = each.value.timeout
  filename         = var.package
  source_code_hash = filebase64sha256(var.package)

  environment {
    variables = merge({ ORDERS_TABLE = aws_dynamodb_table.orders.name }, each.value.environment)
  }

  depends_on = [aws_cloudwatch_log_group.function, aws_iam_role_policy.function]
}

resource "aws_lambda_event_source_mapping" "ship" {
  event_source_arn        = aws_sqs_queue.ship.arn
  function_name           = aws_lambda_function.function["worker"].arn
  batch_size              = 5 # see worker_timeout
  function_response_types = ["ReportBatchItemFailures"]

  scaling_config {
    maximum_concurrency = 5 # the carrier's sake
  }
}

# --- HTTP API

resource "aws_apigatewayv2_api" "http" {
  name          = var.name
  protocol_type = "HTTP"
}

resource "aws_apigatewayv2_integration" "api" {
  api_id                 = aws_apigatewayv2_api.http.id
  integration_type       = "AWS_PROXY"
  integration_uri        = aws_lambda_function.function["api"].invoke_arn
  payload_format_version = "2.0"
}

resource "aws_apigatewayv2_route" "api" {
  for_each           = toset(["POST /orders", "GET /orders/{id}"])
  api_id             = aws_apigatewayv2_api.http.id
  route_key          = each.key
  target             = "integrations/${aws_apigatewayv2_integration.api.id}"
  authorization_type = "AWS_IAM" # not open to the internet: callers sign with SigV4
}

resource "aws_apigatewayv2_stage" "default" {
  api_id      = aws_apigatewayv2_api.http.id
  name        = "$default"
  auto_deploy = true

  default_route_settings {
    throttling_burst_limit = 20
    throttling_rate_limit  = 10
  }
}

resource "aws_lambda_permission" "http" {
  statement_id  = "http-api"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.function["api"].function_name
  principal     = "apigateway.amazonaws.com"
  source_arn    = "${aws_apigatewayv2_api.http.execution_arn}/*/*"
}

# --- alarms: work nobody finished

resource "aws_cloudwatch_metric_alarm" "left_behind" {
  for_each            = { ship-dead = aws_sqs_queue.ship_dead.name, failures = aws_sqs_queue.failures.name }
  alarm_name          = "${var.name}-${each.key}"
  alarm_description   = "Messages in ${each.value}: something was given up after all tries."
  namespace           = "AWS/SQS"
  metric_name         = "ApproximateNumberOfMessagesVisible"
  dimensions          = { QueueName = each.value }
  statistic           = "Maximum"
  period              = 300
  evaluation_periods  = 1
  threshold           = 0
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
}
