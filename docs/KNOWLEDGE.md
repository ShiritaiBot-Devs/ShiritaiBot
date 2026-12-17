# 知识库

[English](KNOWLEDGE.en.md) · **简体中文**

知识库存放不会变化的资料：手册、规章、表格、讲义。代码在 `src/shiritaibot/knowledge/`，配置在
`config.toml` 的 `[knowledge]`，WebUI 对应“知识库”页。

在「知识库设置」添加库，给 WebUI 对话、私聊或群聊选择要使用的库，再保存配置。
同一个库可以绑定多个会话。每个会话的检索和导入只作用于绑定的库，也可以选「停用知识库」。
「管理的知识库」用于选择 WebUI 上传、检索、下载和删除文档的目标。
移出库配置会保留磁盘数据，用原标识重新添加即可恢复。

## 1. 和记忆层的区别

| | 长期记忆（`docs/MEMORY.md`） | 知识库 |
| --- | --- | --- |
| 内容 | 人物、事物、事件，会变化 | 固定的文档，不会变化 |
| 结构 | 实体、事实、事件、证据、冲突 | 文档 → 分块，只有两层 |
| 写入 | 模型抽取，代码校验证据 | 导入文件，不调用文本模型 |
| 修改 | 取代、合并、标记冲突 | 只能整篇删除后重新导入 |
| 使用 | 每轮按需注入 | 模型调用 `kb_search` 时才检索，不注入 |

## 2. 存储

- 已有文件与索引留在默认库，原始文件仍位于 `<home>/knowledge/<sha256>`。自定义库位于 `<home>/knowledge-libraries/library-<id>/`，各自拥有独立的 `state.sqlite3`、全文索引、向量索引和 `knowledge/<sha256>` 目录。同一库内才按内容去重。
- 默认库保留 `d12` 一类的文档编号。自定义库带库标识，例如 `project:d12`，分块写作 `project:d12#3`（从 0 起）。
- `kb_fts` 是 FTS5 全文索引，`rowid` 等于分块 id；`kb_vector` 是向量，和记忆、表情分开。
- 一篇文档的所有行在一个事务里写入，中途失败不会留下半篇文档。

## 3. 导入

支持的格式和切分方式：

| 格式 | 解析 | 分节依据 |
| --- | --- | --- |
| txt、rst、log、json、yaml、yml、xml | UTF-8 / UTF-16 / GB18030 自动识别 | 不分节 |
| md、markdown | 同上 | 标题路径（`甲 > 乙`） |
| csv、tsv | 自动识别分隔符 | 表格 |
| pdf | pypdf | 每页一节；扫描版没有文本层，会报错提示先做 OCR |
| docx | python-docx | 标题路径，正文和表格保持原有顺序 |
| doc | olefile 读取 Word 二进制格式的 piece table | 不分节 |
| xlsx / xls | openpyxl / xlrd | 每个工作表一节，按表格处理 |
| pptx | python-pptx | 每张幻灯片一节，含备注 |
| ppt | olefile 读取 PowerPoint 记录 | 每张幻灯片一节，含备注 |

- 解析方式由文件头决定：扩展名写 `.doc` 而内容其实是 OOXML 也能读。RTF 和加密文件会明确报错。
- `.ppt` 沿 Current User → UserEdit → PersistDirectory 找到最新版本。快速保存会把旧版本留在文件里，
  顺序扫描会读到旧文本和错误页码。这条链损坏时才退回扫描全部文本，此时不再分页。
- `.doc` 只取正文，不含页眉页脚和脚注。

分块：

- 正文按行累积到 `chunk_chars`，单行过长时先按句子切，再硬切；相邻分块在同一节内重叠 `chunk_overlap` 字符。
- 表格按行切分，每块重复表头，不重叠，这样单元格脱离上下文后含义仍然清楚。
- 改分块参数只影响之后导入的文档。

## 4. 检索

`kb_search` 把两路结果做倒数排名融合（RRF，k=60），每路最多取 50 条：

- **关键词**：FTS5 BM25。索引和查询都同时使用 jieba 分词和中文二元组：jieba 会切开词典外的词（“年假”→“年”“假”），
  而且同一个词在问题和文档里可能切法不同，二元组保证两边总能对上。英文词同时按词干索引和查询，例如 meetings 能找到 meeting。
- **语义**：`embedding` 路由的向量，余弦相似度低于 0.3 的丢弃。

分块的标题和分节名称一起进入索引。结果带 `match` 字段：`hybrid`、`keyword` 或 `semantic`。
全程不调用文本模型。

向量由后台循环补齐：导入后立即唤醒，只计算当前模型缺失的向量；更换 Embedding 模型后会全部重算。
没有配置 Embedding 或调用失败时只用关键词，导入不受影响。

向量检索是 numpy 暴力计算，全部向量常驻内存：10 万个 1024 维分块约占 400 MB。规模再大需要换近似索引。

## 5. 工具

| 工具 | 权限 | Chat 模式 | 作用 |
| --- | --- | --- | --- |
| `kb_search` | safe | 可按会话开放 | 混合检索，可限定文档 |
| `kb_read` | safe | 可按会话开放 | 按顺序读取分块，用来看命中处的上下文 |
| `kb_list` | safe | 可按会话开放 | 列出文档 |
| `kb_import` | normal | 不开放 | 导入 QQ 文件引用、会话目录里的文件或纯文本 |
| `kb_delete` | sensitive | 不开放 | 删除一篇文档 |

`kb_import` 和 `kb_delete` 供主人私聊或已获授权的团队协作会话使用。按路径导入时，文件须位于会话工作目录或下载目录内。`full_access` 只改变已授权工具的审批要求，知识库绑定、启用状态、路径、格式和大小限制仍然生效。

QQ 私聊的流程：主人发送文件并说“存到知识库”，消息里带 `[QQ 文件引用 ref: 文件名]`，模型把 ref 传给 `kb_import`。
不会自动入库，只发文件不说明用途时由模型询问或判断。

显式绑定的 Chat 会话可以检索选中的整个库，仍受会话工具权限约束；`agent` 模式会话与后台 Proactive Loop 默认可访问所绑定库（或默认库）。
`knowledge.chat` 控制未绑定的 Chat 会话能否检索默认库。切换绑定只影响后续工具调用，旧对话中已出现的内容仍在原对话中。

## 6. 配置

```toml
[knowledge]
enabled = true       # 关闭只隐藏工具，已存文档不受影响
chat = false         # 未绑定的 Chat 会话能否检索默认库
chunk_chars = 600    # 200–2000
chunk_overlap = 80   # 0–500，不超过 chunk_chars 的一半
max_file_mb = 50     # 1–50

[knowledge.libraries.project]
name = "项目资料"

[knowledge.sessions]
"group:qq:123456" = "project"
"web:archive" = "disabled"
```

## 7. WebUI 接口

`GET /api/knowledge`、`POST /api/knowledge?filename=&title=`（请求体为文件）、`GET /api/knowledge/search?q=`、
`GET /api/knowledge/{id}?start=&count=`、`GET /api/knowledge/{id}/file`、`DELETE /api/knowledge/{id}`。
这些接口接受 `library` 查询参数，省略时使用默认库。`GET /api/knowledge/libraries` 返回已配置的库。
