# 交代各家 Agent 的话：为什么四份写得不一样

交代话本身不写每张的输入格式和正负片：离线页生成交代时项目还没导入，在线页的极性也可能之后才在①确认。正负片由用户在①确认（没有确认不按负片处理），执行者照 `new`、`sample` 的 NEXT 请用户确认；脚本在确认前拦住取样和处理。负片原样中查暗尘、③ 的预览正片中查亮尘、复核检查图按检测正像出，这些规则写在 SKILL.md、AGENTS.md 和 criteria.md 里，执行者和复核者从那里读到。交付说明注明输出格式、依据和有损再压缩时的证明范围。

页面 ② 里点某家 Agent，页面会生成一段交给它的话（`assets/review-station.html` 的 `promptFor()`，旁边一行 `WHY` 是给用户看的一句话理由）。四份的内容相同：技能路径、项目或扫描件位置、已选的强度、第一条命令、"之后只照 NEXT: 做"、复查站怎么给用户、命令有时长限制时怎么办、完成标准。写法不同，依据是各家公开的写提示词建议，加上我们自己对这些模型的实测。改这几段话之前先读这一页，别把针对性的部分改没了。

## 共同的部分（所有 Agent 都有）

导入后，执行者运行 `dust.py sample <项目>`。按 `references/criteria.md` 检查本批每张抽样的 1:1 原图与增强图，填入编号、类别、档位、把握度和一句依据，再用 `--file` 提交。看不了图时用 `--auto`，明确告诉用户未经目视确认。接手已有项目先看命令报告的登记状态。各家沿用同一段可复制的交代，预设档位的项目也要生成示意。

- **第一条命令写死**，之后"只照每条命令最后一行 NEXT: 做"。各家都容易在第一步自己设计方案；给出确切命令最省事。
- **强度已经选好，不要再问**。用户在页面上选过一次，Agent 再用文字问一遍会让人烦。
- **像素只能由技能脚本改**。这是实测里最重要的一条，见下面"实测"。
- **完成 = 用户在复查站正式提交"全部通过"，再 deliver**。没有这句，Agent 跑完脚本就会宣布完成。
- **"dust.py 会在本机 127.0.0.1 上起一个网页服务放复查页，这是我要的"**：反重力（Antigravity）内置的安全规则会拦下"技能自带脚本在本机端口上起后台服务"，除非用户的原话里要了它。这句话让用户的请求里明确包含复查页服务。其它 Agent 读到也无害。
- **命令有时长限制时**：把网址给用户、结束这一轮，用户说"提交了"再跑 `wait --timeout 5`。Codex、Gemini 的命令都有超时，`wait` 会被杀掉。

## 实测（2026-11 的六方对比：同四张原图、同一段任务，各模型不用本技能、自己写程序除尘；再把每个模型改动最大的修补裁成小图，隐去模型名，由两个 Opus 复核员加一个裁决员盲审）

| 模型 | 把真实内容当灰尘去掉 | 明显灰尘清除率 | 盲审里的误伤例子 |
|---|---|---|---|
| Gemini 4 Carbon | 35 / 48 处 | 94.5% | 一列窗户高光、天上的一只鸟、树梢间露出的天空 |
| Gemini 4 Neon | 26 / 48 | 99.7% | 船体的锈迹、水面波纹的高光 |
| Claude Opus | 22 / 48 | 76.8% | 红船旁的漂浮物、机场地面上的浅色短线 |
| GPT-6.2 Astra（Codex） | 17 / 48 | 96.1% | 水面、建筑立面、云的高光 |
| GPT-6.2 Sol | 3 / 27 | 76.5% | 最保守，漏得多 |
| Claude Fable（本技能的前身流程，约 80 个 Opus 复核子代理） | 0 / 44 | 95.6% | 毛发有 16 根只去掉一半 |

注意：Fable 那一行不是"冷启动"，而是带复核员的成熟流程；盲审员也是 Opus，和 Fable 流程里的复核员同一家，对它有主场优势。原始数据和图没有随技能发布。

没有一个模型"又干净又不伤图"。所以四份话都把"不要自己另写检测或修补代码"放在约束里，并且**点出这个模型自己最容易误伤的东西**（Codex：水面、建筑立面、云的高光；Gemini：窗户和水面的高光、飞鸟、树梢间的天空、锈迹这类细小的亮色或纹理），比泛泛说"小心误伤"管用。DeepSeek 没有参加这次测试，它那份只写通用约束。

## Claude（Claude Code / 桌面 App）

- **说"直接动手，不用先给我方案"**：Claude 默认先给计划再等确认；官方建议把"要你做"还是"要你建议"说清楚。
- **长命令放后台、不要轮询**：Claude Code 有后台任务和完成通知，`run`、`wait` 放后台最省上下文。
- **复查站用内置浏览器（预览面板）打开**：桌面 App 能把页面放在对话旁边。
- **2 档起用 Opus 子代理当复核员，派之前先查用量**：候选裁决按 ~2000 token/候选算，一次派几十个子代理会把 5 小时额度用光（实测踩过）。
- **"说没有误伤之前先在 1:1 下亲眼看，并说出看了几处"**：官方建议给出可验证的完成标准；这一条也是用户的硬要求。

依据：[Claude Code 最佳实践](https://code.claude.com/docs/en/best-practices)、[Anthropic 工程博客：Claude Code best practices](https://www.anthropic.com/engineering/claude-code-best-practices)、[Be clear and direct](https://platform.claude.com/docs/en/build-with-claude/prompt-engineering/be-clear-and-direct)。

## Codex（GPT）

- **"任务 / 约束 / 完成标准"三段分开写，完成标准逐条可核对**（看输出里的 `outside masks 0`、`verified identical: True`）：OpenAI 的 Codex 建议明确"做完是什么样、怎么验证"。
- **点名技能目录，说 `~/.agents/skills` 里另有的同名副本可能是旧的**：Codex 会自动加载 `~/.agents/skills` 和目录里的 `AGENTS.md`；电脑上留着旧副本时很容易用错（评审时就差点用错）。
- **复查站沙箱里起不来就照输出里的命令请用户在沙箱外跑**：Codex 默认沙箱可能不允许监听端口。
- Codex 桌面会话可以用可见的内置浏览器；Codex CLI 的复查窗口由脚本打开。

依据：[Codex best practices](https://developers.openai.com/codex/learn/best-practices)、[Codex prompting](https://developers.openai.com/codex/prompting)。

## Gemini（反重力 / Antigravity）

- **顺序是 背景 → 任务 → 每步自查 → 约束（放最后）**：Google 的 Gemini 3 提示词指南建议把上下文放前面、具体指令和约束放在最后；放在开头的否定约束（"不要……"）在长任务里容易被丢掉。
- **"每步之后自查"单列**：官方建议把验证步骤写进提示词里，而不是只给目标。
- **"需要批准的命令，我会在反重力里点批准"**：反重力对写文件、起服务会弹批准；说清楚由用户来点，Agent 就不会卡住或绕路。
- **约束里点出它的误伤类型（窗户和水面的高光、飞鸟、树梢间的天空、锈迹）**：Carbon 和 Neon 在实测里误伤最多，盲审里的例子就是这几类。

依据：[Gemini API 提示词策略](https://ai.google.dev/gemini-api/docs/prompting-strategies)、[Gemini 3 prompting guide（Vertex AI）](https://docs.cloud.google.com/vertex-ai/generative-ai/docs/start/gemini-3-prompting-guide)、[Thinking 模型提示词指南](https://docs.cloud.google.com/gemini-enterprise-agent-platform/models/thinking/prompting-guide)。

## DeepSeek

- **短、编号、所有要求都在这一条用户消息里**：DeepSeek 的推理模型建议不靠系统提示词，把指令直接写进用户消息，简洁、结构化，少给"怎么想"的示范。（这几条来自第三方平台的文档，DeepSeek 官方没有单独的 Agent 指南。）
- **"看不了图片就直接告诉我，不要假装看过"**：很多接 DeepSeek 的 Agent 外壳不支持看图；看图的步骤交给用户在复查站做。
- **不点名误伤类型**：没有实测数据，不编。

依据（第三方）：[Together AI：Prompting DeepSeek-R1](https://docs.together.ai/docs/prompting-deepseek-r1)、[Helicone：How to prompt thinking models](https://helicone.ai/blog/prompt-thinking-models)、[SambaNova：Reasoning models](https://docs.sambanova.ai/cloud/docs/build-with-sambanova/reasoning)。

## 其他 Agent（通用）

给 GitHub Copilot、Trae 等没有专门卡片的 Agent；Qoder · 通义、Grok Build（原 Cursor）、MiniMax Code、Kimi Code、ZCode · 智谱 也用这一份，只把 `DUST_AGENT=other` 换成各自的 `qwen / grok / minimax / kimi / zhipu`，末尾加一行该家的注意事项（技能装在哪；Grok Build 和 Qoder 跑命令常要用户批准，让它停下等，不许绕开；Kimi Code 命令有时长限制时先给网址再结束这一轮；MiniMax Code 长命令放后台）。这五家没有参加过真实对比测试（早期横向对比只覆盖 Claude、Codex、Gemini；DeepSeek 也没参加），所以没有针对性的"它最容易误伤什么"。MiniMax Code 在新流程里做过一次真实执行（Codex 复核），那不是对比测试。不依赖任何一家的特性，按各家提示词建议里共同的部分写：背景（技能目录、先读 AGENTS.md 和 SKILL.md）→ 编号步骤 → 约束 → 逐条可核对的完成标准。另外三点：每条命令前加 `DUST_AGENT=<名字>`，脚本才认得出它（交接和复核者的身份检查靠这个）；本机复查页服务"是我要的"（有的 Agent 会拦本机端口）；看不了图就直说，不要假装看过。以后哪家用的人多了，再给它单独一张卡片和一份针对性的话。

## 右侧显示的本机依据

| 使用环境 | 如何显示复查页 |
| --- | --- |
| Claude Code 桌面版 | 调用可用的 `preview_start` 打开复查站地址，保留右侧预览。 |
| Codex 桌面版 | 会话提供可见的内置浏览器时，在右侧显示复查站。命令行版使用独立窗口。 |
| Gemini／反重力 | Antigravity IDE 提供 Simple Browser，可在右侧分栏显示。独立应用的 `/browser` 使用 Chrome，只有这项能力时使用项目窗口。 |
| Grok Build | 内置 `browser_navigate` 的 `position: "side"` 显示侧边浏览器。 |
| ZCode | 能操作工作台的会话使用其内置浏览器面板；只提供命令行的会话使用独立窗口。 |
| 其他 Agent 中的 VS Code Copilot、TRAE SOLO | VS Code 可用 `open_browser_page` 或 Simple Browser 右侧分栏。TRAE SOLO 有本机预览命令，当前会话能调出预览时优先使用。 |
| DeepSeek Harness、QoderWork／通义、MiniMax Code、Kimi Code、其他未核实宿主 | 自动打开项目专用的 Chromium 窗口，贴到屏幕右侧。 |

本机只读核对过 Claude 的 `preview_start({url})` 说明、Codex 的可见 IAB 接口、反重力 IDE 的 `simpleBrowser.api.open` 及独立应用的 Chrome 要求、Grok Build 的 `cursor-browser-automation` 参数表、VS Code 的 `open_browser_page` 和 `ViewColumn.Beside`、TRAE SOLO 的 `icube.common.commands.tooling.openPreview` 和 ZCode 的浏览器面板及导航界面。ZCode 的 `workbench.browser` 也用于记录 UI 操作，不作为可直接调用的 Agent 命令。QoderWork 随包的导航工具和按文件路径打开的作品预览，均不足以证实它能将任意本机网址展示在对话右侧。每家都依当前会话实际暴露的工具选择。

优先使用可见内置面板时，在首次 `new` 前设置 `DUST_PANEL=off`。打开成功后用 `dust.py panel 项目 --off` 记下本项目选择，每轮 `wait` 后保留原页。工具不可用时撤销环境变量，运行 `dust.py panel 项目 --on`。没有可用的专用 Chromium 窗口时，Agent 把命令输出里的本机链接给用户自行打开。SSH 和图形权限受限时沿 NEXT 给可访问的本机链接。本机 ◐ 的窗口偏好也由所有项目共用。

## 交代复核者的话

页面 ② 选了复核者后，用户只把 `promptFor()` 生成的一段话交给执行者。每家执行者的提示词都写明复核者是谁，以及首轮 `review` 完成后要运行的 `handoff` 命令。`promptReviewer()` 根据复核者、执行者、当前强度及意见处理方式生成复核说明。

- 在线页面把当前选择和复核说明一起提交到 `/api/reviewer_prompt`。确认本次选择已保存后，页面恢复简短的 `handoff` 命令，执行者运行时从复查站读取说明。
- 离线、正在保存或保存暂时失败时，页面把复核说明放在同一段话末尾，以 `----- 复核者的话 -----` 分隔。执行者保存分隔线以下的全文，按消息里的 `--file`、`--reviewer`、`--mode` 及可选的 `--auto-low` 交接。
- 手动方式收在③折叠的“手动转贴给……（备用）”里。执行者收到转贴提示时，告知用户将 `项目/复核/交给复核者.md` 的内容贴给指定 Agent。
- 每家复核者的提示词都要求逐轮 `suggest`、`audit`，直到 `ALL ACCEPTED`。后台会话中途必须退出时，写 `项目/复核/交回执行者.md`，让执行者知道从哪里接回。

四份复核者的话共同点：只用 `audit` 和 `suggest`、不改像素；真实细节（高光、飞鸟、星点、桅灯、水珠）不要报；拿不准的标 low；用户拒绝过的同一处不重复报。按模式说明意见怎么用：逐条决定时"意见先给我看"，自动模式时"你报的会直接被返工，只报确信的"。各家的写法沿用上面执行者那份的依据：

- Claude：直接开始，长命令放后台，说出看了几张检查图。
- Codex：任务、约束、完成标准分三段；点明要写 `项目/复核/` 文件夹（沙箱要有写权限）；点出它自由发挥时容易误报的水面、立面、云的高光。
- Gemini：背景 → 任务 → 每轮自查（坐标是全图像素）→ 约束放最后；点出它容易误报的窗户和水面高光、飞鸟、树梢间的天空。
- DeepSeek：短、编号、全在一条消息里；看不了图就直说，复核必须看图。

## 改这几段话时

- 四份话的事实部分（路径、命令、强度）都由 `promptFor()` 从页面状态拼出来，不要写死。
- 新加一家 Agent：在页面的 `AG`、`promptFor()`、`WHY` 各加一项，在 `scripts/dust.py` 的 `AG_NAME` 和 `detect_agent()` 加上它的名字和环境变量，在 `scripts/review_station.py` 的 `AGENTS` 里加上它，再放一组 `assets/agents/<名>.mp4 / .jpg / -chip.png`。
- 有了新的实测结果，先改上面的表，再改对应那份话里点名的误伤类型。

2026-12-10 的新流程实测由 MiniMax Code 执行，Codex 提交四轮复核意见；Claude、Kimi Code、MiniMax Code 当后台复核者的自动启动没有用真实账号跑过（Claude 的启动参数只按本机 `claude --help` 核对过）。既有横向对照的数据仍对应各自的测试版本。当前设置与已保存说明不匹配时，handoff 按项目当前选择生成复核说明。
