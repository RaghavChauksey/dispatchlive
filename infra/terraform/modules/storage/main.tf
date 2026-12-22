variable "name" { type = string }

resource "aws_s3_bucket" "pod" {
  bucket = "${var.name}-pod-storage"
}

resource "aws_s3_bucket_public_access_block" "pod" {
  bucket                  = aws_s3_bucket.pod.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_server_side_encryption_configuration" "pod" {
  bucket = aws_s3_bucket.pod.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

resource "aws_s3_bucket_lifecycle_configuration" "pod" {
  bucket = aws_s3_bucket.pod.id
  rule {
    id     = "expire-old-pod-photos"
    status = "Enabled"
    expiration { days = 365 }
  }
}

output "bucket_name" { value = aws_s3_bucket.pod.bucket }
