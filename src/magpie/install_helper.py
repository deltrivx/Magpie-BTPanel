# coding: utf-8
"""Magpie-BTPanel 安装/接管辅助：优先接管已有原生部署，缺失时从官方发行版安装。"""
import os, sys, json, re, time, hashlib, secrets, subprocess, urllib.request, shutil

ROOT = '/www/server/magpie'
BIN = ROOT + '/bin/magpie'
RELEASES = ROOT + '/releases'
ENV_FILE = ROOT + '/magpie.env'
UNIT = '/etc/systemd/system/magpie.service'
ASSET = 'magpie-cli-linux-amd64'
API = 'https://api.github.com/repos/yetone/magpie-releases/releases/latest'


def run(args, timeout=180):
    p = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
    return p.returncode, (p.stdout or '').strip(), (p.stderr or '').strip()


def ensure_user():
    if run(['id', 'magpie'])[0] != 0:
        run(['useradd', '--system', '--no-create-home', '--home-dir', ROOT + '/config/home', '--shell', '/usr/sbin/nologin', 'magpie'])


def ensure_perms():
    ensure_user()
    for d in (ROOT, ROOT + '/bin', ROOT + '/releases', ROOT + '/scripts', ROOT + '/config', ROOT + '/config/home', ROOT + '/config/cache', ROOT + '/config/data', ROOT + '/config/state'):
        os.makedirs(d, mode=0o755 if d in (ROOT, ROOT + '/bin', ROOT + '/releases', ROOT + '/scripts') else 0o700, exist_ok=True)
    for p in (ROOT + '/config', ROOT + '/integrations'):
        if os.path.isdir(p):
            run(['chown', '-R', 'magpie:magpie', p])
    if os.path.isdir(ROOT + '/config'):
        os.chmod(ROOT + '/config', 0o700)
        if os.path.isdir(ROOT + '/config/magpie'):
            os.chmod(ROOT + '/config/magpie', 0o700)
    if os.path.isdir(ROOT + '/integrations'):
        run(['chown', '-R', 'root:root', ROOT + '/integrations'])
        os.chmod(ROOT + '/integrations', 0o700)


def write_unit_if_missing():
    if os.path.isfile(UNIT):
        return
    text = '''[Unit]
Description=Magpie AI Gateway
Wants=network-online.target
After=network-online.target

[Service]
Type=simple
User=magpie
Group=magpie
WorkingDirectory=/www/server/magpie
EnvironmentFile=/www/server/magpie/magpie.env
ExecStart=/www/server/magpie/bin/magpie web --addr 127.0.0.1:3430 --no-open
Restart=always
RestartSec=5
TimeoutStopSec=45
CPUQuota=100%
MemoryMax=768M
LimitNOFILE=65535
UMask=0077
NoNewPrivileges=true
PrivateTmp=true

[Install]
WantedBy=multi-user.target
'''
    with open(UNIT, 'w', encoding='utf-8') as f:
        f.write(text)
    os.chmod(UNIT, 0o644)


def write_env_if_missing():
    if os.path.isfile(ENV_FILE):
        return
    key = secrets.token_hex(32)
    lines = [
        'MAGPIE_ADDR=127.0.0.1:3425',
        'MAGPIE_PUBLIC_URL=',
        'MAGPIE_WEB_KEY=' + key,
        'TZ=Asia/Shanghai',
        'HOME=/www/server/magpie/config/home',
        'XDG_CONFIG_HOME=/www/server/magpie/config',
        'XDG_CACHE_HOME=/www/server/magpie/config/cache',
        'XDG_DATA_HOME=/www/server/magpie/config/data',
        'XDG_STATE_HOME=/www/server/magpie/config/state',
    ]
    with open(ENV_FILE, 'w', encoding='utf-8') as f:
        f.write('\n'.join(lines) + '\n')
    os.chmod(ENV_FILE, 0o600)


def ensure_web_key():
    """接管已有部署时若缺少 MAGPIE_WEB_KEY，自动生成补全；已有则保持不变。"""
    if not os.path.isfile(ENV_FILE):
        return False
    with open(ENV_FILE, encoding='utf-8') as f:
        text = f.read()
    if re.search(r'^MAGPIE_WEB_KEY=\S+', text, re.M):
        return False
    key = secrets.token_hex(16)
    lines = [l for l in text.splitlines() if l.strip() and not l.lstrip().startswith('#') and not l.startswith('MAGPIE_WEB_KEY=')]
    lines.append('MAGPIE_WEB_KEY=' + key)
    with open(ENV_FILE, 'w', encoding='utf-8') as f:
        f.write('\n'.join(lines) + '\n')
    os.chmod(ENV_FILE, 0o600)
    return True


def write_wrapper():
    path = '/usr/local/bin/magpie'
    if os.path.exists(path):
        return
    with open(path, 'w', encoding='utf-8') as f:
        f.write('''#!/bin/sh
set -a
. /www/server/magpie/magpie.env
set +a
exec runuser -u magpie -- env HOME="$HOME" XDG_CONFIG_HOME="$XDG_CONFIG_HOME" XDG_CACHE_HOME="$XDG_CACHE_HOME" XDG_DATA_HOME="$XDG_DATA_HOME" XDG_STATE_HOME="$XDG_STATE_HOME" MAGPIE_ADDR="$MAGPIE_ADDR" MAGPIE_PUBLIC_URL="$MAGPIE_PUBLIC_URL" MAGPIE_WEB_KEY="$MAGPIE_WEB_KEY" TZ="$TZ" /www/server/magpie/bin/magpie "$@"
''')
    os.chmod(path, 0o755)


def download_latest():
    req = urllib.request.Request(API, headers={'Accept': 'application/vnd.github+json', 'User-Agent': 'Magpie-BTPanel/1.0'})
    with urllib.request.urlopen(req, timeout=20) as r:
        rel = json.load(r)
    asset = next((a for a in rel.get('assets', []) if a.get('name') == ASSET), None)
    if not asset:
        raise RuntimeError('未找到 Linux AMD64 安装包')
    version = (rel.get('tag_name') or '').lstrip('v')
    d = os.path.join(RELEASES, 'v' + version)
    os.makedirs(d, exist_ok=True)
    target = os.path.join(d, ASSET)
    if not os.path.isfile(target):
        tmp = target + '.download'
        rc, out, err = run(['curl', '-fL', '--retry', '2', '--connect-timeout', '20', '--max-time', '600', '-o', tmp, asset['browser_download_url']], timeout=640)
        if rc != 0:
            raise RuntimeError('下载失败: ' + (err or out)[-200:])
        digest = asset.get('digest') or ''
        if digest.startswith('sha256:'):
            h = hashlib.sha256()
            with open(tmp, 'rb') as f:
                for c in iter(lambda: f.read(1024 * 1024), b''):
                    h.update(c)
            if h.hexdigest() != digest.split(':', 1)[1]:
                os.unlink(tmp)
                raise RuntimeError('SHA-256 校验失败')
        os.chmod(tmp, 0o755)
        os.replace(tmp, target)
    os.chmod(target, 0o755)
    if os.path.islink(BIN):
        tmp = BIN + '.new'
        try: os.unlink(tmp)
        except FileNotFoundError: pass
        os.symlink(target, tmp)
        os.replace(tmp, BIN)
    elif not os.path.exists(BIN):
        os.symlink(target, BIN)
    return version


def main():
    if not os.path.isfile(BIN):
        ensure_user()
        for d in (ROOT, ROOT + '/bin', ROOT + '/releases', ROOT + '/scripts', ROOT + '/config'):
            os.makedirs(d, exist_ok=True)
        ver = download_latest()
        print('已安装 Magpie v' + ver)
    else:
        print('检测到已有原生 Magpie，执行接管模式（不重新下载、不覆盖配置）')
    ensure_perms()
    write_env_if_missing()
    key_added = ensure_web_key()
    if key_added:
        print('已自动生成并写入 MAGPIE_WEB_KEY')
    write_unit_if_missing()
    write_wrapper()
    run(['systemctl', 'daemon-reload'], timeout=30)
    run(['systemctl', 'enable', 'magpie'], timeout=30)
    rc, state, _ = run(['systemctl', 'is-active', 'magpie'], timeout=10)
    if state != 'active':
        rc, out, err = run(['systemctl', 'start', 'magpie'], timeout=60)
        if rc != 0:
            raise RuntimeError('启动失败: ' + (err or out))
        time.sleep(3)
    elif key_added:
        # 新密钥需重启后生效
        run(['systemctl', 'restart', 'magpie'], timeout=60)
        time.sleep(3)
    rc, ver, _ = run([BIN, '--version'], timeout=10)
    print('Magpie 状态: ' + run(['systemctl', 'is-active', 'magpie'], timeout=10)[1] + ' · ' + ver)
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except Exception as e:
        print('[x] ' + str(e))
        sys.exit(1)
