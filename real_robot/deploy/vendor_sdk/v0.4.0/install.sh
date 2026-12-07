#!/usr/bin/env bash
set -euo pipefail
umask 077

fail() { printf '%s\n' "$*" >&2; exit 1; }
root=$(cd -- "$(dirname -- "$0")" && pwd -P)
version=${root##*/}
[[ $version == v0.4.0 || $version == v0.4.1 ]] || fail 'Run from the version directory on vision.'
case "${1:---check}" in
    --check|--apply) mode=${1:---check} ;;
    *) fail 'Usage: install.sh [--check|--apply]' ;;
esac
(( $# <= 1 )) || fail 'Too many arguments.'
[[ $(hostname -s) == vision && $(dpkg --print-architecture) == arm64 ]] ||
    fail 'This installer must run on the vision board as walker.'
[[ $(id -un) == walker ]] || fail 'Run as walker.'
motion=walker@192.168.11.2
ssh_options=(-o BatchMode=yes -o StrictHostKeyChecking=yes -o ConnectTimeout=10)
snapshot="$(dirname -- "$root")/v0.4.0"

(cd "$root" && sha256sum --strict -c SHA256SUMS)
if [[ $version == v0.4.1 ]]; then
    (cd "$snapshot" && sha256sum --strict -c SHA256SUMS)
fi
[[ $(cat /etc/walker/system/soft_version) == v0.4.1 ]] ||
    fail 'Unexpected vision host baseline. This package restores the audited stack on this robot.'
ssh "${ssh_options[@]}" "$motion" \
    'test "$(hostname -s)" = motion && test "$(dpkg --print-architecture)" = amd64 && test "$(cat /etc/walker/system/soft_version)" = v0.4.1'
check_space() {
    local home_required=$1 docker_required=$2
    local root_device home_device docker_free home_free docker_root
    docker_root=$(docker info --format '{{.DockerRootDir}}')
    read -r root_device docker_free < <(sudo -n df -B1 --output=source,avail "$docker_root" | tail -1)
    read -r home_device home_free < <(df -B1 --output=source,avail "$HOME" | tail -1)
    if [[ $root_device == "$home_device" ]]; then
        (( home_free >= home_required + docker_required ))
    else
        (( home_free >= home_required && docker_free >= docker_required ))
    fi
}
motion_image_size=$(stat -c %s "$snapshot/original/motion/images.tar")
vision_image_size=$(stat -c %s "$snapshot/original/vision/images.tar")
gib=$((1024 * 1024 * 1024))
motion_stage_bytes=$((5 * gib))
vision_stage_bytes=$((5 * gib))
if [[ $version == v0.4.1 ]]; then
    # Audited members of the 36,384,182,682 byte OEM tarball.
    vision_stage_bytes=$((vision_stage_bytes + 3904148992 + 32645301248))
    motion_image_size=$((motion_image_size + 3904148992))
    vision_image_size=$((vision_image_size + 32645301248))
fi
check_space "$vision_stage_bytes" "$((vision_image_size + 5 * gib))" ||
    fail 'Insufficient vision space for staging and Docker import, or sudo preflight failed.'
{
    printf 'set -euo pipefail\n'
    declare -f check_space
    printf 'check_space %d %d\n' "$motion_stage_bytes" "$((motion_image_size + 5 * gib))"
} | ssh "${ssh_options[@]}" "$motion" bash -s ||
    fail 'Insufficient motion space for staging and Docker import, or sudo preflight failed.'
if [[ $mode == --check ]]; then
    exit 0
fi

printf '%s\n' '现场确认已获批维护窗口、无人遥操、无录制、物理急停已按下、充电器已拔、机器人高电量。'
read -r -p '输入 RESTORE OFFLINE SDK 继续：' acknowledgement
[[ $acknowledgement == 'RESTORE OFFLINE SDK' ]] || fail 'Canceled.'
stage=$(mktemp -d "$HOME/cruzr-sdk-restore.XXXXXXXX")
remote=$(ssh "${ssh_options[@]}" "$motion" 'umask 077; mktemp -d "$HOME/cruzr-sdk-restore.XXXXXXXX"')
[[ $remote =~ ^/home/walker/cruzr-sdk-restore\.[a-zA-Z0-9]+$ ]] || fail 'Invalid motion staging path.'
printf 'vision staging %s\nmotion staging %s\n' "$stage" "$remote"

install -d "$stage/motion" "$stage/vision"
for side in motion vision; do
    cp -p -- "$root/original/$side/config.tar" "$stage/$side/config.tar"
    cp -p -- "$snapshot/original/$side/current-images.tsv" "$stage/$side/current-images.tsv"
    ln -- "$snapshot/original/$side/images.tar" "$stage/$side/runtime-images.tar"
done
cp -p -- "$root/original/debs/udoke_0.9.6_amd64.deb" "$stage/motion/udoke.deb"
cp -p -- "$root/original/debs/udoke_0.9.6_arm64.deb" "$stage/vision/udoke.deb"
if [[ $version == v0.4.1 ]]; then
    oem="$root/original/utars-udoke-config-v0.4.1.tar.gz"
    # Extract only the two OEM image members, without applying archive paths.
    python3 - "$oem" "$stage" <<'PY'
import pathlib, shutil, sys, tarfile

target = pathlib.Path(sys.argv[2])
sizes = {'motion/images.tar':3904148992, 'vision/images.tar':32645301248}
seen = set()
with tarfile.open(sys.argv[1], 'r|gz') as archive:
    for member in archive:
        name = member.name.removeprefix('./')
        if name not in sizes:
            continue
        if name in seen or not member.isfile() or member.size != sizes[name]:
            raise SystemExit(f'Unexpected archive member: {name}')
        path = target / name
        with archive.extractfile(member) as source, path.with_name('oem-images.tar').open('xb') as dest:
            shutil.copyfileobj(source, dest, length=4 * 1024 * 1024)
        seen.add(name)
if seen != sizes.keys():
    raise SystemExit(f'Missing OEM images: {sorted(sizes.keys() - seen)}')
PY
fi
(cd "$stage/motion" && sha256sum -- config.tar current-images.tsv udoke.deb > SHA256SUMS)
rsync -a -e 'ssh -o BatchMode=yes -o StrictHostKeyChecking=yes -o ConnectTimeout=10' \
    --exclude='*-images.tar' -- "$stage/motion/" "$motion:$remote/"
ssh "${ssh_options[@]}" "$motion" "cd '$remote' && sha256sum --strict -c SHA256SUMS"

verify_images() {
    local manifest=$1 tag id
    while IFS=$'\t' read -r id tag; do
        [[ $(docker image inspect --format '{{.Id}}' "$tag") == "$id" ]]
    done < "$manifest"
}
load_board() {
    local directory=$1
    cd -- "$directory"
    if [[ -f oem-images.tar ]]; then
        docker load -i oem-images.tar
    fi
    docker load -i runtime-images.tar
    verify_images current-images.tsv
}
restore_board() {
    local directory=$1 arch=$2
    cd -- "$directory"
    [[ $(dpkg-deb -f udoke.deb Package) == udoke ]]
    [[ $(dpkg-deb -f udoke.deb Version) == 0.9.6 ]]
    [[ $(dpkg-deb -f udoke.deb Architecture) == "$arch" ]]
    if [[ $(dpkg-query -W -f '${Version}' udoke 2>/dev/null || true) != 0.9.6 ]]; then
        sudo -n dpkg -i udoke.deb
    fi
    tar -cpf "udoke-before.tar" -C "$HOME" .config/udoke/walker
    tar --no-same-owner -xpf config.tar -C / home/walker/.config/udoke/walker
    if [[ $arch == arm64 ]]; then
        if [[ -d "$HOME/.config/udoke/ros2_udesk" ]]; then
            tar -rpf "udoke-before.tar" -C "$HOME" .config/udoke/ros2_udesk
        fi
        tar --no-same-owner -xpf config.tar -C / home/walker/.config/udoke/ros2_udesk
    fi
    # Use the archived Compose and preserve its project-specific entries.
    udoke up -c walker
    if [[ $arch == arm64 ]]; then
        udoke up -c ros2_udesk
    fi
}
if [[ -f "$stage/motion/oem-images.tar" ]]; then
    ssh "${ssh_options[@]}" "$motion" docker load < "$stage/motion/oem-images.tar"
fi
ssh "${ssh_options[@]}" "$motion" docker load < "$stage/motion/runtime-images.tar"
{
    printf 'set -euo pipefail\n'
    declare -f verify_images
    printf 'verify_images %q\n' "$remote/current-images.tsv"
} | ssh "${ssh_options[@]}" "$motion" bash -s
(load_board "$stage/vision")
{
    printf 'set -euo pipefail\n'
    declare -f restore_board
    printf 'restore_board %q amd64\n' "$remote"
} | ssh "${ssh_options[@]}" "$motion" bash -s
(restore_board "$stage/vision" arm64)
printf '%s\n' '现场保持急停。复核两板版本、运行镜像、ROSA、CC、板卡配置和 Pico YAML，再签收。'
