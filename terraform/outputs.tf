output "api_url" {
  description = "Base address of the API. Requests must be signed (SigV4, service execute-api)."
  value       = aws_apigatewayv2_api.http.api_endpoint
}

output "failures_queue_url" {
  description = "Events that announce, invoice, mail or report gave up on."
  value       = aws_sqs_queue.failures.url
}

output "dead_letter_queue_url" {
  description = "Messages of orders the worker gave up on."
  value       = aws_sqs_queue.ship_dead.url
}
