variable "name" {
  description = "Prefix of every resource name."
  type        = string
  default     = "order-service"

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{1,30}$", var.name))
    error_message = "Use 2 to 31 of a-z, 0-9 and -, starting with a letter."
  }
}

variable "region" {
  description = "AWS Region."
  type        = string
  default     = "ap-southeast-1"
}

variable "carrier_url" {
  description = "Base address of the carrier's API, without a slash at the end."
  type        = string

  validation {
    condition     = can(regex("^https://.*[^/]$", var.carrier_url))
    error_message = "Use an https:// address without a slash at the end."
  }
}

variable "carrier_token_parameter" {
  description = "Name of the SSM SecureString with the carrier's token. Made by hand, so the token is never in the state."
  type        = string
  default     = "/order-service/carrier-token"

  validation {
    condition     = startswith(var.carrier_token_parameter, "/")
    error_message = "The name must start with a slash."
  }
}

variable "mail_from" {
  description = "Sender of the invoices; an address or domain verified in SES."
  type        = string
}

variable "mail_to" {
  description = "The bookkeeping's address."
  type        = string
}

variable "package" {
  description = "The zip made by scripts/package.py."
  type        = string
  default     = "../dist/lambda.zip"
}

variable "log_days" {
  description = "Days to keep logs."
  type        = number
  default     = 14
}
