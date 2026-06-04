# Studio API 设计规范

## 协议
- RESTful + SSE
- JSON 请求/响应
- 异步任务返回 202 Accepted

## 错误格式
```json
{ "detail": "错误描述" }
```

## SSE 事件类型
- `progress` — 进度更新
- `stage_change` — 阶段切换
- `completed` — 任务完成
- `error` — 执行错误
