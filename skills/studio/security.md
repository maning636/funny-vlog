# Studio 安全规范

## API Key 加密
- 算法：AES-256-GCM
- 密钥：MASTER_KEY 环境变量，启动时加载至内存
- 存储：tool_configs.api_key_encrypted（Base64 编码的 nonce + ciphertext + tag）
- 禁止：环境变量存储 API Key

## 文件上传安全
1. Magic bytes 验证
2. 大小限制（100MB）
3. UUID 重命名
4. 存储隔离
5. 扩展名白名单
