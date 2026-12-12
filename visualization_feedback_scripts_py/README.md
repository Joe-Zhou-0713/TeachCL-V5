# TeachCL lesson-plan co-design assistant

TeachCL 是一个 Streamlit 原型，帮助教师与 AI 共同设计 lesson plan。聊天使用 OpenAI Responses API（默认模型 `gpt-5.4`）。完成协作后，应用生成互动编码、互动模式分析、反思反馈和可视化，并提供 JSON 与 Excel 记录导出。

## 本地运行

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
streamlit run app.py
```

本地预览时，在浏览器地址后加一个测试用 Session run ID，例如 `http://localhost:8501/?session_run_id=VF_P_014_SESSION1_RUN1`。

正式使用时由 SoSci 链接传入 `session_run_id`。ID 格式为 `<组别>_P_<参与者编号>_<阶段>_RUN1`；组别为 `control`、`VF` 或 `RP`，阶段为 `pretest`、`SESSION1`、`SESSION2`、`SESSION3` 或 `posttest`。应用会校验并保留 SoSci 提供的原始 ID，不会自行生成参与者编号或 session ID。

在侧边栏输入 OpenAI API key。密钥只用于当前 Streamlit 会话。聊天与分析内容会发送给 OpenAI API 以提供 AI 功能。

## 数据库与记录导出

- 配置环境变量 `DATABASE_URL` 后，应用会将每条用户消息和完整 AI 回复实时写入 PostgreSQL；分析结果也会在生成过程中更新。再次用相同的 SoSci ID 打开时，会恢复已有会话。未配置数据库时，应用仍可供本地预览，但会话只留在当前运行会话内，不会在服务器持久保存。正式服务器建议同时设置 `DATABASE_REQUIRED=true` 和 `SOSCI_LINK_SECRET`，避免数据库或 SoSci 链接签名未配置时意外开始实验。
- 已配置 `SOSCI_LINK_SECRET` 时，SoSci 链接还必须传入该 session ID 的 HMAC-SHA256 签名（参数名 `signature`）。SoSci 与应用服务器需使用同一个 secret；该 secret 只放在 SoSci 私有 PHP 配置和服务器环境变量里，不提交到 GitHub。
- PostgreSQL schema 会在应用首次连接时自动初始化。数据库凭证通过服务器环境变量配置，不要提交到 GitHub。
- 完成 collaboration 后，浏览器下载 `<session_run_id>_data.zip`，其中包含 `<session_run_id>.json` 和 `<session_run_id>.xlsx`。两个文件都使用 SoSci 的完整 Session run ID 命名。
- Excel 每条消息占一行，包含 Session run ID、参与者编号、角色、消息内容、互动编码、互动模式、反馈和时间戳；JSON 保存完整对话及分析结构。
- 下载文件是数据库记录的导出副本；PostgreSQL 是配置后用于长期保存的主记录来源。

## 会话流程

- 普通聊天期间，配置 PostgreSQL 时逐条持久保存消息。
- 点击 **Finish collaboration and generate reflection** 后运行编码、互动模式识别和反馈生成；结果保存到 PostgreSQL，并生成 JSON/Excel 下载包。
- 可视化在内存中生成并显示给参与者；图表展示互动频次，不代表教师能力评分。

## 依赖

`requirements.txt` 列出 Streamlit、OpenAI Python SDK、Matplotlib、OpenPyXL 和 PostgreSQL 驱动。
