locals {
  origin = "https://${var.hostname}"
  config = {
    region       = var.region
    volume       = aws_ebs_volume.state.id
    repository   = data.aws_ecr_repository.release.repository_url
    images       = var.images
    secret       = aws_secretsmanager_secret.app.arn
    archive_role = aws_iam_role.archive.arn
    env = {
      PRAMANYX_DEPLOYMENT_ORG      = var.deployment_org
      PRAMANYX_HOSTED              = "1"
      PRAMANYX_REQUIRE_IDENTITY    = "1"
      PRAMANYX_IDENTITY_FROM_PROXY = "0"
      PRAMANYX_SCIM_REQUIRED       = var.scim_required ? "1" : "0"
      PRAMANYX_SESSION_TTL_S       = "43200"
      PRAMANYX_RBAC_DEFAULT_ROLE   = "viewer"
      PRAMANYX_RBAC_AUTO_BOOTSTRAP = "0"
      PRAMANYX_WEB_URL             = local.origin
      PRAMANYX_CORS_ORIGINS        = local.origin
      PRAMANYX_OIDC_ISSUER         = var.oidc.issuer
      PRAMANYX_OIDC_AUDIENCE       = var.oidc.audience
      PRAMANYX_OIDC_ORG_CLAIM      = var.oidc.org_claim
      PRAMANYX_OIDC_REDIRECT_URI   = "${local.origin}/backend/auth/oidc/callback"
      PRAMANYX_BACKUP_BUCKET       = aws_s3_bucket.backups.id
      PRAMANYX_BACKUP_KMS_KEY      = aws_kms_key.install.arn
      AWS_DEFAULT_REGION           = var.region
      AWS_CONFIG_FILE              = "/run/install/config"
      AWS_EC2_METADATA_DISABLED    = "true"
      RDS_HOST                     = aws_db_instance.db.address
    }
  }
}
resource "aws_instance" "app" {
  ami                         = var.ami_id
  instance_type               = "m6i.xlarge"
  subnet_id                   = var.subnets[0]
  associate_public_ip_address = false
  vpc_security_group_ids      = [aws_security_group.tier["app"].id]
  iam_instance_profile        = aws_iam_instance_profile.host.name
  user_data_replace_on_change = true
  user_data_base64 = base64gzip(templatefile("${path.module}/boot.sh.tftpl", {
    config = base64encode(jsonencode(local.config))
    script = filebase64("${path.module}/host.sh")
  }))
  metadata_options {
    http_tokens                 = "required"
    http_put_response_hop_limit = 1
  }
  root_block_device {
    volume_size = 80
    volume_type = "gp3"
    encrypted   = true
    kms_key_id  = aws_kms_key.install.arn
  }
  tags = { Name = var.name }
  depends_on = [aws_iam_role_policy.host, aws_iam_role_policy.archive, aws_s3_bucket_versioning.backups,
  aws_s3_bucket_policy.backups, aws_s3_bucket_server_side_encryption_configuration.backups]
}
resource "aws_volume_attachment" "app" {
  device_name                    = "/dev/sdf"
  volume_id                      = aws_ebs_volume.state.id
  instance_id                    = aws_instance.app.id
  stop_instance_before_detaching = true
}
output "installation" {
  value = {
    instance = aws_instance.app.id
    host     = aws_db_instance.db.address
    master   = aws_db_instance.db.master_user_secret[0].secret_arn
    secret   = aws_secretsmanager_secret.app.arn
    ui       = "${local.origin}/coworker"
    target   = aws_lb_target_group.app.arn
    bucket   = aws_s3_bucket.backups.id
    volume   = aws_ebs_volume.state.id
  }
}
