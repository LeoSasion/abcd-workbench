---
name: "ABCD Design System"
description: "智能业务，驾驭数据；面向可追溯分析的可审计工作台。"
colors:
  primary: "#116A82"
  primary-hover: "#15546A"
  accent-selected: "#E3F6FA"
  accent-soft: "#F1FBFD"
  background: "#F5F8FB"
  surface: "#FFFFFF"
  panel: "#F8FAFC"
  border: "#D7E2EC"
  text: "#172033"
  muted: "#5D6B7C"
  rail-top: "#155F76"
  rail-mid: "#1B5063"
  rail-bottom: "#1C3846"
  rail-active: "#174B5C"
  on-accent: "#FFFFFF"
  success: "#15803D"
  warning: "#B45309"
  danger: "#DC2626"
typography:
  headline:
    fontFamily: "Inter, Segoe UI, Microsoft YaHei, Arial, sans-serif"
    fontSize: "18px"
    fontWeight: 750
    lineHeight: 1.3
  title:
    fontFamily: "Inter, Segoe UI, Microsoft YaHei, Arial, sans-serif"
    fontSize: "15px"
    fontWeight: 750
    lineHeight: 1.35
  body:
    fontFamily: "Inter, Segoe UI, Microsoft YaHei, Arial, sans-serif"
    fontSize: "13px"
    fontWeight: 500
    lineHeight: 1.45
  label:
    fontFamily: "Inter, Segoe UI, Microsoft YaHei, Arial, sans-serif"
    fontSize: "12px"
    fontWeight: 600
    lineHeight: 1.35
  metadata:
    fontFamily: "Inter, Segoe UI, Microsoft YaHei, Arial, sans-serif"
    fontSize: "11.5px"
    fontWeight: 550
    lineHeight: 1.35
  mono:
    fontFamily: "SFMono-Regular, Consolas, Courier New, monospace"
    fontSize: "12px"
    fontWeight: 500
    lineHeight: 1.4
rounded:
  sm: "6px"
  md: "8px"
  lg: "10px"
  pill: "999px"
spacing:
  xs: "4px"
  sm: "8px"
  md: "12px"
  lg: "16px"
components:
  button-primary:
    backgroundColor: "{colors.primary}"
    textColor: "{colors.on-accent}"
    typography: "{typography.body}"
    rounded: "{rounded.sm}"
    padding: "0 12px"
    height: "32px"
  button-primary-hover:
    backgroundColor: "{colors.primary-hover}"
    textColor: "{colors.on-accent}"
  button-secondary:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.text}"
    typography: "{typography.body}"
    rounded: "{rounded.sm}"
    padding: "0 12px"
    height: "32px"
  button-secondary-hover:
    backgroundColor: "{colors.accent-soft}"
    textColor: "{colors.primary-hover}"
  button-compact:
    rounded: "{rounded.sm}"
    height: "28px"
  icon-button-compact:
    rounded: "{rounded.sm}"
    width: "28px"
    height: "28px"
  input-standard:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.text}"
    typography: "{typography.body}"
    rounded: "{rounded.sm}"
    padding: "0 10px"
    height: "32px"
  chip-info:
    backgroundColor: "{colors.accent-soft}"
    textColor: "{colors.primary-hover}"
    typography: "{typography.label}"
    rounded: "{rounded.pill}"
    padding: "0 8px"
    height: "22px"
  card-operational:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.text}"
    typography: "{typography.body}"
    rounded: "{rounded.md}"
    padding: "12px"
  nav-rail-item:
    backgroundColor: "{colors.rail-mid}"
    textColor: "{colors.on-accent}"
    typography: "{typography.metadata}"
    rounded: "{rounded.md}"
    width: "48px"
    height: "50px"
  dialog-application:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.text}"
    typography: "{typography.body}"
    rounded: "{rounded.lg}"
    padding: "16px"
  relationship-node:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.text}"
    typography: "{typography.body}"
    rounded: "7px"
    padding: "0"
    width: "198px"
  widget-card:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.text}"
    typography: "{typography.body}"
    rounded: "{rounded.md}"
    padding: "12px"
---

# Design System: ABCD

## Overview

**Creative North Star: "可审计工作台 / The Auditable Workbench"**

ABCD 是供运营、财务和专业分析人员长期使用的高密度业务工作台。它的视觉语言应透明、务实、谨慎而自信：先让数据来源、口径、关系、状态和下一步动作一目了然，再表达智能与效率。

界面不是营销落地页，也不是科幻驾驶舱。品牌辨识度来自稳定的蓝青语义、清晰的操作层级、柔和而有限的层叠，以及每个结果都能被核验和追溯的产品表达。

L1“商务蓝青”是本文件 frontmatter 的初稿参考色板，也是无用户配置时的内置默认；它不是唯一主题。产品运行时支持 L1–L4 亮色主题与 D1–D2 深色主题，所有主题共享同一套语义角色。实际界面必须读取当前 theme metadata，不得把本文件的 L1 色值直接散落进业务组件。

**Key Characteristics:**

- 安静、紧凑、可扫描，适合长时间重复操作。
- 状态、来源、影响和确认边界比装饰更突出。
- 柔和层叠但不堆叠卡片，结构始终比阴影更重要。
- 人工与 AI 创建的资产遵守相同的可见反馈和操作规则。
- 多主题共享语义角色，亮色与深色都保持同等产品能力。

**The Evidence Before Ornament Rule.** 任何视觉强调都必须帮助用户识别对象、状态、来源、风险或下一步动作；不能只为“更像 AI 产品”而增加发光、渐变或装饰。

## Colors

frontmatter 记录 L1 的语义参考值。颜色的长期契约是角色而不是某组固定十六进制值：页面背景、主要表面、次级面板、边框、正文、弱文字、主操作、选中态、浅提示和导航栏角色必须由运行时主题提供。

当前内置主题为 L1“商务蓝青”、L2“青墨绿”、L3“明亮湖蓝”、L4“低饱和蓝绿”、D1“深海青”和 D2“墨绿夜航”。前四套为亮色主题，后两套为深色主题；切换主题只改变角色值，不改变角色职责或产品能力。

- **Primary:** 主操作和当前焦点使用 `primary`；悬停和更深强调使用 `primary-hover`。同一操作区只保留一个主要动作。
- **Neutral:** `background` 承载工作区底色，`surface` 承载主要内容，`panel` 承载输入区、表头和次级分组，`border` 表达结构而不是装饰。
- **Selection:** `accent-selected` 用于已选对象，`accent-soft` 用于弱提示、悬停和低优先级背景，不能代替明确的选中描边或状态文字。
- **Navigation:** 导航栏使用 `rail-top`、`rail-mid`、`rail-bottom` 和 `rail-active`；主导航与业务内容共享主题，但保持足够的层级差。
- **Status:** `success`、`warning`、`danger` 只表达真实语义。错误组件、失败事务和破坏性操作使用 danger；待验证和需要注意的状态使用 warning；已验证或完成状态使用 success。
- **Charts:** 图表、图例、滚动条、hover、disabled 和选中反馈都从当前主题与图表能力注册表派生，不能另建局部配色体系。

**The Multi-Palette Rule.** L1 是设计基线，不是硬编码目标；新增或修改组件必须在 L1–L4、D1–D2 下保持可读、可操作并具有一致的语义层级。

**The Evidence Signal Rule.** 成功、警告和危险必须同时提供文字、图标、描边或可访问语义，不能只依赖颜色。

## Typography

界面采用现代系统无衬线字体栈，中文优先保证清晰、稳定和跨 Windows 环境可用。常规层级依次为页面标题、区块标题、正文、标签和元数据；代码、键值、摘要标识和可复制技术内容使用等宽字体。

- 页面标题只承担页面身份，不用超大字号制造营销式层级。
- 区块标题与控件标签保持紧凑，利用字重和间距而不是不断放大字号区分层次。
- 金额、计数、百分比和排名使用 tabular numerals，避免刷新时宽度跳动。
- 长字段名和业务名称优先完整提示、合理换行或省略号，不通过压缩字号解决。
- 按钮和状态标签使用短、明确、可执行的文字；AI 相关文案不得用夸大的“全自动”掩盖确认或失败边界。

**The Role Hierarchy Rule.** 每段文字只承担一个明确角色；不要用颜色、粗体和字号同时竞争同一层级。

## Layout

应用外壳由主导航、资产栏、主工作区和可选检查器组成。资产栏与检查器可以折叠或调整宽度，主工作区始终保留操作焦点。AI 助手是跨页面面板，不是一级导航页面。

- 横屏设计基准为 `1920×1080`，竖屏设计基准为 `1080×1920`，均按浏览器 layout viewport 的 CSS px 计算。
- 短边不小于 `720px` 时，页面可按宽高比和组件可用空间正常重排。
- 短边小于 `720px` 时，逻辑短边固定为 720，再将应用、Dialog、SideSheet、Toast 和下拉层等 Portal 统一等比缩小；不再触发新的更窄排版。
- 组件内部可以使用 container query 响应真实可用空间，但不得破坏全局短边底线。
- 视口变矮不能把资产列表压成意外的小滚动区；页面不得产生无意义的横向滚动。
- 浏览器原生缩放不能被禁用，也不能被全局兼容缩放反向抵消。
- 卡片只用于独立组件、重复记录、事务弹窗和真实配置块；相关字段和说明优先用分组、间距与分隔线表达。

**The Four-Region Rule.** 主导航、资产栏、工作区和检查器各自只承担一种信息职责；不要在工作区内部复制资产导航，也不要在资产栏堆放局部编辑器。

**The 720 Floor Rule.** 720 以下只做统一缩放兼容，不再发明新的信息架构或隐藏关键操作。

## Elevation & Depth

ABCD 采用柔和层叠。主要表面通过背景色阶、细边框和有限的环境阴影形成前后关系；阴影可以帮助识别可交互卡片、当前焦点和临时浮层，但不能成为每个容器的默认装饰。

- 工作区基础面板保持低抬升，常规卡片允许轻量环境阴影或在 hover、选中时短暂增强。
- 下拉层和小型浮动面板使用中低层阴影，必须清楚高于当前内容但不压过 Dialog。
- Dialog 与 SideSheet 使用更明显、低扩散的环境阴影，并配合遮罩、边框和焦点管理表达事务边界。
- 选中态优先使用语义描边和焦点 halo；错误态使用 danger 描边与错误说明，不能只增加阴影。
- 动效只用于状态变化、展开收起、保存、加载和拖拽反馈；控件以 180ms 为主，内容显隐为 160ms，短促外壳与变换反馈为 120–140ms，并尊重 reduced motion。
- 加载反馈至少延后 1 秒显示，短请求不闪现转圈、加载文案或骨架；刷新保留已有结果，首次加载可留白。只延后提示，不延后请求或结果；长任务保留进度和取消入口，错误与确认立即呈现，提交后立即防止重复操作。

**The One-Level Lift Rule.** 同一工作区内只保留一个主要抬升层级；只有浮层、对话框或当前交互对象可以明显高于它。

## Shapes

形状语言紧凑、克制且连续。标准控件使用轻微圆角，卡片与工具栏使用中等圆角，Dialog 使用更完整的圆角；胶囊形只保留给状态、标签和短控制，不用于大面积容器。

- 小圆角用于按钮、输入框、选择器和紧凑图标按钮。
- 中圆角用于工具栏、操作卡片、仪表盘组件和常规面板。
- 大圆角用于 Dialog 等明确的事务容器。
- 关系节点允许介于控件与卡片之间的紧凑轮廓，但同一画布必须统一。
- 图标按钮保持稳定方形，必须有可访问名称和 tooltip。

**The Shape Meaning Rule.** 圆角大小随对象层级增长；不要用胶囊或超大圆角把普通业务容器包装成装饰组件。

## Components

**The Traceable Component Rule.** 每个可操作组件都应让用户看见对象身份、当前状态、来源或影响，以及下一步动作；隐藏这些信息来换取“干净”不是简化。

### Buttons

- **Primary:** 标准高度的实底主操作，一个操作区只使用一次；保存、导入、确认和执行等提交动作优先。
- **Secondary:** 表面色背景与结构边框，用于刷新、预览、取消和普通工具栏操作。
- **Compact:** 紧凑按钮与 icon-only 控件保持稳定尺寸；图标不能替代可访问名称。
- **States:** hover 使用浅提示或更深主色，focus-visible 使用清晰 halo，disabled 同时降低对比并取消可执行光标。

### Inputs and Selects

- 输入框和选择器保持一致高度、轻圆角与结构边框。
- hover 强化边框，focus 使用主色边框和 halo；错误状态使用 danger 语义并提供文字说明。
- 下拉选项、滚动条和弹出层必须跟随当前产品主题，不跟随操作系统深色模式形成局部反色。

### Chips and Status Tags

- 标签承载来源、筛选或状态，使用短文字、图标和轻量背景。
- 可点击标签必须具备 hover、focus 和 selected 状态；纯状态标签不能伪装成按钮。
- 待验证、系统引用和已验证状态使用各自图标与语义色，不只改变文字颜色。

### Cards and Containers

- 操作卡片使用主要表面、细边框和柔和环境阴影；hover 只做一级抬升或边框增强。
- 仪表盘组件单击选择，双击数据点才触发联动；切片器仍可单击筛选。
- 失效或配置错误的组件使用 danger 描边、错误标题、原因和修复指引。
- 人工与 AI 创建的组件具有相同的移动、编辑、复制和删除能力。

### Navigation and Workspace Chrome

- 主导航项使用图标加短标签，active 状态同时改变背景、文字和语义标记。
- 资产栏展示当前一级页面的真实对象列表；不得在工作区顶部复制同一列表。
- 检查器在编辑或选择组件时展开，用户手动收起后再次选择对象应能重新打开并刷新上下文。

### Dialogs and SideSheets

- Dialog 用于需要明确确认的事务；SideSheet 用于保留工作区上下文的属性、历史和详情编辑。
- 打开后管理焦点，Esc 关闭并将焦点归还触发器；滚动范围限定在正文，不允许横向溢出。
- 头部说明对象身份，正文说明影响，底部操作区保持主要动作唯一。

### Relationship Graph Nodes

- 节点显示表身份、行数、字段数、关键字段和关系数量；系统引用具有独立但克制的状态样式。
- 选中节点和关系必须能在右侧详情中定位到相同对象，概览与完整画布读取同一配置。

## Do's and Don'ts

### Do:

- **Do** 使用语义 `--bi-*` token 构建组件，并在 L1–L4、D1–D2 下验证可读性和交互状态。
- **Do** 以 L1 作为初稿和空配置基线，同时把当前运行时 theme metadata 视为界面颜色的最终来源。
- **Do** 明确展示状态、来源、影响和下一步动作，使结果可读、可核验、可追溯。
- **Do** 把强调色留给主要动作、当前焦点和真实语义信号。
- **Do** 使用柔和环境阴影辅助分层，并让边框、色阶和间距继续承担主要结构。
- **Do** 保持键盘焦点可见，让状态具有文字或等价语义，并满足 WCAG AA。
- **Do** 在 720px 短边底线以下统一缩放完整应用及 Portal，而不是继续拆改布局。
- **Do** 让人工与 AI 创建的同类资产具备一致的操作能力和反馈。

### Don't:

- **Don't** 把 L1 的十六进制值写进业务组件，或只在单一亮色主题下判断完成。
- **Don't** 只用颜色表达成功、警告、危险、选择或失效状态。
- **Don't** 嵌套装饰卡片、重复资产导航，或用阴影制造没有信息职责的层级。
- **Don't** 使用营销式大留白、超大标题、霓虹发光或科幻驾驶舱装饰干扰业务操作。
- **Don't** 通过缩小字号、禁用浏览器缩放或隐藏关键动作解决窄屏问题。
- **Don't** 允许长字段名、弹窗、检查器或数据表制造无意义的页面级横向滚动。
- **Don't** 用单击图表数据点同时承担选择组件和触发联动两种行为。
- **Don't** 让视觉上的“成功”掩盖数据质量、关系验证、权限、确认或执行失败。

页面能力与业务流程以[产品总纲](docs/product/scope.md)为准；图表能力以[图表能力注册表](config/chart_capabilities.json)为准；视觉变更按[质量检查](docs/quality/checks.md)与[NVDA 清单](docs/quality/nvda.md)验收。
