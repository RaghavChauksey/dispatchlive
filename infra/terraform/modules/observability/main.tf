variable "name" { type = string }
variable "cluster_name" { type = string }

resource "aws_secretsmanager_secret" "app" {
  name = "${var.name}/app-secrets"
}

resource "aws_cloudwatch_metric_alarm" "high_cpu" {
  alarm_name          = "${var.name}-ecs-high-cpu"
  comparison_operator = "GreaterThanThreshold"
  evaluation_periods  = 2
  metric_name         = "CPUUtilization"
  namespace           = "AWS/ECS"
  period              = 60
  statistic           = "Average"
  threshold           = 80
  dimensions          = { ClusterName = var.cluster_name }
}

output "secret_arn" { value = aws_secretsmanager_secret.app.arn }
