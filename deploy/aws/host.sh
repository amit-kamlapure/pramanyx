#!/usr/bin/env bash
# Run only on the dedicated Nitro host. Never echo secrets or container logs.
set -euo pipefail
umask 077
cd /opt/pramanyx
read_config() { jq -er "$1" install.json; }
AWS_DEFAULT_REGION=$(read_config .region)
export AWS_DEFAULT_REGION AWS_PAGER=""
volume=$(read_config .volume)
[[ $volume =~ ^vol-[0-9a-f]{8}([0-9a-f]{9})?$ ]] || exit 1
device="/dev/disk/by-id/nvme-Amazon_Elastic_Block_Store_${volume//-/}"
root=/srv/pramanyx
org=$(read_config .env.PRAMANYX_DEPLOYMENT_ORG)
[[ -b $device && -n $org ]] || exit 1
mkdir -p "$root"
if ! mountpoint -q "$root"; then
  # Only initialize a blank, specifically identified disk. Never reformat on a mount failure.
  if blkid -p "$device" >/dev/null; then
    [[ $(blkid -p -s TYPE -o value "$device") == ext4 ]]
  else
    [[ $? == 2 ]]
    signatures=$(wipefs -n --noheadings -o TYPE "$device")
    [[ -z $signatures ]]
    mkfs.ext4 -q "$device"
  fi
  mount -t ext4 -o nodev,nosuid "$device" "$root"
fi
[[ $(findmnt -nro SOURCE --target "$root") == "$(readlink -f "$device")" ]]
if [[ ! -e $root/.deployment ]]; then
  [[ -z $(find "$root" -mindepth 1 -maxdepth 1 ! -name lost+found -print -quit) ]]
  printf %s "$org" >"$root/.deployment"
fi
[[ $(cat "$root/.deployment") == "$org" ]]
chown root:10001 "$root/.deployment"
chmod 0440 "$root/.deployment"
chown 10001:10001 "$root"
chmod 700 "$root"
runtime=/run/pramanyx
install -d -m 0700 "$runtime" "$runtime/docker"
install -d -m 0750 -g 10001 "$runtime/install"
export DOCKER_CONFIG="$runtime/docker"
aws secretsmanager get-secret-value --secret-id "$(read_config .secret)" --query SecretString --output text >"$runtime/app.json"
jq -e --arg org "$org" '.organization == $org and .db_password and .fernet_key' "$runtime/app.json" >/dev/null
install -g 10001 -m 0440 "$runtime/app.json" "$runtime/install/app.json"
printf '[default]\ncredential_process = /bin/cat /run/install/session.json\n' >"$runtime/install/config"
chmod 0444 "$runtime/install/config"
refresh_archive() {
  aws sts assume-role --role-arn "$(read_config .archive_role)" --role-session-name backup --duration-seconds 3600 --output json |
    jq -e '.Credentials | {Version:1, AccessKeyId, SecretAccessKey, SessionToken, Expiration}' >"$runtime/new"
  chgrp 10001 "$runtime/new"
  chmod 0440 "$runtime/new"
  mv "$runtime/new" "$runtime/install/session.json"
}
refresh_archive
read_config '.env | to_entries[] | "\(.key)=\(.value)"' >"$runtime/api.env"
# Supply the ID verified against the mount above, never an ID read from the disk.
printf 'PRAMANYX_STATE_VOLUME_ID=%s\n' "$volume" >>"$runtime/api.env"
repository=$(read_config .repository)
registry=${repository%%/*}
aws ecr get-login-password | docker login --username AWS --password-stdin "$registry"
for service in gateway web api; do
  image="$repository@$(read_config ".images.$service")"
  docker image inspect "$image" >/dev/null 2>&1 || docker pull "$image"
  declare "${service}_image=$image"
done
docker logout "$registry"
origin=$(read_config .env.PRAMANYX_WEB_URL)
# shellcheck disable=SC2154
[[ $(docker image inspect "$gateway_image" -f '{{index .Config.Labels "org.pramanyx.public-host"}}') == "${origin#https://}" ]]
# shellcheck disable=SC2154
docker image inspect "$web_image" -f '{{range .Config.Env}}{{println .}}{{end}}' |
  grep -Fx "PRAMANYX_CHAT_ORIGIN=$origin" >/dev/null
cleanup() {
  docker stop -t 75 px-api px-web px-gateway >/dev/null 2>&1 || true
  docker rm px-api px-web px-gateway >/dev/null 2>&1 || true
}
trap cleanup EXIT
trap 'exit 0' TERM INT
cleanup
opts=(-d --read-only --cap-drop ALL --security-opt no-new-privileges --init --log-driver none --tmpfs "/tmp:rw,nosuid,nodev,size=1g")
# Only this listener is exposed. The other containers join its loopback namespace.
# shellcheck disable=SC2154
docker run "${opts[@]}" --name px-gateway -p 8080:8080 "$gateway_image"
opts+=(--network container:px-gateway)
docker run "${opts[@]}" --name px-web --tmpfs /web/.next/cache:rw,uid=1000,gid=1000 "$web_image"
# shellcheck disable=SC2154
docker run "${opts[@]}" --name px-api --env-file "$runtime/api.env" \
  --mount "type=bind,src=$root,dst=/srv/pramanyx" \
  --mount "type=bind,src=$runtime/install,dst=/run/install,readonly" "$api_image"
renew=$((SECONDS + 1500))
while sleep 15; do
  for service in px-api px-web px-gateway; do
    [[ $(docker inspect -f '{{.State.Running}}' "$service") == true ]]
  done
  [[ $(docker inspect -f '{{.State.Health.Status}}' px-gateway) != unhealthy ]]
  if ((SECONDS >= renew)); then
    refresh_archive
    renew=$((SECONDS + 1500))
  fi
done
