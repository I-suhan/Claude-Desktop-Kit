# Claude 桌面版接入第三方 API 与云端沙箱

**Windows · Python 3.11 · 沙箱连接器 2.1**

只需聊天，完成第 1、2 节即可。需要运行 Python、生成文件，再配置第 3 节。希望文件直接出现在 Claude 的对话卡片和预览区，继续第 4 节。

## 1. 接入非 Claude 官方 API 需要什么

Claude 桌面版向网关发送 Anthropic Messages 格式的请求。实测链路为 **Claude 桌面版 → 兼容网关 → OpenAI API**。网关负责转换协议、认证上游请求和映射模型。

**只有 OpenAI API Key 和 Responses API 地址，还缺少兼容网关。** 这份包提供配置说明和沙箱连接器。聊天网关需另外准备，可以使用已经部署好的服务。

### 从网关取得的资料

| 需要的数据 | 本次使用的方式 |
| --- | --- |
| 网关根地址 | 运行 Claude 的电脑可以访问的地址。保留网关要求的路径前缀，末尾不带 `/v1` 或 `/v1/messages` |
| 认证方式 | 静态密钥，使用 `Bearer` 认证 |
| 网关客户端令牌 | 网关签发给桌面客户端的密钥。它与网关调用上游服务的密钥分别保存 |
| 模型列表 | 网关通过 `GET /v1/models` 返回模型 ID。实测选择了 `gpt-6-astra`、`gpt-6-luna` 和 `gpt-6-sol` |

网关须能处理 `POST /v1/messages`。这套配置还用到了流式响应、工具调用和模型自动发现。只有 OpenAI 格式接口的服务需要先完成协议适配。

[Claude 官方网关说明](https://claude.com/docs/third-party/claude-desktop/gateway)面向 Claude 模型。本文记录的是在 Windows 桌面版通过兼容网关使用 GPT 模型的实测配置，其他版本或网关可能会过滤不同的模型。

## 2. 拿到字段后怎样配置 Claude

### 打开连接设置

已使用第三方推理的窗口，从左下角账号菜单打开 **Setup → Connection**。首次设置时，按[应用内配置说明](https://claude.com/docs/third-party/claude-desktop/in-app-configuration)，从登录页左上角菜单选择 **Help → Troubleshooting → Enable Developer Mode**，再选择 **Developer → Configure Third-Party Inference**。

### 配置文件在哪里

**聊天连接、聊天模型列表和沙箱配置分开管理。** 只用聊天时，在 Claude 里填一次网关连接信息即可。模型菜单由网关响应生成，无需为每个聊天模型创建连接。

在要配置的 Claude 窗口打开 **Settings → Developer → Edit Config**。打开的 `claude_desktop_config.json` 所在文件夹就是下表的「Claude 数据目录」。不同窗口可能使用不同目录，请以目标窗口打开的位置为准。「解压目录」指包含 `Start.html` 的文件夹。

| 要查的内容 | 位置或来源 | 如何修改 |
| --- | --- | --- |
| 当前启用的连接 | Claude 数据目录下的 `configLibrary\_meta.json` | 在 Setup 中选择并应用连接 |
| 网关地址、凭据和发现开关 | Claude 数据目录下的 `configLibrary\<配置ID>.json` | 在 Setup → Connection 中填写 |
| 聊天模型 ID 和显示名 | 网关的 `GET /v1/models` 响应 | 由网关提供，Claude 自动发现 |
| MCP 服务及附件转存设置 | Claude 数据目录下的 `claude_desktop_config.json` | 按第 3、4 节合并生成的服务条目 |
| 沙箱执行模型 | 解压目录下的 `sandbox\models.json` | 编辑模型别名、ID 和用途 |
| 沙箱 API 密钥 | Windows 用户环境变量 `OPENAI_API_KEY` | 在用户环境变量中设置 |

下文的 `<…>` 代表各设备或网关自己的值。**请勿把示例整段覆盖到现有文件，也不要分享本机的配置库。**

### 对照填写

| Claude 界面字段 | 填写或选择 |
| --- | --- |
| Inference provider | `Gateway` |
| Gateway base URL | 第 1 节取得的网关根地址。Claude 会追加 `/v1/messages` |
| Credential kind | `Static API key` |
| Gateway API key | 只填网关客户端令牌，不加引号或 `Bearer ` 前缀 |
| Gateway auth scheme | `Bearer` |
| Models / Inference models | 清除手动填写的模型列表，留空 |
| Model discovery | 开启自动发现 |

保存原有非敏感设置后，点击 **Apply Changes**，按提示保存并重启。打开新会话，点击输入框右下角的模型名，选择聊天模型并发送一条短消息。

**重启后模型菜单为空时**，先检查网关的 `GET /v1/models`。本次手动填写的 GPT 模型名称被客户端过滤。清空手工列表、开启自动发现并完全重启后，模型菜单恢复，Astra、Luna 和 Sol 都收到了正常回复。

### 如何从索引找到网关配置

先看 `configLibrary\_meta.json`。在 `entries` 中找到与 `appliedId` 相同的 `id`，即可核对当前连接的名称。下面只展示一个条目。

```json
{
  "appliedId": "<配置ID>",
  "entries": [
    {
      "id": "<配置ID>",
      "name": "<配置名称>"
    }
  ]
}
```

再用这个 ID 作为文件名，查看同一目录下的 `<配置ID>.json`。本次启用自动发现后，文件中有以下六个字段，手动列表字段 `inferenceModels` 已省略。

```json
{
  "inferenceProvider": "gateway",
  "inferenceCredentialKind": "static",
  "inferenceGatewayBaseUrl": "<网关根地址>",
  "inferenceGatewayApiKey": "<由客户端保存的网关凭据>",
  "inferenceGatewayAuthScheme": "bearer",
  "modelDiscoveryEnabled": true
}
```

网关凭据通过界面输入，由 Claude 保存。客户端可能使用设备的安全存储保护凭据。换设备时请在新设备上重新填写连接信息。

### 聊天模型列表来自哪里

开启自动发现后，Claude 向网关请求 `GET /v1/models`。下例只保留两个模型和分页字段，模型名与 ID 均为示意值。

```json
{
  "data": [
    { "id": "model-a", "display_name": "模型 A", "type": "model" },
    { "id": "model-b", "display_name": "模型 B", "type": "model" }
  ],
  "first_id": "model-a",
  "last_id": "model-b",
  "has_more": false
}
```

`id` 用于发起请求，`display_name` 用于界面展示。核对网关映射时看 `id`。这份响应无需写进连接配置或沙箱模型文件。

## 3. 配置云端沙箱（可选）

### 准备独立的 API 凭据

沙箱连接器通过 OpenAI Responses API 调用 Hosted Shell，每次任务新建一个 1 GB 容器。网关客户端令牌只用于第 2 节。运行沙箱还需要有模型和容器访问权限的 OpenAI API Key。

在 Windows 搜索“编辑账户的环境变量”，在**用户变量**中新建或核对 `OPENAI_API_KEY`。保存后重新打开 PowerShell。不要把密钥写入 `models.json`、聊天消息或分享包。

### 安装和离线检查

先完整解压 ZIP，进入含有 `README.md` 和 `sandbox` 文件夹的目录，在这里打开 PowerShell。下面的命令按顺序执行，后续命令均在 `sandbox` 目录内运行。

```powershell
Set-Location -LiteralPath .\sandbox
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -I test_offline.py
.\.venv\Scripts\python.exe -I sandbox.py --models
.\.venv\Scripts\python.exe -I desktop.py --check
```

离线测试通过时显示 `OK`。`--models` 列出三个模型，`--check` 检查本地设置，不会创建容器或验证上游账号权限。

### 生成并合并 MCP 配置

只需下载文件到归档目录时，执行下方命令。**同时需要原生预览时，直接使用第 4 节的带参数命令，配置只需合并一次。**

```powershell
.\.venv\Scripts\python.exe -I desktop.py --config
```

1. 在目标 Claude 窗口打开 **Settings → Developer → Edit Config**，定位正在使用的 `claude_desktop_config.json`。参见 [MCP 本地服务配置](https://modelcontextprotocol.io/docs/develop/connect-local-servers)。
2. 备份该文件，再从 **File → Exit** 完全退出 Claude。配置文件为空或只有 `{}` 时使用命令输出的完整 JSON。已有其他设置但没有 `mcpServers` 时，添加输出中的 `mcpServers` 字段。已有 `mcpServers` 时，只合并其中的 `openai-sandbox` 条目，保留其他服务和设置。已有同名条目时替换该条目，避免重复。
3. 保存 JSON，重新启动 Claude，在新会话中确认工具 `run_openai_sandbox` 可用。命令输出含当前设备的路径，只供本机使用。

包内的 `desktop.py` 根据解压位置生成 `command` 和 `args`，不会修改客户端文件。运行时若父进程没有传入密钥，它会读取当前 Windows 用户的 `OPENAI_API_KEY`。这一步解决了桌面启动器清空环境变量后连接器拿不到凭据的问题。

### 合并后的桌面配置

下面节选自 `claude_desktop_config.json` 的结构，展示**已启用附件预览**的情况。实际路径由命令生成。

```json
{
  "deploymentMode": "3p",
  "mcpServers": {
    "openai-sandbox": {
      "command": "<虚拟环境中 python.exe 的绝对路径>",
      "args": ["-I", "-X", "utf8", "<desktop.py 的绝对路径>", "--stdio"],
      "env": {
        "OPENAI_SANDBOX_SESSION_ROOT": "<local-agent-mode-sessions 的绝对路径>"
      }
    }
  }
}
```

`deploymentMode` 是本次桌面端已有的设置，保留原值即可。`desktop.py --config` 只输出 `mcpServers` 配置。默认生成的服务条目只有 `command` 和 `args`，加上第 4 节的 `--session-root` 后才会包含上述 `env`。预览设置和沙箱服务在同一条目中，无需新增服务或文件。

### 选择执行模型

| 调用别名 | 模型 ID | 已完成的测试 |
| --- | --- | --- |
| `fast` | `gpt-6-luna` | 平方和、TXT 和 CSV 文件生成 |
| `balanced` | `gpt-6-sol` | 平方和计算 |
| `deep` | `gpt-6-astra` | 平方和计算 |

[sandbox/models.json](sandbox/models.json) 的顶层键是工具调用时选用的别名。每项的 `id` 指定沙箱实际请求的模型，`use_for` 描述适合的任务。包内配置如下。

```json
{
  "fast": {
    "id": "gpt-6-luna",
    "use_for": "Small, well-defined computations, short code checks and simple data transformations."
  },
  "balanced": {
    "id": "gpt-6-sol",
    "use_for": "General programming, data analysis, simulations and multi-step file generation."
  },
  "deep": {
    "id": "gpt-6-astra",
    "use_for": "Complex numerical reasoning, advanced algorithms and difficult debugging requiring careful verification."
  }
}
```

连接器要求至少两个不同的模型 ID。客户端根据用途说明选择执行模型，也可以在任务中点名。三次分别计算 1 到 1234 的平方和，API 回执中的模型 ID 与请求一致，结果均为 627121885。

实际调用会发送任务文本并产生费用。授权前检查任务和模型，选择 **Allow once** 只同意该次调用。每次调用完成后，连接器请求删除容器。下载原件默认保存在解压目录下的 `sandbox\outputs\<任务编号>\` 中，同一目录的 `_receipt.json` 记录该次任务结果。

## 4. 修复 Claude 原生附件预览

### 下载成功，为什么没有附件卡片

沙箱把生成文件写到云端的 `/mnt/data`，连接器下载到本机归档目录。Claude 的 `present_files` 需要当前会话能访问的文件。直接把归档相对路径交给它，就会出现“找不到文件”。

本包的修复方式是**保留下载原件，自动向当前会话的 outputs 目录写入副本，再让 Claude 展示副本**。

### 找到会话根目录

1. 在目标 Claude 窗口新建一个未挂载项目的会话，发送一条普通消息，让客户端创建会话目录。
2. 从第 2 节定位到的 Claude 数据目录，找到 `local-agent-mode-sessions` 文件夹。实测的输出目录结构如下。三段标识各由八个十六进制字符组成。

```text
local-agent-mode-sessions    ← 复制这一层文件夹的完整路径
└─ 第一段标识
   └─ 第二段标识
      └─ 第三段标识
         └─ outputs          ← 当前会话接收副本的位置
```

根目录应停在 `local-agent-mode-sessions` 这一层。不要填某次会话的 `outputs`，也不要填沙箱的下载归档目录。

### 生成带预览的配置

在第 3 节的 PowerShell 窗口中逐行执行下方命令。按提示粘贴刚才的文件夹路径，不带引号。

```powershell
$sessionRoot = Read-Host 'local-agent-mode-sessions'
.\.venv\Scripts\python.exe -I desktop.py --check --session-root "$sessionRoot"
.\.venv\Scripts\python.exe -I desktop.py --config --session-root "$sessionRoot"
```

检查输出中是否包含 `Session attachment export enabled`。只将最后一条命令输出的 JSON 按第 3 节合并。该条目在 `env` 中设置 `OPENAI_SANDBOX_SESSION_ROOT`。完全重启桌面端后，工具会增加 `session_key` 参数。

Claude 从当前工作目录提取三段标识，连接器据此定位会话并校验下载文件的 SHA-256。副本名称带随机后缀，工具返回 `preview_name`。Claude 再用会话输出目录和该文件名拼出完整路径，调用 `present_files`。会话标识由客户端提供，授权时请核对目标会话。

### 用两份文件验证

> 请用 run_openai_sandbox 的 fast 模型实际运行一次 Python，生成两份可下载文件。squares.csv 包含 n 和 square 两列以及 1 到 5 的平方，total.txt 只写这五个平方之和。只用这次生成的数据，不联网，不要重复调用。

实测中一次调用生成了两张原生附件卡片。CSV 显示五行平方数，TXT 显示 55。两份副本与原件的哈希一致，任务回执中 `preview_status` 为 `copied`，`released` 为 `true`。

如果已经转存但没有卡片，可直接在同一会话请 Claude 用 `present_files` 展示 `outputs` 下对应的副本，无需重新运行沙箱。

**再次分享时请使用原始 ZIP。** 安装后的目录可能含虚拟环境、个人路径、生成文件和回执。
