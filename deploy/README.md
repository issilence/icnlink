# deploy

这个目录里的旧部署清单已停止维护，仅保留目录说明，避免误改。

## 当前规范

`icandy-auto-tools` 的实际 GitOps / ArgoCD 部署配置已经迁移到独立部署仓：

- 仓库：`/home/ljs/code/auto-tools-deploy`

## 原因

历史上这里曾存放过本地/临时部署样例，但内容已经与真实线上部署不一致，继续保留 YAML 容易导致：

- 改错仓
- 发布配置与线上实际配置漂移
- `.env` / Secret / 探针策略不同步

## 约定

后续如需调整 77 服务器上的部署配置，请只改：

- `auto-tools-deploy/manifests/`
- `auto-tools-deploy/kustomization.yaml`

不要再在当前仓库新增或维护部署清单。
