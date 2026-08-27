# 问卷管线第二步：读取、分类与程序校验

本次只实现后端独立模块和测试，没有接入首页、上传接口、图谱、模拟或报告生成；没有调用 AI 或新增依赖。

## 第一阶段补丁

- 来源注册表合并和反序列化共用一致性检查：重复编号、键与条目编号不一致、总表与文件表不一致均拒绝。
- 文档告警汇总到 bundle，保留所属文件信息，不修改原文档。
- 旧版占位符使用题目所在详表定位，不能使用大纲所在表；找不到来源时记录错误，不生成空编号。
- Schema 2.0 恢复已解析题型的必要结构约束。未解析草稿可保存，但执行前必须完成全局校验。
- `is_executable()` 未提供 bundle 和文档索引时返回 `False`，不再把空问卷、缺选项和缺量表误判为可运行。

## 模块入口

```python
from app.utils.readers import read_documents
from app.utils.document_model import build_document_index
from app.services.document_classifier import classify_document
from app.services.questionnaire_validator import QuestionnaireValidator

bundle = read_documents(["问卷.xlsx", "配额.csv"])
document_index = build_document_index(bundle)
classifications = [classify_document(doc) for doc in bundle.documents]

# questionnaire 是已取得的 Schema 2.0 问卷；读取层不替代 AI 提取题目。
report = QuestionnaireValidator().validate(
    questionnaire, document_index, bundle.registry
)
```

第二步不提供 AI 理解入口或 CLI。固定模板可以使用 `parse_survey` 后通过 `adapt_legacy_questionnaire(old, bundle)` 转为 2.0；其他排版需要第三步的理解器。

## 支持格式及来源

| 输入 | 本步读取能力 | 来源定位 |
|---|---|---|
| XLSX | 任意表名/列，保留原值与合并单元格信息，不计算公式 | 工作表与单元格 |
| CSV | 保留字符串编码和带换行字段，不自动转换数值 | 表格行列、原始起止行 |
| DOCX | 正文、表格、页眉页脚、注释等包内文字 | 文档部件、段落或表格行列 |
| PDF | 文字区域及物理页；图片和无文字页登记告警 | 物理页、区域坐标（pt） |
| TXT / MD | 原始文字行；MD 图片标记未识别 | 行号 |
| HTML | 文字、标题和表格；不执行脚本，不读取外部图片 | 原始字符区间 |

DOCX 采用标准库只读解析受限 OOXML 包，避免为读取步骤安装额外依赖。复杂嵌套表、域、修订和图片会报告待核对，不宣称完整理解。XLSX 保留公式原文并提示未计算。扫描 PDF、独立图片、旧 DOC/XLS 转换仍在后续阶段。

来源编号由程序按文件输入顺序生成；同名文件拥有不同命名空间。文档索引包含全部来源注册表，可以使用 UTF-8 JSON 持久化，不能只保存 AI 摘要。

## 分类器

规则识别：空白问卷、已填问卷、答卷数据、配额附件；无法确定时返回 `unknown`。分类不删除任何文档。配额附件与问卷正文应一起送入第三步；答卷数据、已填写内容不能直接作为模拟答案。

这是保守的启发式分类，不保证判断准确。第三步需要综合多文件与结构识别结果作进一步判定。

## 校验与状态

- `validate_section(questions, registry)`：逐章结构与来源检查，不提前拒绝尚未解析的跨章引用。
- `validate(questionnaire, document_index, registry)`：全局检查，包括题目/选项唯一性、来源、条件/管道引用、循环依赖、矩阵结构、配额及内容覆盖。
- `structural`：确定性结构错误。
- `coverage`：原文块与已提取来源的覆盖差异、读取告警、可选 `question_index` 中的漏题。
- `semantic`：原始冲突、未识别图片等待确认内容，不冒充程序已经证明语义正确。
- `pass`：本次可检查约束通过；`confirm`：有未确认事项；`block`：有确定性错误或未解析的关键结构。

真实益普索问卷的价格、时间与配额冲突会保留。旧解析器只引用了部分单元格，尚未完成 AI 结构索引的其余文字会报告覆盖待确认，不能为了得到 `pass` 直接丢弃。

第三步要补齐分块计划、完整来源映射和明确的非题目内容分类；不支持的规则目前阻断，不能静默按默认规则执行。

## 安全与限额

默认每文件 50 MB，Office 包展开后 100 MB，PDF 300 页，表格 200000 格；同时限制文件数、来源数量与总文字量。超限返回带错误码的 `DocumentReadError`，不返回截断的成功结果。

不解压文件到任意路径、不执行公式/宏/HTML 脚本、不获取外部关系。XML 实体声明被拒绝。加密、损坏和不支持的文件明确报错。

本层未引入进程级超时或任务队列；外部服务接入时仍需由运行环境限制处理时限、并发和内存。

## 验证命令

在 `backend` 目录执行：

```bash
.venv/bin/python -m pytest tests/test_questionnaire_pipeline_step2.py tests/test_questionnaire_v2.py tests/test_survey_parser.py -q
.venv/bin/python -m pytest -q
```

测试仅使用本地夹具和临时目录，不调用模型、不访问网络、不覆盖用户问卷。运行产物应继续写入现有被 Git 忽略的项目运行目录。

本次回归：新增 54 项测试，全套 270 项通过；5 条警告为现有 SWIG 类型弃用提示。真实 XLSX 的 41 道题完成来源适配，结构检查无错误，原文冲突及覆盖待确认仍保留。
