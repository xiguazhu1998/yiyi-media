# YiYi Media v3（DISTRIBUTED / 四角色）一键部署

预构建镜像已推到 GHCR，目标机只需拉镜像，不构建。

## 一键

```bash
git clone https://github.com/xiguazhu1998/yiyi-media.git
cd yiyi-media
bash install.sh
```

跑完打开 `http://<机器IP>:18080`，账号 `admin` / `admin`。

## 组成

| 角色 | 服务 | 端口 |
|---|---|---|
| control | postgres / redis / license-agent / config | 18085（+18089 relay） |
| user | user + license-sync | 18082 |
| media | media + license-sync | 18083 |
| edge | gateway + frontend + license-sync | 18080 / 18086 |

授权由 `license-center/`（本仓库自带，纯标准库 Ed25519 自签）提供，镜像 `ghcr.io/xiguazhu1998/yiyi-media-license-center:2026.11.29`。

## 镜像

```
ghcr.io/xiguazhu1998/yiyi-media-config:2026.11.29
ghcr.io/xiguazhu1998/yiyi-media-user:2026.11.29
ghcr.io/xiguazhu1998/yiyi-media-media:2026.11.29
ghcr.io/xiguazhu1998/yiyi-media-gateway:2026.11.29
ghcr.io/xiguazhu1998/yiyi-media-frontend:2026.11.29
ghcr.io/xiguazhu1998/yiyi-media-license-agent:2026.11.29
ghcr.io/xiguazhu1998/yiyi-media-license-center:2026.11.29
```

私有访问需 `docker login ghcr.io -u <用户名>`；公开则直接拉。

## 说明

`patch/` 是替换过授权信任根的 `libyiyi_license_native.so` 与 `yiyi-license-agent`，
各角色 `compose.lab.yaml` 会把它们挂回容器。`keys/` 是授权中心签名密钥，
`config/license-public.runtime.jwk` 是挂进容器的信任公钥，三者必须配套。
