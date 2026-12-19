#!/usr/bin/env bash
set -euo pipefail
panel=/www/server/panel
dst=$panel/plugin/magpie
py=$panel/pyenv/bin/python3
[[ $EUID == 0 && -x $py && $(uname -m) == x86_64 ]] || { echo '需要 root、宝塔面板和 Linux x86_64'; exit 1; }
exec 9>/run/magpie-btpanel-install.lock
flock -n 9 || exit 1
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
repo=deltrivx/Magpie-BTPanel
version=1.0.5
file=magpie-$version.zip
if [[ -n ${1:-} ]]; then
 cp "$1" "$work/$file"
else
 for asset in "$file" SHA256SUMS; do
  curl -fsSL --retry 3 "https://github.com/$repo/releases/download/v$version/$asset" -o "$work/$asset"
 done
 (cd "$work" && sha256sum -c SHA256SUMS)
fi
unset GH_TOKEN GITHUB_TOKEN
"$py" -m zipfile -e "$work/$file" "$work/src"
cd "$work/src"
[[ $(cat version.pl) == "$version" && -f magpie_main.py ]]
"$py" -m py_compile magpie_main.py install_helper.py
if [[ -d $dst ]]; then
 install -d -m 700 /www/backup/magpie-plugin
 backup=$(mktemp /www/backup/magpie-plugin/plugin-XXXXXXXX.tgz)
 tar -czf "$backup" -C "$panel/plugin" magpie
 echo "原插件备份 $backup"
fi
install -d -m 755 "$dst"
install -m 644 ./*.py ./*.html ./*.json ./*.pl ./icon.* "$dst/"
install -m 755 ./*.sh "$dst/"
for dir in "$panel/BTPanel/static/img/soft_ico" "$panel/BTPanel/static/vite/images/soft_ico"; do
 if [[ -d $dir ]]; then
  for ext in png svg; do install -m 644 "icon.$ext" "$dir/ico-magpie.$ext"; done
 fi
done
cd "$dst"
bash install.sh install
systemctl is-active --quiet magpie
echo "Magpie-BTPanel $version 安装完成，请刷新宝塔软件商店。"
