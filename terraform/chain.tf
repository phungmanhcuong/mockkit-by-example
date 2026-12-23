# After an order is shipped: table stream -> announce -> event bus -> invoice -> bucket -> mail. And the nightly report.

resource "aws_sqs_queue" "failures" {
  name                      = "${var.name}-failures"
  message_retention_seconds = 1209600
  sqs_managed_sse_enabled   = true
}

resource "aws_lambda_function_event_invoke_config" "asynchronous" {
  for_each               = local.asynchronous
  function_name          = aws_lambda_function.function[each.key].function_name
  maximum_retry_attempts = 2

  destination_config {
    on_failure {
      destination = aws_sqs_queue.failures.arn
    }
  }
}

# --- orders table -> announce

resource "aws_lambda_event_source_mapping" "announce" {
  event_source_arn               = aws_dynamodb_table.orders.stream_arn
  function_name                  = aws_lambda_function.function["announce"].arn
  starting_position              = "TRIM_HORIZON"
  batch_size                     = 10 # the most PutEvents takes
  maximum_retry_attempts         = 5
  bisect_batch_on_function_error = true
  function_response_types        = ["ReportBatchItemFailures"]

  destination_config {
    on_failure {
      destination_arn = aws_sqs_queue.failures.arn
    }
  }
}

# --- event bus -> invoice

resource "aws_cloudwatch_event_bus" "orders" {
  name = "${var.name}-orders"
}

resource "aws_cloudwatch_event_rule" "shipped" {
  name           = "${var.name}-shipped"
  event_bus_name = aws_cloudwatch_event_bus.orders.name
  event_pattern  = file("${path.module}/events/order-shipped.json") # the tests route with the same file
}

resource "aws_cloudwatch_event_target" "invoice" {
  rule           = aws_cloudwatch_event_rule.shipped.name
  event_bus_name = aws_cloudwatch_event_bus.orders.name
  arn            = aws_lambda_function.function["invoice"].arn
}

resource "aws_lambda_permission" "invoice" {
  statement_id  = "event-bus"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.function["invoice"].function_name
  principal     = "events.amazonaws.com"
  source_arn    = aws_cloudwatch_event_rule.shipped.arn
}

resource "aws_dynamodb_table" "prices" {
  name         = "${var.name}-prices"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "pk"

  attribute {
    name = "pk"
    type = "S"
  }
}

# --- bucket -> mail

resource "aws_s3_bucket" "documents" {
  bucket = "${var.name}-documents-${data.aws_caller_identity.me.account_id}"
}

resource "aws_s3_bucket_public_access_block" "documents" {
  bucket                  = aws_s3_bucket.documents.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_versioning" "documents" {
  bucket = aws_s3_bucket.documents.id

  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_lambda_permission" "mail" {
  statement_id   = "documents"
  action         = "lambda:InvokeFunction"
  function_name  = aws_lambda_function.function["mail"].function_name
  principal      = "s3.amazonaws.com"
  source_arn     = aws_s3_bucket.documents.arn
  source_account = data.aws_caller_identity.me.account_id
}

resource "aws_s3_bucket_notification" "documents" {
  bucket = aws_s3_bucket.documents.id

  lambda_function {
    lambda_function_arn = aws_lambda_function.function["mail"].arn
    events              = ["s3:ObjectCreated:*"]
    filter_prefix       = "invoices/"
  }

  depends_on = [aws_lambda_permission.mail]
}

# --- every night -> report

resource "aws_cloudwatch_event_rule" "nightly" {
  name                = "${var.name}-nightly"
  schedule_expression = "cron(0 17 * * ? *)" # 01:00 in Singapore
}

resource "aws_cloudwatch_event_target" "report" {
  rule = aws_cloudwatch_event_rule.nightly.name
  arn  = aws_lambda_function.function["report"].arn
}

resource "aws_lambda_permission" "report" {
  statement_id  = "nightly"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.function["report"].function_name
  principal     = "events.amazonaws.com"
  source_arn    = aws_cloudwatch_event_rule.nightly.arn
}
