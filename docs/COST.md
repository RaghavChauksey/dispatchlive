# AWS Estimated Monthly Cost — DispatchLive

Prices are approximate USD/month estimates for `ap-south-1` (Mumbai) assuming ~500 active riders and moderate traffic. Review exact pricing in the AWS Pricing Calculator before deploying.

| Resource | Dev Stack | Prod Stack | Surprise-Bill Risk |
|---|---|---|---|
| ECS Fargate (API + Dispatch) | ~$25 (2x 0.25 vCPU / 0.5 GB) | ~$110 (HA tasks + autoscale) | Low–Medium |
| RDS PostgreSQL + PostGIS | ~$15 (`db.t4g.micro`, Single-AZ) | ~$145 (`db.t4g.medium`, **Multi-AZ**) | **HIGH (Multi-AZ doubles cost)** |
| ElastiCache Redis | ~$12 (`cache.t4g.micro`) | ~$55 (`cache.t4g.small`, replication) | Medium |
| NAT Gateway (2 AZ in prod) | ~$35 (1 NAT) | ~$75+ (2 NAT + data processing) | **HIGH (fixed + per-GB)** |
| Application Load Balancer | ~$22 | ~$28 | Low–Medium |
| CloudFront + **WAF** | ~$5 (WAF optional in dev) | ~$35–$60 (WAF ACL + rules + requests) | **HIGH (WAF per-rule fees)** |
| Cognito User Pools | $0 (free tier < 50k MAU) | $0–$15 | Low |
| S3 + KMS + Secrets Manager | ~$3 | ~$12 | Low |
| CloudWatch Logs / Alarms / X-Ray | ~$5 | ~$30 | Medium (log volume) |
| **Estimated Total** | **~$122 / month** | **~$505–$530 / month** | |

## Cost-Saving Demo Alternative
For college demos, prototyping, or low-budget staging, deploy `docker-compose.single-ec2.yml` on one `t3.small` or `t4g.small` EC2 instance (**~$12–$15/month** with Caddy TLS, no NAT Gateway, no Multi-AZ RDS, no WAF). Tear down dev stacks after demos with `terraform destroy`.
