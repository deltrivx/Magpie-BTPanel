# coding: utf-8
"""Magpie AI 网关 - 宝塔本地管理插件"""
import os, re, sys, json, time, shutil, subprocess, hashlib, tarfile, tempfile, secrets, urllib.request, urllib.error, urllib.parse, datetime

PANEL = '/www/server/panel'
ROOT = '/www/server/magpie'
BIN = ROOT + '/bin/magpie'
RELEASES = ROOT + '/releases'
ENV_FILE = ROOT + '/magpie.env'
UNIT = '/etc/systemd/system/magpie.service'
BACKUP = '/www/backup/magpie'
PLUGIN = PANEL + '/plugin/magpie'
DATA = PLUGIN + '/data'
STATE = DATA + '/state.json'
UPDATE_PROGRESS = DATA + '/update-progress.json'
UPDATE_CACHE = DATA + '/update-cache.json'
SERVICE = 'magpie'
SYNC = PLUGIN + '/magpie_main.py'
PY = PANEL + '/pyenv/bin/python3'
API_REPO = 'https://api.github.com/repos/yetone/magpie-releases'
ASSET = 'magpie-cli-linux-amd64'
ENV_HOME = {
    'HOME': ROOT + '/config/home', 'XDG_CONFIG_HOME': ROOT + '/config',
    'XDG_CACHE_HOME': ROOT + '/config/cache', 'XDG_DATA_HOME': ROOT + '/config/data',
    'XDG_STATE_HOME': ROOT + '/config/state',
}


def _run(args, timeout=60, env=None):
    e = os.environ.copy()
    if env:
        e.update(env)
    p = subprocess.run(args, capture_output=True, text=True, timeout=timeout, env=e)
    return p.returncode, p.stdout.strip(), p.stderr.strip()


def _json(path, default=None):
    try:
        with open(path, encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return default


def _save_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path))
    with os.fdopen(fd, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def _read(path):
    try:
        with open(path, encoding='utf-8') as f:
            return f.read()
    except Exception:
        return ''


def _env():
    d = {}
    for line in _read(ENV_FILE).splitlines():
        if '=' in line and not line.lstrip().startswith('#'):
            k, v = line.split('=', 1)
            d[k.strip()] = v.strip()
    return d


def _unit_text():
    return _read(UNIT)


def _web_port():
    m = re.search(r'--addr\s+\S+:(\d+)', _unit_text())
    return int(m.group(1)) if m else 3430


def _public_port():
    try:
        u = urllib.parse.urlsplit(_public_url())
        return u.port or {'https': 443, 'http': 80}.get(u.scheme)
    except ValueError:
        return None


def _gateway_port():
    m = re.search(r':(\d+)$', _env().get('MAGPIE_ADDR', '127.0.0.1:3425'))
    return int(m.group(1)) if m else 3425


def _public_url():
    return _env().get('MAGPIE_PUBLIC_URL', '')


def _api_key():
    s = _json(ROOT + '/config/magpie/settings.json', {})
    return s.get('lanKey', '')


def _webui_url():
    """公开地址 + 自动登录参数 ?k=<MAGPIE_WEB_KEY>，点开即已登录。"""
    pub = _public_url().rstrip('/')
    if not pub:
        return ''
    key = _env().get('MAGPIE_WEB_KEY', '')
    if not key:
        return pub
    return pub + '/?k=' + urllib.parse.quote(key, safe='')

WEB_KEY_RE = re.compile(r'^[A-Za-z0-9._~-]{16,}$')


def _gen_web_key():
    return secrets.token_hex(16)


def _ensure_web_key():
    """取 MAGPIE_WEB_KEY；缺失则生成一个并写回 env（返回 (key, changed)）。"""
    env = _env()
    key = env.get('MAGPIE_WEB_KEY', '').strip()
    if key:
        return key, False
    key = _gen_web_key()
    text = _read(ENV_FILE)
    lines = [l for l in text.splitlines() if l.strip() and not l.lstrip().startswith('#')]
    lines = [l for l in lines if not l.startswith('MAGPIE_WEB_KEY=')]
    lines.append('MAGPIE_WEB_KEY=' + key)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(ENV_FILE))
    with os.fdopen(fd, 'w', encoding='utf-8') as f:
        f.write('\n'.join(lines) + '\n')
    os.chmod(tmp, 0o600)
    os.replace(tmp, ENV_FILE)
    return key, True


def _sanitize(text):
    text = re.sub(r'sk-[A-Za-z0-9_\-]{8,}', 'sk-***', text)
    text = re.sub(r'\?k=[A-Za-z0-9._~-]+', '?k=***', text)
    text = re.sub(r'(?i)Bearer\s+[A-Za-z0-9._\-]+', 'Bearer ***', text)
    return text


def _version_tuple(v):
    nums = re.findall(r'\d+', v or '')
    return tuple(int(x) for x in nums[:4]) if nums else (0,)


def _current_version():
    try:
        rc, out, _ = _run([BIN, '--version'], timeout=10)
        m = re.search(r'(\d+\.\d+\.\d+)', out)
        if m:
            return m.group(1)
    except Exception:
        pass
    try:
        return os.path.basename(os.path.dirname(os.path.realpath(BIN))).lstrip('v')
    except Exception:
        return ''


def _self_check(timeout=6):
    """Return True when local API answers with a model list."""
    try:
        k = _api_key()
        if not k:
            return False
        url = 'http://127.0.0.1:%d/v1/models' % _web_port()
        req = urllib.request.Request(url, headers={'Authorization': 'Bearer ' + k})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.load(r)
            return isinstance(data.get('data'), list) and len(data['data']) > 0
    except Exception:
        return False


def _wait_ready(seconds=30):
    end = time.time() + seconds
    while time.time() < end:
        rc, out, _ = _run(['systemctl', 'is-active', SERVICE], timeout=5)
        if out.strip() == 'active' and _self_check(3):
            return True
        time.sleep(1)
    return False


def _model_counts():
    k = _api_key()
    raw = None
    public = None
    if k:
        try:
            req = urllib.request.Request('http://127.0.0.1:%d/v1/models' % _web_port(), headers={'Authorization': 'Bearer ' + k})
            with urllib.request.urlopen(req, timeout=4) as r:
                raw = len(json.load(r).get('data', []))
        except Exception:
            pass
        url = _public_url()
        if url:
            try:
                req = urllib.request.Request(url.rstrip('/') + '/v1/models', headers={'Authorization': 'Bearer ' + k})
                with urllib.request.urlopen(req, timeout=4) as r:
                    public = len(json.load(r).get('data', []))
            except Exception:
                pass
    return raw, public


def _cli(extra, timeout=12):
    env = _env()
    env.update(ENV_HOME)
    return _run(['/usr/local/bin/magpie'] + extra, timeout=timeout, env=env)


def _backup_snapshot(prefix='upgrade'):
    os.makedirs(BACKUP, mode=0o700, exist_ok=True)
    ts = datetime.datetime.now().strftime('%Y%m%d-%H%M%S')
    target = os.path.join(BACKUP, '%s-%s.tgz' % (prefix, ts))
    fd, tmp = tempfile.mkstemp(dir=BACKUP, suffix='.tgz')
    os.close(fd)
    with tarfile.open(tmp, 'w:gz') as t:
        for name in ('config',):
            p = os.path.join(ROOT, name)
            if os.path.isdir(p):
                def flt(i):
                    base = os.path.basename(i.name)
                    if base.endswith('.lock'):
                        return None
                    parts = i.name.replace('\\', '/').split('/')
                    if 'runtimes' in parts or 'cache' in parts:
                        return None
                    return i
                t.add(p, 'config', filter=flt)
        for p, arc in ((ENV_FILE, 'magpie.env'), (UNIT, 'magpie.service'), (ROOT + '/integrations', 'integrations')):
            if os.path.exists(p):
                t.add(p, arc)
    os.chmod(tmp, 0o600)
    os.replace(tmp, target)
    return target


def _prune_releases(keep=2):
    dirs = []
    for n in os.listdir(RELEASES):
        p = os.path.join(RELEASES, n)
        if os.path.isdir(p) and re.match(r'^v?\d', n):
            dirs.append((_version_tuple(n), n))
    dirs.sort(reverse=True)
    current = os.path.basename(os.path.dirname(os.path.realpath(BIN)))
    keep_names = set()
    if current:
        keep_names.add(current)
    for _, n in dirs:
        if len(keep_names) >= keep:
            break
        keep_names.add(n)
    for _, n in dirs:
        if n not in keep_names:
            shutil.rmtree(os.path.join(RELEASES, n), ignore_errors=True)


def _switch_release(version):
    tag = version if version.startswith('v') else 'v' + version
    d = os.path.join(RELEASES, tag)
    b = os.path.join(d, ASSET)
    if not os.path.isfile(b):
        b = os.path.join(d, 'magpie')
    if not os.path.isfile(b):
        raise RuntimeError('未找到版本目录或程序文件: ' + tag)
    os.chmod(b, 0o755)
    os.makedirs(os.path.dirname(BIN), exist_ok=True)
    tmp = BIN + '.next'
    try: os.unlink(tmp)
    except FileNotFoundError: pass
    os.symlink(b, tmp)
    os.replace(tmp, BIN)


def _restart_and_check(seconds=30):
    rc, out, err = _run(['systemctl', 'restart', SERVICE], timeout=60)
    if rc != 0:
        raise RuntimeError('服务重启失败: ' + _sanitize(err or out))
    if not _wait_ready(seconds):
        raise RuntimeError('服务启动后健康检查失败')



def _update_progress(state, percent, phase, msg='', version='', pid=None):
    d = {'state': state, 'percent': int(max(0, min(100, percent))), 'phase': phase,
         'msg': msg, 'version': version, 'time': time.time(), 'pid': pid if pid is not None else os.getpid()}
    try:
        os.makedirs(DATA, exist_ok=True)
        _save_json(UPDATE_PROGRESS, d)
    except Exception:
        pass
    return d


def run_update_job(version):
    """后台更新任务：下载（带字节进度）-> 校验 -> 自检 -> 备份 -> 切换 -> 重启健康检查 -> 清理。"""
    version = str(version or '').strip().lstrip('v')
    if not re.match(r'^\d+\.\d+\.\d+$', version):
        _update_progress('error', 0, '校验版本', '版本号格式无效', version)
        return
    try:
        tag = 'v' + version
        _update_progress('running', 3, '准备更新', '准备更新到 v' + version, version)
        dirp = os.path.join(RELEASES, tag)
        b = os.path.join(dirp, ASSET)
        alt = os.path.join(dirp, 'magpie')
        if os.path.isfile(alt) and not os.path.isfile(b):
            b = alt
        if not os.path.isfile(b):
            _update_progress('running', 6, '获取发行信息', '正在获取 v%s 发行信息...' % version, version)
            req = urllib.request.Request(API_REPO + '/releases/tags/' + tag,
                                         headers={'Accept': 'application/vnd.github+json', 'User-Agent': 'Magpie-BTPanel/1.0'})
            try:
                with urllib.request.urlopen(req, timeout=20) as r:
                    rel = json.load(r)
            except Exception as e:
                _update_progress('error', 6, '获取发行信息', '无法获取该版本发行信息: ' + _sanitize(str(e)), version)
                return
            asset = next((a for a in rel.get('assets', []) if a.get('name') == ASSET), None)
            if not asset:
                _update_progress('error', 6, '获取发行信息', '该版本没有 Linux AMD64 安装包', version)
                return
            os.makedirs(dirp, exist_ok=True)
            tmp = b + '.download'
            total = int(asset.get('size') or 0)
            _update_progress('running', 8, '下载安装包', '正在下载 v%s 安装包...' % version, version)
            try:
                p = subprocess.Popen(['curl', '-fsSL', '--retry', '2', '--connect-timeout', '20', '--max-time', '600', '-o', tmp, asset['browser_download_url']],
                                     stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
            except Exception as e:
                _update_progress('error', 8, '下载安装包', '无法启动下载: ' + _sanitize(str(e)), version)
                return
            t0 = time.time(); last = 8
            while p.poll() is None:
                if time.time() - t0 > 660:
                    try: p.kill()
                    except Exception: pass
                    _update_progress('error', last, '下载安装包', '下载超时', version)
                    return
                try: size = os.path.getsize(tmp)
                except Exception: size = 0
                if total > 0:
                    pct = 8 + min(52, int(52.0 * size / total))
                    if pct > last: last = pct
                    _update_progress('running', last, '下载安装包', '正在下载：%.1f MB / %.1f MB' % (size / 1048576.0, total / 1048576.0), version)
                else:
                    _update_progress('running', last, '下载安装包', '正在下载：%.1f MB' % (size / 1048576.0), version)
                time.sleep(0.8)
            if p.returncode != 0:
                err = b''
                try: err = p.stderr.read() or b''
                except Exception: pass
                try: os.unlink(tmp)
                except Exception: pass
                _update_progress('error', last, '下载安装包', '下载失败: ' + _sanitize(err.decode('utf-8', 'ignore'))[-300:], version)
                return
            _update_progress('running', 62, '校验安装包', '正在校验 SHA-256...', version)
            digest = (asset.get('digest') or '')
            if digest.startswith('sha256:'):
                h = hashlib.sha256()
                with open(tmp, 'rb') as f:
                    for chunk in iter(lambda: f.read(1024 * 1024), b''):
                        h.update(chunk)
                if h.hexdigest() != digest.split(':', 1)[1]:
                    try: os.unlink(tmp)
                    except Exception: pass
                    _update_progress('error', 62, '校验安装包', '安装包 SHA-256 校验失败', version)
                    return
            os.chmod(tmp, 0o755)
            _update_progress('running', 68, '自检新版本', '正在运行新版本自检...', version)
            rc, out, _ = _run([tmp, '--version'], timeout=10)
            if version not in out:
                try: os.unlink(tmp)
                except Exception: pass
                _update_progress('error', 68, '自检新版本', '新版本程序自检失败: ' + _sanitize(out[:120]), version)
                return
            os.replace(tmp, b)
        else:
            _update_progress('running', 62, '校验安装包', '安装包已存在，跳过下载', version)
        old_link = os.path.realpath(BIN)
        old_env = _read(ENV_FILE); old_unit = _unit_text()
        _update_progress('running', 75, '备份配置', '正在备份当前配置...', version)
        _backup_snapshot('upgrade')
        _update_progress('running', 80, '切换版本', '正在切换到 v' + version + '...', version)
        _switch_release(tag)
        ensure_owner()
        try:
            _update_progress('running', 85, '重启服务', '正在重启 Magpie 服务...', version)
            rc, out, err = _run(['systemctl', 'restart', SERVICE], timeout=60)
            if rc != 0:
                raise RuntimeError('服务重启失败: ' + _sanitize(err or out))
            _update_progress('running', 90, '健康检查', '等待服务就绪并检查健康状态...', version)
            if not _wait_ready(30):
                raise RuntimeError('服务启动后健康检查失败')
            _update_progress('running', 96, '清理旧版本', '正在清理旧版本...', version)
            try: _prune_releases(2)
            except Exception: pass
            _update_progress('done', 100, '更新完成', '已更新到 v%s 并重启成功' % version, version)
        except Exception as e:
            try:
                _switch_release(os.path.basename(os.path.dirname(old_link)))
                with open(ENV_FILE, 'w', encoding='utf-8') as f: f.write(old_env)
                with open(UNIT, 'w', encoding='utf-8') as f: f.write(old_unit)
                _run(['systemctl', 'daemon-reload'], timeout=15)
                _run(['systemctl', 'restart', SERVICE], timeout=60)
            except Exception:
                pass
            _update_progress('error', 90, '更新失败', '更新失败，已回滚旧版本: ' + _sanitize(str(e)), version)
    except Exception as e:
        _update_progress('error', 0, '更新异常', '更新异常: ' + _sanitize(str(e)), version)


class magpie_main:
    # ---------- 概览 ----------
    def get_status(self, get=None):
        rc, state, _ = _run(['systemctl', 'show', SERVICE, '--property=ActiveState,SubState,UnitFileState,MainPID,NRestarts,ExecMainStartTimestamp,MemoryCurrent,CPUUsageNSec,FragmentPath'], timeout=10)
        props = {}
        for line in state.splitlines():
            if '=' in line:
                k, v = line.split('=', 1)
                props[k] = v
        pid = props.get('MainPID', '0')
        cpu = rss = uptime = None
        if pid and pid != '0':
            _, out, _ = _run(['ps', '-o', '%cpu=,rss=,etimes=', '-p', pid], timeout=5)
            parts = out.split()
            if len(parts) >= 3:
                cpu = float(parts[0]); rss = int(parts[1]); uptime = int(parts[2])
        active = props.get('ActiveState') == 'active'
        raw, public = _model_counts()
        groups = 0
        try:
            rc2, g, _ = _cli(['groups'])
            if rc2 == 0:
                groups = sum(1 for line in g.splitlines() if ' found ' in line)
        except Exception:
            pass
        providers = None
        try:
            rc3, p, _ = _cli(['providers'])
            if rc3 == 0:
                providers = sum(1 for line in p.splitlines() if line.strip())
        except Exception:
            pass
        ver = _current_version()
        return {
            'status': active,
            'active_state': props.get('ActiveState', 'unknown'),
            'sub_state': props.get('SubState', ''),
            'enabled': props.get('UnitFileState') == 'enabled',
            'pid': pid,
            'restarts': props.get('NRestarts'),
            'started': props.get('ExecMainStartTimestamp', ''),
            'cpu_percent': cpu,
            'memory_bytes': rss * 1024 if rss is not None else None,
            'memory_limit_bytes': it_mem_limit(props.get('MemoryCurrent')),
            'uptime_seconds': uptime,
            'version': ver,
            'web_port': _web_port(),
            'gateway_port': _web_port(),
            'internal_gateway_port': _gateway_port(),
            'public_port': _public_port(),
            'public_url': _public_url(),
            'webui_url': _webui_url(),
            'user': 'magpie',
            'models_raw': raw,
            'models_public': public,
            'auto_groups': groups,
            'providers': providers,
            'healthy': active and _self_check(4),
            'api_ok': _self_check(4),
            'panel_version': self._panel_version(),
            'plugin_version': '1.0.7',
        }

    def _panel_version(self):
        try:
            with open(PANEL + '/class/common.py', encoding='utf-8', errors='ignore') as f:
                pass
        except Exception:
            pass
        try:
            out = subprocess.check_output(['/www/server/panel/pyenv/bin/python3', '-c', 'import sys;sys.path.insert(0,"/www/server/panel/class");import public;print(public.version())'], timeout=10, text=True)
            return out.strip()
        except Exception:
            return '未知'

    # ---------- 服务控制 ----------
    def start_service(self, get=None):
        return self._action(['systemctl', 'start', SERVICE], '启动')

    def stop_service(self, get=None):
        return self._action(['systemctl', 'stop', SERVICE], '停止')

    def restart_service(self, get=None):
        return self._action(['systemctl', 'restart', SERVICE], '重启')

    def enable_service(self, get=None):
        return self._action(['systemctl', 'enable', SERVICE], '开启开机自启')

    def disable_service(self, get=None):
        return self._action(['systemctl', 'disable', SERVICE], '关闭开机自启')

    def _action(self, cmd, label):
        try:
            rc, out, err = _run(cmd, timeout=60)
            if rc != 0:
                return {'status': False, 'msg': '%s失败: %s' % (label, _sanitize(err or out))}
            time.sleep(1.5)
            return {'status': True, 'msg': label + '成功'}
        except Exception as e:
            return {'status': False, 'msg': label + '失败: ' + str(e)}

    def repair_service(self, get=None):
        """校验二进制、所有权、systemd unit 并重启检查。"""
        try:
            if not os.path.isfile(BIN):
                return {'status': False, 'msg': 'Magpie 程序不存在，请重新安装或更新'}
            ensure_owner()
            _run(['systemctl', 'daemon-reload'], timeout=15)
            _run(['systemctl', 'enable', SERVICE], timeout=15)
            _restart_and_check()
            return {'status': True, 'msg': '修复完成，服务健康'}
        except Exception as e:
            return {'status': False, 'msg': '修复失败: ' + _sanitize(str(e))}

    # ---------- 配置 ----------
    def get_config(self, get=None):
        try:
            _, changed = _ensure_web_key()
            if changed:
                _restart_and_check()
        except Exception:
            pass
        env = _env()
        unit = _unit_text()
        m_cpu = re.search(r'^CPUQuota=(\d+)%', unit, re.M)
        m_mem = re.search(r'^MemoryMax=(\S+)', unit, re.M)
        m_tz = env.get('TZ', 'Asia/Shanghai')
        return {
            'status': True,
            'web_port': _web_port(),
            'gateway_port': _web_port(),
            'internal_gateway_port': _gateway_port(),
            'public_port': _public_port(),
            'public_url': env.get('MAGPIE_PUBLIC_URL', ''),
            'cpu_quota': int(m_cpu.group(1)) if m_cpu else 100,
            'memory_max': m_mem.group(1) if m_mem else '768M',
            'timezone': m_tz,
            'auto_restart': 'Restart=always' in unit,
            'web_key_configured': bool(env.get('MAGPIE_WEB_KEY')),
            'web_key': env.get('MAGPIE_WEB_KEY', ''),
            'install_dir': ROOT,
            'user': 'magpie',
            'version': _current_version(),
        }

    def save_config(self, get):
        try:
            def gp(name, default=None):
                try:
                    return get.get(name, default)
                except Exception:
                    return getattr(get, name, default)
            web_port = int(gp('web_port', _web_port()))
            gw_port = _gateway_port()
            if not (1 <= web_port <= 65535 and 1 <= gw_port <= 65535):
                return {'status': False, 'msg': '端口范围无效'}
            if web_port == gw_port:
                return {'status': False, 'msg': '此端口已用于内部监听，请选择其他共用入口端口'}
            pub = str(gp('public_url', _public_url()) or '').strip().rstrip('/')
            if pub and not re.match(r'^https?://[^\s/]+$', pub):
                return {'status': False, 'msg': '外部访问地址格式不正确，例如 https://magpie.example.com'}
            cpu = int(gp('cpu_quota', 100))
            if not (10 <= cpu <= 1000):
                return {'status': False, 'msg': 'CPU 限制建议 10-1000%'}
            mem = str(gp('memory_max', '768M')).strip().upper()
            if not re.match(r'^\d+[MG]$', mem):
                return {'status': False, 'msg': '内存限制格式如 768M 或 1G'}
            tz = str(gp('timezone', 'Asia/Shanghai')).strip()
            if not re.match(r'^[A-Za-z0-9_+\-/]+$', tz):
                return {'status': False, 'msg': '时区格式无效'}
            raw_key = gp('web_key', None)
            if raw_key is None:
                web_key = _env().get('MAGPIE_WEB_KEY', '').strip() or _gen_web_key()
            else:
                web_key = str(raw_key).strip()
                if not web_key:
                    web_key = _gen_web_key()
                elif not WEB_KEY_RE.match(web_key):
                    return {'status': False, 'msg': 'WebUI 登录密钥至少 16 位，只能包含字母、数字和 - . _ ~'}
            old_env = _read(ENV_FILE); old_unit = _unit_text()
            _backup_snapshot('config')
            env = _env()
            env['MAGPIE_ADDR'] = '127.0.0.1:%d' % gw_port
            env['MAGPIE_PUBLIC_URL'] = pub
            env['MAGPIE_WEB_KEY'] = web_key
            env['TZ'] = tz
            keys = ['MAGPIE_ADDR', 'MAGPIE_PUBLIC_URL', 'MAGPIE_WEB_KEY', 'TZ', 'HOME', 'XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME', 'XDG_STATE_HOME']
            lines = []
            for k in keys:
                if k in env:
                    lines.append('%s=%s' % (k, env[k]))
            fd, tmp = tempfile.mkstemp(dir=os.path.dirname(ENV_FILE))
            with os.fdopen(fd, 'w', encoding='utf-8') as f:
                f.write('\n'.join(lines) + '\n')
            os.chmod(tmp, 0o600); os.replace(tmp, ENV_FILE)
            unit = old_unit
            unit = re.sub(r'(ExecStart=\S+ web --addr )\S+', r'\g<1>127.0.0.1:%d' % web_port, unit)
            unit = re.sub(r'^CPUQuota=\d+%', 'CPUQuota=%d%%' % cpu, unit, flags=re.M)
            unit = re.sub(r'^MemoryMax=\S+', 'MemoryMax=' + mem, unit, flags=re.M)
            if 'Restart=always' not in unit:
                unit = unit.replace('[Service]', '[Service]\nRestart=always\nRestartSec=5')
            with open(UNIT, 'w', encoding='utf-8') as f:
                f.write(unit)
            os.chmod(UNIT, 0o644)
            _run(['systemctl', 'daemon-reload'], timeout=20)
            try:
                _restart_and_check()
            except Exception as e:
                with open(ENV_FILE, 'w', encoding='utf-8') as f: f.write(old_env)
                with open(UNIT, 'w', encoding='utf-8') as f: f.write(old_unit)
                _run(['systemctl', 'daemon-reload'], timeout=20)
                _run(['systemctl', 'restart', SERVICE], timeout=60)
                return {'status': False, 'msg': '配置未生效，已回滚: ' + _sanitize(str(e))}
            return {'status': True, 'msg': '配置已保存并重启生效'}
        except Exception as e:
            return {'status': False, 'msg': '保存失败: ' + _sanitize(str(e))}

    # ---------- 版本管理 ----------
    def list_versions(self, get=None):
        cur = os.path.basename(os.path.dirname(os.path.realpath(BIN)))
        items = []
        if os.path.isdir(RELEASES):
            for n in sorted(os.listdir(RELEASES), key=_version_tuple, reverse=True):
                p = os.path.join(RELEASES, n)
                b = os.path.join(p, ASSET)
                if not os.path.isfile(b):
                    b = os.path.join(p, 'magpie')
                if os.path.isdir(p) and os.path.isfile(b):
                    items.append({'tag': n, 'version': n.lstrip('v'), 'current': n == cur, 'size': os.path.getsize(b)})
        return {'status': True, 'current': cur, 'versions': items}

    def check_plugin_update(self, get=None):
        try:
            url = 'https://api.github.com/repos/deltrivx/Magpie-BTPanel/releases/latest'
            with urllib.request.urlopen(url, timeout=12) as response:
                release = json.load(response)
            tag = release['tag_name']
            current = _read(PLUGIN + '/version.pl').strip()
            if not all(re.fullmatch(r'\d+\.\d+\.\d+', v) for v in (current, tag[1:])) or not tag.startswith('v'):
                raise ValueError('插件版本号异常')
            version = tag[1:]
            name = 'magpie-' + version + '.zip'
            asset = next((a for a in release['assets'] if a['name'] == name), {})
            digest = asset.get('digest') or ''
            if not re.fullmatch('sha256:[a-f0-9]{64}', digest):
                raise ValueError('插件安装包或 SHA-256 尚未就绪')
            return dict(status=True, current=current, version=version, digest=digest,
                        has_update=_version_tuple(version) > _version_tuple(current))
        except Exception as e:
            return dict(status=False, msg='检查插件更新失败 ' + _sanitize(str(e)))

    def apply_plugin_update(self, get):
        import fcntl, zipfile, io
        try:
            with open('/run/magpie-btpanel-install.lock', 'a') as lock:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                if self.get_update_progress().get('state') == 'running':
                    raise ValueError('请等待 Magpie 更新结束')
                r = self.check_plugin_update()
                if not r['status']:
                    return r
                v = r['version']
                if not r['has_update'] or get.get('version') != v or get.get('digest') != r['digest']:
                    raise ValueError('版本或安装包已变化，请重新检查插件更新')
                url = 'https://github.com/deltrivx/Magpie-BTPanel/releases/download/v%s/magpie-%s.zip' % (v, v)
                with urllib.request.urlopen(url, timeout=30) as response:
                    data = response.read(8 * 1024 * 1024)
                if 'sha256:' + hashlib.sha256(data).hexdigest() != r['digest']:
                    raise ValueError('插件校验失败')
                files = 'icon.png icon.svg install.sh install_helper.py repair.sh uninstall.sh upgrade.sh index.html info.json magpie_main.py version.pl'.split()
                with zipfile.ZipFile(io.BytesIO(data)) as z:
                    if sorted(z.namelist()) != sorted(files) or sum(i.file_size for i in z.infolist()) > 16777216:
                        raise ValueError('插件文件清单异常')
                    payload = {f:z.read(f) for f in files}
                info = json.loads(payload['info.json'])
                if info['name'] != 'magpie' or info['versions'] != v or payload['version.pl'].decode().strip() != v:
                    raise ValueError('安装包版本不符')
                for f in files:
                    if f.endswith('.py'):
                        compile(payload[f], f, 'exec')
                folder = '/www/backup/magpie-plugin'
                os.makedirs(folder, 0o700, exist_ok=True)
                with tempfile.NamedTemporaryFile(dir=folder, suffix='.tgz', delete=False) as backup:
                    with tarfile.open(fileobj=backup, mode='w:gz') as archive:
                        archive.add(PLUGIN, 'magpie')
                with tempfile.TemporaryDirectory(dir=PLUGIN) as stage:
                    for f in files:
                        shutil.copy2(PLUGIN+'/'+f, stage+'/old-'+f)
                        with open(stage+'/'+f, 'wb') as out:
                            out.write(payload[f])
                        os.chmod(stage+'/'+f, 0o755 if f.endswith('.sh') else 0o644)
                    changed = []
                    try:
                        for f in files:
                            os.replace(stage+'/'+f, PLUGIN+'/'+f)
                            changed.append(f)
                    except Exception:
                        for f in reversed(changed):
                            os.replace(stage+'/old-'+f, PLUGIN+'/'+f)
                        raise
                return dict(status=True, msg='插件已更新至 v'+v+'，请关闭并重新打开插件。')
        except Exception as e:
            return dict(status=False, msg='插件更新失败 ' + _sanitize(str(e)))

    def check_update(self, get=None):
        force = False
        try: force = str(get.get('force', '')).lower() in ('1', 'true', 'yes')
        except Exception: pass
        try:
            cache = _json(UPDATE_CACHE, {})
            now = time.time()
            if not force and cache.get('data') and now - cache.get('time', 0) < 6 * 3600:
                data = cache['data']
            else:
                req = urllib.request.Request(API_REPO + '/releases/latest', headers={'Accept': 'application/vnd.github+json', 'User-Agent': 'Magpie-BTPanel/1.0'})
                with urllib.request.urlopen(req, timeout=15) as r:
                    rel = json.load(r)
                asset = next((a for a in rel.get('assets', []) if a.get('name') == ASSET), None)
                if not asset:
                    return {'status': False, 'msg': '未找到当前平台官方安装包'}
                data = {
                    'tag': rel.get('tag_name', ''),
                    'version': (rel.get('tag_name') or '').lstrip('v'),
                    'name': rel.get('name', ''),
                    'published_at': rel.get('published_at', ''),
                    'html_url': rel.get('html_url', ''),
                    'body': (rel.get('body') or '')[:8000],
                    'asset_url': asset.get('browser_download_url', ''),
                    'asset_size': asset.get('size'),
                    'asset_digest': asset.get('digest', ''),
                }
                _save_json(UPDATE_CACHE, {'time': now, 'data': data})
            cur = _current_version()
            data = dict(data)
            data['current'] = cur
            data['has_update'] = _version_tuple(data.get('version')) > _version_tuple(cur)
            data['cached'] = not force
            data['status'] = True
            return data
        except Exception as e:
            return {'status': False, 'msg': '检查更新失败: ' + _sanitize(str(e))}

    def apply_update(self, get=None):
        """启动后台更新任务并立即返回；前端通过 get_update_progress 轮询进度。"""
        try:
            version = ''
            try: version = str(get.get('version', '')).strip().lstrip('v')
            except Exception: pass
            if not version:
                chk = self.check_update(get)
                if not chk.get('status'):
                    return chk
                version = chk['version']
            if not re.match(r'^\d+\.\d+\.\d+$', version):
                return {'status': False, 'msg': '版本号格式无效'}
            cur = _json(UPDATE_PROGRESS, {}) or {}
            if cur.get('state') == 'running':
                pid = cur.get('pid')
                alive = False
                try:
                    if pid: os.kill(int(pid), 0); alive = True
                except Exception:
                    alive = False
                if alive:
                    return {'status': False, 'msg': '已有更新任务正在进行，请稍候'}
            _update_progress('running', 1, '启动更新', '正在启动更新任务 v' + version, version, pid=0)
            code = "import sys; sys.path.insert(0, %r); import magpie_main; magpie_main.run_update_job(%r)" % (PLUGIN, version)
            p = subprocess.Popen([PY, '-c', code], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL, start_new_session=True, close_fds=True)
            d = _json(UPDATE_PROGRESS, {}) or {}
            d['pid'] = p.pid
            _save_json(UPDATE_PROGRESS, d)
            return {'status': True, 'started': True, 'msg': '更新任务已启动', 'version': version}
        except Exception as e:
            return {'status': False, 'msg': '启动更新失败: ' + _sanitize(str(e))}

    def get_update_progress(self, get=None):
        d = _json(UPDATE_PROGRESS, None)
        if not isinstance(d, dict):
            return {'status': True, 'state': 'idle', 'percent': 0, 'phase': '', 'msg': ''}
        d = dict(d); d['status'] = True
        if d.get('state') == 'running':
            pid = d.get('pid')
            alive = False
            try:
                if pid and int(pid) > 0: os.kill(int(pid), 0); alive = True
            except Exception:
                alive = False
            if not alive and time.time() - d.get('time', 0) > 20:
                d['state'] = 'error'
                d['msg'] = '更新进程已退出（可能异常终止），请查看插件日志或重试'
        return d

    def rollback_version(self, get):
        try:
            version = str(get.get('version', '')).strip()
            if not re.match(r'^v?\d+\.\d+\.\d+$', version):
                return {'status': False, 'msg': '版本号无效'}
            tag = version if version.startswith('v') else 'v' + version
            d = os.path.join(RELEASES, tag)
            if not os.path.isdir(d):
                return {'status': False, 'msg': '目标版本不存在'}
            if tag == os.path.basename(os.path.dirname(os.path.realpath(BIN))):
                return {'status': False, 'msg': '已经是当前版本'}
            old = os.path.realpath(BIN)
            backup = _backup_snapshot('rollback')
            _switch_release(tag)
            try:
                _restart_and_check()
                return {'status': True, 'msg': '已回滚到 ' + tag, 'version': tag.lstrip('v'), 'backup': backup}
            except Exception as e:
                _switch_release(os.path.basename(os.path.dirname(old)))
                _run(['systemctl', 'restart', SERVICE], timeout=60)
                return {'status': False, 'msg': '回滚失败，已恢复原版本: ' + _sanitize(str(e))}
        except Exception as e:
            return {'status': False, 'msg': '回滚异常: ' + _sanitize(str(e))}

    # ---------- 日志 ----------
    def get_logs(self, get=None):
        try:
            limit = int(get.get('lines', 200)) if get is not None else 200
        except Exception:
            limit = 200
        limit = max(20, min(limit, 2000))
        src = 'service'
        try: src = str(get.get('source', 'service'))
        except Exception: pass
        try:
            if src == 'sync':
                d = DATA + '/ai/logs'
                files = sorted([os.path.join(d, f) for f in os.listdir(d) if f.endswith('.log')]) if os.path.isdir(d) else []
                text = ''
                for f in files[-3:]:
                    text += _read(f)
                lines = text.splitlines()[-limit:]
            elif src == 'update':
                log = DATA + '/update.log'
                lines = _read(log).splitlines()[-limit:]
            else:
                rc, out, err = _run(['journalctl', '-u', SERVICE, '-n', str(limit), '--no-pager', '-o', 'short-iso'], timeout=15)
                lines = (out or err).splitlines()
            return {'status': True, 'source': src, 'lines': _sanitize('\n'.join(lines)).splitlines(), 'count': len(lines)}
        except Exception as e:
            return {'status': False, 'msg': '读取日志失败: ' + str(e), 'lines': []}

    # ---------- 备份 ----------
    def list_backups(self, get=None):
        items = []
        if os.path.isdir(BACKUP):
            for n in sorted(os.listdir(BACKUP)):
                p = os.path.join(BACKUP, n)
                if os.path.isfile(p) and n.endswith('.tgz'):
                    st = os.stat(p)
                    items.append({'name': n, 'size': st.st_size, 'mtime': int(st.st_mtime), 'time': datetime.datetime.fromtimestamp(st.st_mtime).strftime('%Y-%m-%d %H:%M')})
        items.sort(key=lambda x: x['name'], reverse=True)
        bt = 0
        d = os.path.join(BACKUP, 'btpanel-ai')
        if os.path.isdir(d):
            bt = len([x for x in os.listdir(d) if os.path.isdir(os.path.join(d, x))])
        return {'status': True, 'backups': items, 'btpanel_backups': bt, 'backup_dir': BACKUP}

    def backup_now(self, get=None):
        try:
            rc, out, err = _run(['bash', '/www/server/cron/741e3a8fc93edd5e513aaa2cf3d32e82'], timeout=300)
            if rc != 0:
                return {'status': False, 'msg': '备份失败: ' + _sanitize(err or out)[-300:]}
            return {'status': True, 'msg': '备份完成'}
        except Exception as e:
            return {'status': False, 'msg': '备份失败: ' + str(e)}

    def delete_backup(self, get):
        try:
            name = str(get.get('backup_name', ''))
            if not re.match(r'^(daily|weekly|upgrade|rollback|config)-[0-9A-Za-z\-]+\.tgz$', name):
                return {'status': False, 'msg': '备份文件名无效'}
            p = os.path.join(BACKUP, name)
            if not os.path.isfile(p):
                return {'status': False, 'msg': '备份不存在'}
            os.unlink(p)
            return {'status': True, 'msg': '已删除备份'}
        except Exception as e:
            return {'status': False, 'msg': '删除失败: ' + str(e)}

    def restore_backup(self, get):
        try:
            name = str(get.get('backup_name', ''))
            if not re.match(r'^(daily|weekly|upgrade|rollback|config)-[0-9A-Za-z\-]+\.tgz$', name):
                return {'status': False, 'msg': '备份文件名无效'}
            p = os.path.join(BACKUP, name)
            if not os.path.isfile(p):
                return {'status': False, 'msg': '备份不存在'}
            safety = _backup_snapshot('config')
            tmp = tempfile.mkdtemp(prefix='magpie-restore-')
            try:
                with tarfile.open(p, 'r:gz') as t:
                    names = [m for m in t.getmembers() if m.name.startswith('config/') or m.name in ('magpie.env', 'magpie.service')]
                    t.extractall(tmp, members=names, filter='data')
            finally:
                pass
            _run(['systemctl', 'stop', SERVICE], timeout=60)
            try:
                cfg = os.path.join(tmp, 'config')
                if os.path.isdir(cfg):
                    dst = ROOT + '/config'
                    for n in os.listdir(cfg):
                        src = os.path.join(cfg, n); d = os.path.join(dst, n)
                        if os.path.isdir(src):
                            if os.path.exists(d): shutil.rmtree(d)
                            shutil.copytree(src, d)
                        else:
                            shutil.copy2(src, d)
                if os.path.isfile(os.path.join(tmp, 'magpie.env')):
                    shutil.copy2(os.path.join(tmp, 'magpie.env'), ENV_FILE)
                    os.chmod(ENV_FILE, 0o600)
                if os.path.isfile(os.path.join(tmp, 'magpie.service')):
                    shutil.copy2(os.path.join(tmp, 'magpie.service'), UNIT)
                    os.chmod(UNIT, 0o644)
                ensure_owner()
                _run(['systemctl', 'daemon-reload'], timeout=20)
                _restart_and_check()
                return {'status': True, 'msg': '已从备份恢复并重启成功', 'safety_backup': safety}
            except Exception as e:
                try:
                    _run(['systemctl', 'restart', SERVICE], timeout=60)
                except Exception:
                    pass
                return {'status': False, 'msg': '恢复失败: ' + _sanitize(str(e)) + '；原配置备份在 ' + safety}
            finally:
                shutil.rmtree(tmp, ignore_errors=True)
        except Exception as e:
            return {'status': False, 'msg': '恢复异常: ' + _sanitize(str(e))}

    # ---------- 宝塔 AI 集成 ----------
    def get_ai_sync(self, get=None):
        try:
            cfg = _json(PANEL + '/data/agent/config.json', {})
            custom = _json(PANEL + '/data/agent/custom_providers.json', {})
            state = _json(DATA + '/ai/sync-state.json', {})
            magpie_models = [m for m in custom.get('models', []) if m.get('provider_name') == 'Magpie']
            last = state.get('last_success')
            logdir = DATA + '/ai/logs'
            lastlog = ''
            if os.path.isdir(logdir):
                files = sorted([os.path.join(logdir, f) for f in os.listdir(logdir) if f.endswith('.log')], key=os.path.getmtime)
                if files:
                    lines = _read(files[-1]).splitlines()
                    lastlog = lines[-1] if lines else ''
            return {'status': True, 'default_model': cfg.get('default_model', ''), 'enabled_total': len(cfg.get('models', [])), 'magpie_models': len(magpie_models), 'managed': len(state.get('managed', {})), 'pending': len(state.get('missing', {})), 'last_success': last, 'last_success_text': datetime.datetime.fromtimestamp(last).strftime('%Y-%m-%d %H:%M:%S') if last else '', 'last_log': _sanitize(lastlog), 'sync_enabled': _run(['systemctl','is-active',TIMER+'.timer'])[0]==0, 'minutes': _json(SCHEDULE,{}).get('minutes',30), 'removed': state.get('removed',0)}
        except Exception as e:
            return {'status': False, 'msg': str(e)}

    def sync_now(self, get=None):
        try:
            rc, out, err = _run([PY, SYNC, '--sync-ai'], timeout=120)
            msg = _sanitize(out or err)
            return {'status': rc == 0, 'msg': msg[-400:]}
        except Exception as e:
            return {'status': False, 'msg': '同步失败: ' + str(e)}


    def save_ai_schedule(self, get):
        import fcntl
        try:
            mins = int(get.get('minutes', 30))
            if not 1 <= mins <= 1440 or str(get.get('enabled')) not in ('0','1'):
                return dict(status=False, msg='同步周期须为 1 至 1440 分钟')
            enabled = str(get.get('enabled')) == '1'
            with open('/run/magpie-btpanel-schedule.lock','a') as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                old = _json(SCHEDULE, {'enabled':False,'minutes':30})
                try:
                    _schedule(enabled, mins)
                    _save_json(SCHEDULE, dict(enabled=enabled, minutes=mins))
                except Exception:
                    _schedule(old['enabled'], old['minutes'])
                    raise
            return dict(status=True,msg='已保存同步设置')
        except Exception as e:
            return dict(status=False,msg='设置失败 '+_sanitize(str(e)))


TIMER = 'magpie-btpanel-sync'
SCHEDULE = DATA + '/schedule.json'


def _schedule(enabled, mins):
    def ctl(*args):
        rc, out, err = _run(['systemctl', *args], timeout=25)
        if rc: raise RuntimeError(err or out)
    units = {'service': '''[Unit]
Description=Magpie BTPanel AI model sync
After=magpie.service network-online.target
ConditionPathExists=/www/server/panel/plugin/magpie/magpie_main.py
[Service]
Type=oneshot
WorkingDirectory=/www/server/panel
ExecStart=/www/server/panel/pyenv/bin/python3 /www/server/panel/plugin/magpie/magpie_main.py --sync-ai
UMask=0077
TimeoutStartSec=120
''', 'timer': '''[Unit]
Description=Magpie BTPanel AI model sync interval
[Timer]
OnActiveSec={0}min
OnUnitActiveSec={0}min
AccuracySec=1s
[Install]
WantedBy=timers.target
'''.format(int(mins))}
    for ext, text in units.items():
        with tempfile.NamedTemporaryFile(mode='w',dir='/etc/systemd/system',delete=False) as f:
            f.write(text)
        os.chmod(f.name,0o644)
        os.replace(f.name,'/etc/systemd/system/'+TIMER+'.'+ext)
    ctl('daemon-reload')
    if enabled:
        ctl('enable', TIMER+'.timer')
        ctl('restart', TIMER+'.timer')
    else:
        ctl('disable','--now', TIMER+'.timer')


def ensure_owner():
    _run(['chown', '-R', 'magpie:magpie', ROOT + '/config', ROOT + '/integrations'], timeout=60)
    _run(['chown', '-R', 'root:root', ROOT + '/integrations'], timeout=60)
    # integration scripts must be root-owned, config magpie-owned
    _run(['chmod', '700', ROOT + '/config', ROOT + '/config/magpie'], timeout=15)
    _run(['chmod', '700', ROOT + '/integrations'], timeout=15)
    return 0, ''


def it_mem_limit(v):
    return None


if __name__ == '__main__' and sys.argv[1:] == ['--sync-ai']:
    import os
    import sys
    import json
    import time
    import fcntl
    import tempfile
    import shutil
    import re
    import urllib.request as u
    import datetime
    from pathlib import Path
    os.umask(0o077)
    D = Path(DATA)/'ai'
    D.mkdir(mode=0o700, parents=True, exist_ok=True)
    P = Path('/www/server/panel')
    A = P/'data/agent'
    C = A/'config.json'
    M = A/'custom_providers.json'
    S = D/'sync-state.json'
    B = Path('/www/backup/magpie/btpanel-ai')
    T = 'gpt-6.3-astra'
    prefix = 'Magpie||'
    url = 'http://127.0.0.1:%d/v1' % _web_port()
    os.chdir(P)
    sys.path[:0] = [str(P), str(P/'script')]

    def write(p, d):
        with tempfile.NamedTemporaryFile(dir=p.parent, delete=False, mode='w') as f:
            json.dump(d, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(f.name, p)

    class Direct(u.HTTPRedirectHandler):
        def redirect_request(self, *a): return None

    def sync():
        from btcli import public
        from mod.project.agent.comMod import main
        k = json.loads(
            (Path(ROOT)/'config/magpie/settings.json').read_text())['lanKey']
        if not k:
            raise ValueError('key')
        op = u.build_opener(u.ProxyHandler({}), Direct())

        def fetch(base):
            with op.open(u.Request(base+'/models', headers={'Authorization': 'Bearer '+k}), timeout=20) as r:
                return json.load(r)['data']
        base = _public_url().rstrip('/')
        if base and not base.startswith('https://'):
            raise ValueError('HTTPS required')
        source = base+'/v1' if base else url
        items = fetch(source)
        local = {x['id'] for x in fetch(url)}
        ids = [x['id'] for x in items]
        now = int(time.time())
        if not ids or len(ids) != len(set(ids)) or not set(ids) <= local or any(not re.fullmatch(r'[a-zA-Z0-9_.:@+-]+', i) for i in ids):
            raise ValueError('catalog')
        raw = {p: p.read_bytes() for p in (C, M)}
        cfg = json.loads(raw[C])
        custom = json.loads(raw[M])
        rows = custom['models']
        agent = main()
        enabled = list(agent.config['models'])
        state = json.loads(S.read_text()) if S.exists() else {}
        old = state.get('managed', {})
        missing = state.get('missing', {})
        active = {}
        drop = set()
        default = cfg.get('default_model', '')
        if default.startswith(prefix) and default[len(prefix):] in old and default[len(prefix):] not in ids:
            cfg['default_model'] = prefix+(T if T in ids else sorted(ids)[0])
        current = {x['model_name']: x for x in rows if x['provider_name'] == 'Magpie'}
        drop = set(old)-set(ids)
        if drop and {x['id'] for x in fetch(source)} != set(ids):
            raise ValueError('catalog changed')
        for item in sorted(items, key=lambda x: x['id'] != T):
            i = item['id']
            missing.pop(i, None)
            if i in current and i not in old:
                continue
            ctx = int(item.get('context_length')
                      or item.get('context_window') or 131072)
            if ctx < 1:
                raise ValueError('context')
            power = ['文本']+(['图像'] if 'image' in (item.get('modalities')
                            or {}).get('input', []) else [])
            active[i] = dict(context=ctx, output=item.get('max_output_tokens'), tools=item.get(
                'tool_call'), reasoning=item.get('reasoning'), power=power)
            if i not in current:
                current[i] = dict(provider_name='Magpie', model_name=i,
                                  temperature=0.9, top_p=0.8, max_tool_iterations=150)
                rows.append(current[i])
                if prefix+i not in enabled:
                    enabled.append(prefix+i)
            current[i].update(base_url=url, api_key=k, api_type='openai', max_context_tokens=min(
                ctx, 272000 if i == T else 1000000), model_power=power)
        if cfg.get('default_model', '') != default and cfg['default_model'] not in enabled:
            enabled.insert(0, cfg['default_model'])
        custom['models'] = [x for x in rows if not (
            x['provider_name'] == 'Magpie' and x['model_name'] in drop)]
        cfg['models'] = [i for i in enabled if i not in {
            prefix+j for j in drop}]
        changed = [p for p, d in [(M, custom), (C, cfg)]
                   if json.loads(raw[p]) != d]
        if changed:
            b = B/str(time.time_ns())
            b.mkdir(parents=True)
            for p in (M, C, S):
                if p.exists():
                    shutil.copyfile(p, b/p.name)
            written = []
            try:
                for p in changed:
                    if p.read_bytes() != raw[p]:
                        raise RuntimeError('concurrent edit')
                    write(p, custom if p == M else cfg)
                    written.append(p)
                a = main()
                r = a._resolve_api_config('Magpie', next(iter(active)))
                if r['api_key'] != k or r['base_url'] != url or a.config['default_model'] != cfg.get('default_model', ''):
                    raise RuntimeError('readback')
                write(S, dict(managed=active, missing={},
                      last_success=now, removed=len(drop)))
            except Exception:
                for p in written:
                    write(p, json.loads(raw[p]))
                raise
            for p in sorted([x for x in B.iterdir() if x.name.isdigit()])[:-7]:
                shutil.rmtree(p, ignore_errors=True)
        else:
            write(S, dict(managed=active, missing={},
                  last_success=now, removed=len(drop)))
        return f'catalog={len(ids)} managed={len(active)} removed={len(drop)} changed={len(changed)}'
    lock = open(D/'sync.lock', 'a')
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    logs = D/'logs'
    logs.mkdir(exist_ok=True)
    date = datetime.date.today()
    for f in logs.glob('*.log'):
        if f.stat().st_mtime < time.time()-14*86400:
            f.unlink()
    try:
        msg = sync()
        code = 0
    except Exception as e:
        msg = 'ERROR '+type(e).__name__+' '+str(getattr(e, 'code', ''))+' line ' + \
            str(__import__('traceback').extract_tb(e.__traceback__)[-1].lineno)
        code = 1
    with open(logs/(str(date)+'.log'), 'a') as f:
        print(datetime.datetime.now(), msg, file=f)
    print(msg)
    sys.exit(code)
