variable "project" {
  type    = string
  default = "dispatchlive"
}
variable "env" {
  type = string
}
variable "region" {
  type    = string
  default = "ap-south-1"
}
variable "multi_az" {
  type    = bool
  default = false
}
variable "db_instance_class" {
  type    = string
  default = "db.t4g.micro"
}
variable "redis_node_type" {
  type    = string
  default = "cache.t4g.micro"
}
variable "enable_waf" {
  type    = bool
  default = false
}
