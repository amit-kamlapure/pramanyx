terraform {
  required_version = ">= 1.10, < 2.0"
  required_providers {
    aws = { source = "hashicorp/aws", version = "~> 6.0" }
  }
  backend "s3" {}
}

variable "region" { type = string }
variable "name" {
  type = string
  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{2,21}[a-z0-9]$", var.name)) && !strcontains(var.name, "--")
    error_message = "Use a unique lower-case stack slug of 4 to 23 characters."
  }
}
variable "deployment_org" {
  type = string
  validation {
    condition     = length(trimspace(var.deployment_org)) > 0 && trimspace(var.deployment_org) == var.deployment_org && !can(regex("[[:cntrl:]]", var.deployment_org))
    error_message = "The exact nonempty administrator-controlled OIDC organization claim is mandatory."
  }
}
variable "scim_required" {
  description = "Fail closed if the installation secret lacks the directory provisioning bearer."
  type        = bool
  default     = false
}
variable "oidc" {
  type = object({ issuer = string, audience = string, org_claim = string })
  validation {
    condition     = can(regex("^https://[A-Za-z0-9.-]+(/[A-Za-z0-9._/-]*)?$", var.oidc.issuer)) && alltrue([for v in [var.oidc.audience, var.oidc.org_claim] : can(regex("^[^[:space:]]+$", v))])
    error_message = "Supply HTTPS issuer, audience and organization claim."
  }
}
variable "hostname" {
  type = string
  validation {
    condition     = can(regex("^([a-z0-9][a-z0-9-]*[.])+[a-z]{2,}$", var.hostname))
    error_message = "Supply the lowercase DNS name without scheme, port or trailing dot."
  }
}
variable "zone_id" { type = string }
variable "certificate_arn" { type = string }
variable "vpc_id" { type = string }
variable "subnets" {
  type = list(string)
  validation {
    condition     = length(distinct(var.subnets)) >= 2
    error_message = "Supply private subnets in at least two availability zones."
  }
}
variable "client_cidrs" {
  type = set(string)
  validation {
    condition     = length(var.client_cidrs) > 0 && alltrue([for c in var.client_cidrs : can(cidrnetmask(c)) && tonumber(split("/", c)[1]) >= 8 && can(regex("^(10[.]|192[.]168[.]|172[.](1[6-9]|2[0-9]|3[01])[.])", cidrhost(c, 0))) && can(regex("^(10[.]|192[.]168[.]|172[.](1[6-9]|2[0-9]|3[01])[.])", cidrhost(c, -1)))])
    error_message = "Restrict HTTPS clients to private IPv4 networks."
  }
}
variable "https_egress_cidrs" {
  type = set(string)
  validation {
    condition     = length(var.https_egress_cidrs) > 0 && alltrue([for c in var.https_egress_cidrs : can(cidrnetmask(c)) && tonumber(split("/", c)[1]) >= 8])
    error_message = "List approved AWS endpoints, identity, warehouse and inference HTTPS destinations."
  }
}
variable "ami_id" { type = string }
variable "ecr_repository" { type = string }
variable "images" {
  type = object({ api = string, web = string, gateway = string })
  validation {
    condition     = alltrue([for d in values(var.images) : can(regex("^sha256:[a-f0-9]{64}$", d))])
    error_message = "Supply all three ECR image digests, never tags."
  }
}
provider "aws" {
  region = var.region
  default_tags { tags = { Installation = var.name, Application = "pramanyx" } }
}
data "aws_caller_identity" "current" {}
data "aws_subnet" "private" {
  for_each = toset(var.subnets)
  id       = each.key
}
data "aws_route53_zone" "private" {
  zone_id      = var.zone_id
  private_zone = true
}
data "aws_ecr_repository" "release" { name = var.ecr_repository }
data "aws_prefix_list" "s3" { name = "com.amazonaws.${var.region}.s3" }

resource "aws_kms_key" "install" {
  description             = "Pramanyx ${var.name}"
  enable_key_rotation     = true
  deletion_window_in_days = 30
  lifecycle { prevent_destroy = true }
}
resource "aws_secretsmanager_secret" "app" {
  name                    = "${var.name}/installation"
  kms_key_id              = aws_kms_key.install.arn
  recovery_window_in_days = 30
  lifecycle { prevent_destroy = true }
}
resource "aws_ebs_volume" "state" {
  availability_zone = data.aws_subnet.private[var.subnets[0]].availability_zone
  type              = "gp3"
  size              = 200
  encrypted         = true
  kms_key_id        = aws_kms_key.install.arn
  tags              = { Name = "${var.name}-state" }
  lifecycle { prevent_destroy = true }
}
resource "aws_db_subnet_group" "db" {
  name       = var.name
  subnet_ids = var.subnets
  lifecycle {
    precondition {
      condition     = alltrue([for s in data.aws_subnet.private : s.vpc_id == var.vpc_id && !s.map_public_ip_on_launch]) && length(distinct([for s in data.aws_subnet.private : s.availability_zone])) >= 2
      error_message = "Use private subnets in this VPC, across at least two AZs."
    }
  }
}
resource "aws_db_parameter_group" "db" {
  name   = var.name
  family = "postgres16"
  parameter {
    name  = "rds.force_ssl"
    value = "1"
  }
}
resource "aws_db_instance" "db" {
  identifier                    = var.name
  engine                        = "postgres"
  engine_version                = "16"
  instance_class                = "db.m6g.large"
  allocated_storage             = 100
  max_allocated_storage         = 500
  storage_type                  = "gp3"
  storage_encrypted             = true
  kms_key_id                    = aws_kms_key.install.arn
  db_name                       = "pramanyx"
  username                      = "installadmin"
  manage_master_user_password   = true
  master_user_secret_kms_key_id = aws_kms_key.install.arn
  publicly_accessible           = false
  db_subnet_group_name          = aws_db_subnet_group.db.name
  parameter_group_name          = aws_db_parameter_group.db.name
  vpc_security_group_ids        = [aws_security_group.tier["db"].id]
  multi_az                      = true
  backup_retention_period       = 14
  copy_tags_to_snapshot         = true
  deletion_protection           = true
  skip_final_snapshot           = false
  final_snapshot_identifier     = "${var.name}-final"
  auto_minor_version_upgrade    = true
  lifecycle { prevent_destroy = true }
}
