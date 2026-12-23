# Price quotes: functions that call each other. The code is src/quotes.
#
#   client -> quote -> discount, tax (waits)        quote -> audit (does not wait)
#   night  -> reprice -> discount, tax, audit, and itself with the rest of a long list

variable "tax_percent" {
  description = "The tax of each country we sell to, in whole percent."
  type        = map(number)
  default     = { DE = 19, FR = 20, SG = 9 }
}

locals {
  # written out: the roles need the names of functions that need the roles
  quotes_arn = "arn:aws:lambda:${var.region}:${data.aws_caller_identity.me.account_id}:function:${var.name}-quotes"
  pricing = {
    DISCOUNT_FUNCTION = "${var.name}-quotes-discount"
    TAX_FUNCTION      = "${var.name}-quotes-tax:live"
    AUDIT_FUNCTION    = "${var.name}-quotes-audit"
  }

  # `ask` in src/quotes/call.py waits 15 s for an answer: discount and tax must have ended by then
  quotes = {
    tax = {
      timeout     = 10
      environment = { TAX_PERCENT = jsonencode(var.tax_percent) }
    }
    discount = {
      timeout     = 10
      environment = { PRICES_TABLE = aws_dynamodb_table.prices.name }
    }
    audit = {
      timeout     = 10
      environment = { QUOTES_TABLE = aws_dynamodb_table.quotes.name }
    }
    quote = {
      timeout     = 29 # the longest an HTTP API waits is 30 s
      environment = local.pricing
    }
    reprice = {
      timeout     = 900
      environment = merge(local.pricing, { QUOTES_TABLE = aws_dynamodb_table.quotes.name })
    }
  }
}

resource "aws_dynamodb_table" "quotes" {
  name         = "${var.name}-quotes"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "id"

  attribute {
    name = "id"
    type = "S"
  }

  point_in_time_recovery {
    enabled = true
  }

  server_side_encryption {
    enabled = true
  }
}

# --- functions

resource "aws_cloudwatch_log_group" "quotes" {
  for_each          = local.quotes
  name              = "/aws/lambda/${var.name}-quotes-${each.key}"
  retention_in_days = var.log_days
}

resource "aws_iam_role" "quotes" {
  for_each           = local.quotes
  name               = "${var.name}-quotes-${each.key}"
  assume_role_policy = local.assume["lambda"]
}

resource "aws_iam_role_policy" "quotes" {
  for_each = local.quotes
  name     = "app"
  role     = aws_iam_role.quotes[each.key].id

  policy = templatefile("${path.module}/policies/quotes/${each.key}.json.tftpl", {
    prices_arn    = aws_dynamodb_table.prices.arn
    quotes_arn    = aws_dynamodb_table.quotes.arn
    failures_arn  = aws_sqs_queue.failures.arn
    discount_arn  = "${local.quotes_arn}-discount"
    tax_live_arn  = "${local.quotes_arn}-tax:live"
    audit_arn     = "${local.quotes_arn}-audit"
    reprice_arn   = "${local.quotes_arn}-reprice"
    log_group_arn = aws_cloudwatch_log_group.quotes[each.key].arn
  })
}

resource "aws_lambda_function" "quotes" {
  for_each         = local.quotes
  function_name    = "${var.name}-quotes-${each.key}"
  role             = aws_iam_role.quotes[each.key].arn
  handler          = "quotes.${each.key}.handler"
  runtime          = "python3.13"
  architectures    = ["arm64"]
  memory_size      = 256
  timeout          = each.value.timeout
  filename         = var.package
  source_code_hash = filebase64sha256(var.package)
  publish          = each.key == "tax" # an alias points to a numbered version

  environment {
    variables = each.value.environment
  }

  depends_on = [aws_cloudwatch_log_group.quotes, aws_iam_role_policy.quotes]
}

# New tax rates go live when this alias moves, for all callers at once; back again the same way.
resource "aws_lambda_alias" "tax_live" {
  name             = "live"
  function_name    = aws_lambda_function.quotes["tax"].function_name
  function_version = aws_lambda_function.quotes["tax"].version
}

resource "aws_lambda_function_event_invoke_config" "quotes" {
  for_each               = toset(["audit", "reprice"])
  function_name          = aws_lambda_function.quotes[each.key].function_name
  maximum_retry_attempts = 2

  destination_config {
    on_failure {
      destination = aws_sqs_queue.failures.arn
    }
  }
}

# --- who calls: POST /quotes, and the night

resource "aws_apigatewayv2_integration" "quote" {
  api_id                 = aws_apigatewayv2_api.http.id
  integration_type       = "AWS_PROXY"
  integration_uri        = aws_lambda_function.quotes["quote"].invoke_arn
  payload_format_version = "2.0"
}

resource "aws_apigatewayv2_route" "quote" {
  api_id             = aws_apigatewayv2_api.http.id
  route_key          = "POST /quotes"
  target             = "integrations/${aws_apigatewayv2_integration.quote.id}"
  authorization_type = "AWS_IAM"
}

resource "aws_lambda_permission" "quote" {
  statement_id  = "http-api"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.quotes["quote"].function_name
  principal     = "apigateway.amazonaws.com"
  source_arn    = "${aws_apigatewayv2_api.http.execution_arn}/*/*"
}

resource "aws_cloudwatch_event_target" "reprice" {
  rule = aws_cloudwatch_event_rule.nightly.name
  arn  = aws_lambda_function.quotes["reprice"].arn
}

resource "aws_lambda_permission" "reprice" {
  statement_id  = "nightly"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.quotes["reprice"].function_name
  principal     = "events.amazonaws.com"
  source_arn    = aws_cloudwatch_event_rule.nightly.arn
}
