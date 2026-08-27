# 问卷理解管线 · 第一步 模块接口设计

> 状态：v2（已合并 6 处接口修订）。作为首批实现的依据，不再另出大方案。
> 范围：独立 CLI 命令，完成「多格式读取 → 保守分类 → 两遍 AI 理解 → 纯程序校验 → 四份产物」。
> 不碰 `Home.vue` / `graph.py` / 模拟执行器 / 大任务框架。
> 依赖模型仅在第 3 步（理解 + 市场上下文 + CLI + 缓存）；第 1、2 步（数据结构、读取、分类、校验）不依赖模型。

> 实施状态：第一步验收问题已补修，第二步读取/分类/程序校验、第三步两遍 AI 理解/市场上下文/独立 CLI/缓存已实现。分别见 [第二步实施说明](questionnaire-pipeline-step2.md) 和 [第三步实施说明](questionnaire-pipeline-step3.md)。真实模型两题小样完整通过；复杂商业长问卷验收、前端和模拟接入尚未完成。

> 第四步已增加复杂样例验收并修复发现的问题；真实模型完整长样例曾被正确阻断，最新补丁仍需完整链路复验，详见 [第四步验收记录](questionnaire-pipeline-step4-acceptance.md)。

---

## 0. 开工顺序（修订后）

1. 数据结构、Schema 2.0、来源注册表及旧版适配器。
2. 多格式读取层、保守分类器、纯程序校验器。
3. 两遍 AI 理解、市场上下文、CLI 与缓存。（**仅此步依赖模型**）
4. 固定响应测试 + 单独报告的真实模型验收。

---

## 1. 数据结构与来源注册表

```python
from dataclasses import dataclass, field

@dataclass
class SourceEntry:
    source_id: str            # "f1.cell.00042" / "f1.rect.00007"（文件内稳定唯一）
    file_index: int           # 输入顺序，从 1 起
    file_name: str
    kind: str                 # "cell"|"table"|"page"|"rect"|"paragraph"|"image"
    location: dict            # 结构化位置，随 kind 而定
    raw_text: str
    meta: dict = field(default_factory=dict)
```

**位置约定（修订 #2）**
- `cell`：`{"sheet": "...", "cell": "B4"}`
- `table`（Word）：`{"table_index": i, "row": r, "col": c}`
- `paragraph`（Word）：`{"index": n}`（从 0 起）
- `page`：`{"page": n}` —— **物理页序号，从 1 起**；印刷页码另存 `page_label`，不靠单一偏移表达
- `rect`（PDF 文字/区域）：`{"page": n, "bbox": [x0,y0,x1,y1], "unit": "pt"}`
- `image`：独立图片保留像素坐标与宽高 `{"pixel_bbox": [...], "width": w, "height": h, "status": "unrecognized"}`，不强行转 pt

```python
@dataclass
class DocumentBlock:
    block_id: str
    kind: str                 # "heading"|"paragraph"|"table"|"image"
    text: str | None = None
    source_refs: list[str] = field(default_factory=list)
    # 表格专用：单元格级来源映射（修订 #2）
    rows: list[list[str]] | None = None
    cell_sources: list[list[str]] | None = None   # 与 rows 同形，逐格对应 source_id
    # 图片
    image_status: str | None = None               # "unrecognized"|"ocr_text"
    ocr_text: str | None = None

@dataclass
class Document:
    doc_id: str
    file_name: str
    format: str               # "xlsx"|"csv"|"docx"|"pdf_text"|"txt"|"md"|"html"
    blocks: list[DocumentBlock] = field(default_factory=list)
    registry: dict[str, SourceEntry] = field(default_factory=dict)
    page_count: int | None = None
    sheet_names: list[str] | None = None
    warnings: list[dict] = field(default_factory=list)   # 读取层告警
```

> 注：`Document` 中 `warnings` 等带默认值的字段统一用 `field(default_factory=...)`，避免普通 `@dataclass` 的字段顺序报错。

**TXT/MD/HTML 定位**：无 cell 时用行号或字符区间 `{"line": n}` / `{"char_range": [a, b]}`（修订 #2）。

---

## 2. 多文件入口（修订 #1）

```python
@dataclass
class DocumentBundle:
    documents: list[Document]          # 按输入顺序
    registry: dict[str, SourceEntry]   # 全 bundle 合并注册表，source_id 已含 file_index 命名空间
    warnings: list[dict] = field(default_factory=list)

def read_documents(paths: list[str]) -> DocumentBundle
```

- 单文件是 `documents` 只含一个元素的特例。
- `understander.run(bundle)`，不再接收单个 `Document`。
- 跨文件引用（如正文 + 配额附件）在 bundle 内用 `source_id`（含 file_index）唯一指向。

---

## 3. 保守分类器（修订 #1）

```python
def classify_document(document: Document) -> dict:
    # {"doc_type": "blank_questionnaire" | "filled_questionnaire"
    #           | "response_data" | "quota_attachment" | "other" | "unknown",
    #  "confidence": float, "reason": str}
```

- 增加 `unknown`（无法确定），不得强行归类后丢弃。
- 允许「正文问卷 + 配额附件」组合：`quota_attachment` 不作为 `other` 丢弃，而是与正文一起进入 bundle。

---

## 4. 校验器（纯程序，无 AI）

```python
class QuestionnaireValidator:
    def validate(self, questionnaire, document_index, registry) -> ValidationReport
```

校验结果拆成三项，不混为一谈（修订 #4）：

| 结果 | 含义 | 判定方式 |
|---|---|---|
| `structural`（结构有效性） | 来源编号存在、字段完整、引用有效、选项编码/跳转/配额/矩阵结构完整 | 程序确定性检查 |
| `coverage`（内容覆盖） | 原始内容块 ↔ 第一遍索引 ↔ 第二遍结果 三者核对，是否漏整题/漏选项/漏配额 | 程序核对 |
| `semantic`（语义不确定） | 引用内容是否真支持 AI 结论、漏题是否关键、未识别图片是否含关键题目 | 保留为确认项，不冒充已证明 |

```python
# ValidationReport:
# {
#   "status": "pass" | "confirm" | "block",
#   "structural": [issues],   # 确定性
#   "coverage":  [issues],    # 内容核对
#   "semantic":  [items],     # 待确认，不改写为已证明
#   "retry_targets": [{"section_id"|"qid", "reason"}],
#   "needs_confirmation": [{"kind": "price|time|screening|image", "source_refs", "message"}],
# }
```

- 未识别图片**不默认判无关**：无法确定 → `confirm`；确认影响关键题目 → `block`。
- 程序只能判定「引用是否存在、字段是否完整、引用链是否闭合」，**不能**仅凭编号判定「该内容支持整条题目含义」。

---

## 5. 理解器（两遍 + 定点重试，仅编排不校验）

```python
class QuestionnaireUnderstander:
    def __init__(self, llm, validator, *, schema_version, prompt_version, model_id, ...): ...
    def run(self, bundle: DocumentBundle) -> UnderstandResult
```

- **Pass 1（结构识别，不删减）**：判空白/已填/答卷 → 标章节/题目/选项/配额位置 → 标页眉页脚/编辑备注 → 找产品/品牌/人群线索 → 产出分块计划。只标记，不删原文。
- **Pass 2（逐章提取完整问卷）**：输出题号/题干/题型/选项与原始编码/跳转终止排他/管道循环/配额与答题者条件，每条带 `source_refs`。
- 每章提取后 `validator.validate` → 失败章节**定点重试**（`max_retries`）→ 仍失败转 `confirm/block`。
- **不确定的题型/规则/配额：保留原文 + 标 `unresolved`**，绝不自动编补满足 Schema。

---

## 6. Schema 2.0 与旧版兼容（修订 #3）

- **保留 Schema 1.0 文件与旧校验入口**（`questionnaire.schema.json` + `survey_parser.py` + `validate_questionnaire`）。
- **新建独立 Schema 2.0**：统一文档来源结构；位置对象只在注册表，问卷内的 `source_refs` 只放编号、不再附一份可冲突的 `location`。
- 1.0 中章节（`source_sheet`/`header_cell`）、元数据（`sheets`）、证据（`sheet`/`cell`）都嵌了 Excel 字段，**不能只替换 `evidence`**，所以 2.0 是独立文件，不做就地升级。
- **结构合法 vs 可执行分离**：带 `unresolved` 的草稿可保存；但关键规则未解决时**不得进入模拟**。
- 明确结构：
  - 开放题（open-end 选项）：沿用 `option.attr.open_end`，另支持 `question.type = "open_ended"`。
  - 未解析题型：`question.type = "unresolved"`，`question.raw` 保留原文 + `source_refs`。
  - `unresolved` 字段：`{"reason": str, "raw": str, "source_refs": [...]}`。

```python
def adapt_legacy_questionnaire(old: dict, bundle: DocumentBundle) -> dict  # → QuestionnaireV2
```

- 适配器**必须接收 `bundle`**：`{sheet, cell}` 只能定位，不能补出原始内容，也不能证明该单元格支持整条题目含义；由适配器把 1.0 的 `{sheet,cell}` 解析回 registry 中的 `source_id`。

---

## 7. 市场上下文（条目级约束，修订 #5）

```python
@dataclass
class ContextItem:
    item_id: str              # 稳定编号，供推断条目互相引用
    content: str              # 信息内容
    basis: list[str]          # source_refs 或 "inferred:<item_id>"
    source_type: str          # "provided" | "inferred" | "assumption"（来源类别）
    nature: str               # 信息性质（见下）
    confidence: float | None  # 可选置信度，独立于 source_type
    pending: bool = False     # 待确认

@dataclass
class SimulationAssumption:
    name: str
    value: object             # 具体参数值
    scope: str                # 适用范围（哪些 Agent / 阶段）
    seed: int                 # 随机种子
    rule_version: str         # 生成规则版本
```

关键区分（`nature` 字段）：
- `feature_tested`（问卷测试某功能） ≠ `feature_exists`（产品已具备该功能）
- `painpoint_listed`（问卷列出某痛点） ≠ `painpoint_prevalent`（消费者普遍存在该痛点）

- 三段仍保留：`provided` / `inferred`（逐条 `is_inference`）/ `assumptions`。
- **整体校验为 `confirm/block` 时，市场上下文标 `draft: true` 或暂缓生成**，不作为可运行结果交付。
- 模拟假设必须有参数值 + 适用范围 + 随机种子 + 规则版本；`reproducible` 标记单独不足以保证可复现。

---

## 8. 四份产物

| 文件 | 内容 |
|---|---|
| `questionnaire.json` | 完整问卷（Schema 2.0） |
| `market_context.json` | 三类信息（条目级，含 nature/pending/draft） |
| `document_index.json` | 章节结构 + 来源映射 + **持久化注册表**（修订 #2） |
| `parse_quality.json` | 结构/覆盖/语义三项 + 未识别图片 + 处理状态 |

---

## 9. CLI 与缓存（修订 #6）

```python
# backend/cli/understand_questionnaire.py
def main(input_paths: list[str], output_dir: str, *, language="zh",
         strategy="auto", force_ai=False, max_retries=2) -> int
```

缓存键（**含有效执行策略**，防强制 AI 拿到模板缓存）：

```python
cache_key = sha256(join(
    [file_hashes（按输入顺序）] + [file_count] +
    [effective_strategy] +           # "template" | "ai" | "forced_ai"
    [schema_version] + [prompt_version] + [model_id] +
    [reader_version] + [validator_version] + [adapter_version] +
    [output_language]
))
```

- `force_ai=True` 时**绕过结果缓存**（或把 `forced_ai` 写进 effective_strategy，使模板缓存键不匹配）。
- 缓存限定项目/用户范围；`project.py` 只存产物路径、版本、状态，不存完整问卷。

```python
@dataclass
class ExecutionTrace:
    strategy: str              # 实际执行路径：template / ai / forced_ai
    cache_hit: bool
    validation_status: str     # pass / confirm / block
    retries: list[dict]        # 重试记录（章节、次数、原因）
    model_calls: list[dict]    # 模型调用记录

@dataclass
class UnderstandResult:
    questionnaire: dict
    market_context: dict
    document_index: dict
    parse_quality: dict
    execution: ExecutionTrace
```

退出码（区分四态）：

| 码 | 含义 |
|---|---|
| 0 | 通过（pass） |
| 1 | 待确认（confirm） |
| 2 | 阻断（block） |
| 3 | 运行异常（异常/致命错误） |

验收报告据此证明「确实走了 AI / 命中缓存 / 校验状态 / 重试记录」。

---

## 10. 验收标准

| 输入 | 方式 |
|---|---|
| 益普索 XLSX | 固定解析器结果作基准；`force_ai=True` 走一次 AI 路径对比 |
| 结构不同的 DOCX | 验证通用识别 |
| 其余支持格式 | 每种至少一个读取层测试 |

自动测试用**固定模型响应**；少量**真实模型端到端**单独跑、结果分开报告。

---

## 11. 后续 Agent 分层（记录，第一步不动）

1. **画像生成层**：只读目标人群/筛选条件/配额。
2. **消费者初始记忆**：只含该消费者设定中已知的信息。
3. **问卷填写时**：按实际展示顺序接触题干/产品介绍/选项。
4. **社交传播时**：只传播其实际接触过的信息。
