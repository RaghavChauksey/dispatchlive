variable "name" { type = string }
variable "vpc_id" { type = string }
variable "subnet_ids" { type = list(string) }
variable "instance_class" { type = string; default = "db.t4g.micro" }
variable "multi_az" { type = bool; default = false }
variable "allowed_sg_id" { type = string }

resource "aws_db_subnet_group" "this" {
  name       = "${var.name}-db-subnets"
  subnet_ids = var.subnet_ids
}

resource "aws_security_group" "db" {
  name   = "${var.name}-rds-sg"
  vpc_id = var.vpc_id
  ingress {
    from_port       = 5432
    to_port         = 5432
    protocol        = "tcp"
    security_groups = [var.allowed_sg_id]
  }
}

resource "aws_db_instance" "postgres" {
  identifier              = "${var.name}-postgres"
  engine                  = "postgres"
  engine_version          = "16.3"
  instance_class          = var.instance_class
  allocated_storage       = 20
  storage_encrypted       = true
  multi_az                = var.multi_az
  db_name                 = "dispatchlive"
  username                = "dispatch"
  manage_master_user_password = true
  db_subnet_group_name    = aws_db_subnet_group.this.name
  vpc_security_group_ids  = [aws_security_group.db.id]
  publicly_accessible     = false
  skip_final_snapshot     = !var.multi_az
  backup_retention_period = var.multi_az ? 14 : 3
}

output "endpoint" { value = aws_db_instance.postgres.endpoint }
output "secret_arn" { value = aws_db_instance.postgres.master_user_secret[0].secret_arn }
