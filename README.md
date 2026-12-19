# Magpie-BTPanel · Magpie AI 网关（宝塔面板插件）

[![最新版本](https://img.shields.io/github/v/release/deltrivx/Magpie-BTPanel?label=最新版本)](https://github.com/deltrivx/Magpie-BTPanel/releases/latest) ![宝塔](https://img.shields.io/badge/宝塔面板-13.2-20a53a) ![Linux](https://img.shields.io/badge/Linux-x86__64-2E8B8B) ![部署](https://img.shields.io/badge/部署-systemd-8a2be2)

<img src="src/magpie/icon.png" width="100" alt="Magpie">

在宝塔面板中管理 [Magpie](https://github.com/yetone/magpie) 原生服务。此项目为第三方插件，Magpie 程序由安装器从上游官方发行页下载。

## 为什么选择 Magpie-BTPanel

| 能力 | 说明 |
|---|---|
| 原生部署 | 新装或接管 `/www/server/magpie`，沿用现有配置 |
| 服务管理 | 启停、开机自启、日志、健康检查和资源限制 |
| 版本管理 | 显示下载进度、校验、备份和重启状态，支持回滚 |
| 快捷登录 | 随机生成 WebUI 密钥，支持更换和自动登录 |

## 安装

使用已安装宝塔的 Linux x86_64 主机，需 root、systemd、curl、flock 和宝塔自带 Python。请先审阅 [安装脚本](install.sh)。

```bash
curl -fsSL https://raw.githubusercontent.com/deltrivx/Magpie-BTPanel/main/install.sh | bash
```

重复执行可升级插件。脚本下载对应版本的 ZIP 并核对 SHA-256，覆盖前将原插件备份到 `/www/backup/magpie-plugin/`。也可从 [Releases](https://github.com/deltrivx/Magpie-BTPanel/releases/latest) 下载 ZIP，在宝塔软件商店导入第三方插件。

## 接入

在宝塔设置 HTTPS 反向代理，将整个站点转发到 `http://127.0.0.1:3430`，再在插件中填写外部访问地址。脚本不修改站点配置。

| 用途 | 地址示例 |
|---|---|
| WebUI | `https://magpie.example.com/` |
| OpenAI 兼容 API | `https://magpie.example.com/v1` |
| 内部独立监听 | `127.0.0.1:3425`，无需公网开放 |

公网端口根据外部地址推算。修改本机共用端口后需同步调整反代及本机客户端。请保护带 `?k=` 的登录链接，避免在访问日志中记录查询参数。API 客户端使用单独的网关密钥。

在「宝塔 AI 集成」中手动同步或启用自动同步（1–1440 分钟，初始建议值 30 分钟）。插件管理独立的 systemd 定时器，新装默认关闭。两个入口都按有效目录立即移除已下架的托管模型，保留其他供应商。托管默认模型下架时优先选择 gpt-6.3-astra，其次按模型 ID 排序选择首项。旧部署迁移前请保留同步状态并停用重复任务。卸载插件保留原生服务与数据。

## 两个更新入口

- **概览 → 检查插件更新** 从本仓库获取最新正式版，确认后校验并备份插件，仅替换插件文件。更新完成后重新打开插件。
- **版本管理 → 检查 Magpie 更新** 从 `yetone/magpie-releases` 获取网关程序，更新会重启网关并检查服务健康。

## 构建

执行 `python3 build/build.py`，安装包输出至 `dist/`。查看 [更新记录](CHANGELOG.md)。
