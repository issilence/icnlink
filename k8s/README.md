# k8s

这个目录里的旧 Kubernetes 清单已停止维护，仅作为历史参考保留。

## 当前规范

`icandy-auto-tools` 的真实部署配置已经统一迁移到独立部署仓：

- 仓库：`/home/ljs/code/auto-tools-deploy`

线上（77 服务器）如需修改：

- `auto-tools-deploy/manifests/autotools-env-secret.yaml`
- `auto-tools-deploy/manifests/tools-web-deployment.yaml`
- `auto-tools-deploy/manifests/autotools-worker-deployment.yaml`
- `auto-tools-deploy/manifests/autotools-beat-deployment.yaml`
- `auto-tools-deploy/kustomization.yaml`

## 保留原因

这些文件曾用于早期部署调试，所以暂不直接删除；
但它们已经不再是发布入口，不应继续修改。
