#!/usr/bin/env bash
# List running containers whose restart policy is not unless-stopped or always.
docker ps -q | xargs -r docker inspect -f '{{.Name}} {{.HostConfig.RestartPolicy.Name}}' \
  | awk '$2 != "unless-stopped" && $2 != "always" {print $1, ($2 == "" ? "none" : $2); bad=1}
         END {if (!bad) print "All running containers use unless-stopped or always."}'
