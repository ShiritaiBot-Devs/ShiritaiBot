# Watch 用 Vault 检查 HTTPS 服务状态

适用于 GET / HEAD 和 Bearer 令牌。请使用仅可读的专用令牌，仅授权可信服务的独立域名。同一域名的所有路径都在授权范围内，服务端会收到令牌。不要授权提供任意转发、用户托管代码或共享租户路由的域名。

## 绑定

1. 管理员在 WebUI 的「监听 → 凭据管理」新建凭据，或通过既有 Vault 接口保存名为 `health` 的令牌。值仅含令牌本身，勿加 Bearer 前缀。请勿将令牌或管理凭据写进聊天、Watch、URL 或脚本。
2. 用 `watch_create` 创建一个无凭据的监听，取返回的 watch_id。首采立即执行，请选允许匿名访问的安全端点。也可以选用现有监听并先暂停。
3. 在凭据管理中选中凭据、监听和域名并批准，或通过带 WebUI 管理认证的 `PUT /api/watch/{watch_id}/secrets/health` 写入 `{"hosts":["api.example.com"]}`。重复 PUT 替换整个列表。授权绑定任务 ID、会话及用户，无法靠修改探针自行授权。
4. 调用 `watch_update`，将下例 id 替换为实际 ID。若已暂停，恢复时重新建立基线。用相同 ID 调用 `watch_test` 的 live 模式检查状态。

```json
{
  "id": "WATCH_ID",
  "changes": {
    "probe": {
      "type": "http",
      "params": {"url": "https://api.example.com/health", "secret_ref": "secret:health"}
    },
    "script": "data['status'] >= 400"
  }
}
```

## 运行和维护

- 仅接受公共 HTTPS 443 和精确 ASCII DNS 名。不能使用 IP、用户信息、片段、非空自定义请求头、代理或 Clash 的 allow_hosts。所有 3xx 均作为探针错误处理，不跟随跳转。
- 为避免回显，脚本只获得 status。正文、响应头、Cookie、ETag、网络异常详情不会进入该观察结果。普通无凭据 HTTP 探针仍支持正文。请勿将敏感信息写入普通探针。
- 轮换时在凭据管理中确认轮换，或通过既有 Vault 接口更新同名令牌。每次尝试重新读取密文。撤销时点击对应监听的「撤销」，或对相同授权接口 PUT `{"hosts":[]}`。已经发出的请求无法追回。
- 管理员通过 `GET /api/watch/{watch_id}/secret-audit` 查看最近 500 条记录。时间、任务、会话、密钥 ID、域名、阶段、结果和原因存于 SQLite 的 watch_secret_audit 记录。版本为密文的 SHA-256 指纹，重写同值也会变化。读取密文前拒绝的记录版本为空，无效地址可能无域名。inject 放行表示批准发送，服务端是否成功需另查状态码。审计写入失败时禁止发送。请按部署的保留策略管理记录增长。
