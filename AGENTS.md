# film-dust-removal — instructions for any agent

This folder is a skill for removing dust and scratches from film scans (positive or negative images, including camera RAW). It is not tied to one agent: anything that can run shell commands and show a local web page to the user can use it.

Where agents look for it: Claude `~/.claude/skills/`, Antigravity `~/.gemini/config/skills/` (also `~/.agents/skills/`), DeepSeek Harness `~/.dsh/skills/`, Codex `~/.agents/skills/`, Grok Build (Cursor) `~/.cursor/skills/`, Qoder `~/.qoder/skills/`, ZCode `~/.zcode/skills/`, Kimi Code `~/.kimi-code/skills/`, Trae `~/.trae/skills/`; MiniMax Code, Kimi Code, Qoder, Trae and ZCode also read `~/.agents/skills/`, and VS Code Copilot reads `~/.claude/skills/`. Keep one real copy and symlink the others to it.

1. Read `SKILL.md` (Chinese; the section "最短路径" is the whole workflow, the section "判别标准" is mandatory reading).
2. Drive the job with one script. It needs only Python 3.8+, builds its own environment, and ends every command with a `NEXT:` line telling you what to do. Follow it.

```bash
python3 scripts/dust.py new <folder or image files>   # prints a http://127.0.0.1 address: one page (1 strength, 2 which agent does it, 3 review). Show it to the user
python3 scripts/dust.py sample <project>     # 生成本批候选 1:1 原图与增强裁切
python3 scripts/dust.py sample <project> --file 分级.json  # 执行者看完全部抽样裁切后登记；看不了图时改用 --auto
python3 scripts/dust.py wait <project>       # returns when the user has picked a level and clicked an agent card; HANDED OVER = they picked another agent: stop
python3 scripts/dust.py run <project>
python3 scripts/dust.py review <project>     # the same page becomes the review station: show it again
python3 scripts/dust.py handoff <project>    # 选了复核者时，首轮 review 后由执行者运行
python3 scripts/dust.py wait <project>       # 接收用户提交、自动返工意见，或复核者的中断说明
python3 scripts/dust.py rework <project>     # applies the user's marks, rebuilds, refreshes the page
python3 scripts/dust.py deliver <project>    # refused (exit 2) until the user has SUBMITTED a pass for every image
python3 scripts/dust.py mark <project> <image> X Y W H <category>   # a problem YOU found: rework that box the same way, with the same proof
python3 scripts/dust.py status <project>     # lost? this says where things stand and what is next
```

① 显示每张图的输入格式、正负片判断与依据。没有用户确认不按负片处理：自动判断像负片、或 RAW 时都先请用户确认（① 可一次确认整批），再取样；TIFF、PNG、JPG 等非 RAW 输入没有负片线索或“无法判断”时不拦、直接按正片处理，所以裁掉片边、近中性色的黑白负片要请用户在 ① 改成负片，或用 `new --polarity negative`；已知整批极性可用 `new --polarity negative|positive`。开工后极性不能再改，弄错了只能用原图另建项目；旧版本自动判成负片且已开工的图照旧按负片续跑，但会写明“从未经你确认”。负片原样的暗尘在检测正像中呈亮点。③ 的预览正片只供检查。RAW、JPG 等的解码工作副本留在项目里直到交付，交付 TIFF 的像素与这份线性解码基线核对；`deliver --clean` 会删掉它和其他登记过的工作缓存，之后这个项目不能再返工（`mark`、`rework` 会直接说明，所有输入格式都一样），已出片的图也不能再换档或改成跳过候选（`set-level`、`new 项目 --level`、`skip-candidates` 会在改动任何记录之前拒绝，档位不变）；要再修或换档重做只能用原图另建项目。原格式再压缩时，逐位证明截至编码前。

## 右侧监看、估时和交付命名

首次导入就展示复查页。Claude 桌面预览、提供可见浏览器的 Codex 桌面、反重力 IDE、Grok Build、ZCode 工作台以及「其他」中的 VS Code／TRAE 可按 `references/agent-prompts.md` 使用各自的侧边工具。确认会话提供相应工具时，在首次 `new` 前设 `DUST_PANEL=off`，打开网址后用 `dust.py panel 项目 --off`。每次 `wait` 返回保持原页。失败时撤销环境变量、运行 `dust.py panel 项目 --on`。其他会话由 `new`、`review` 打开同一个项目窗口；没有桌面时沿 NEXT 给链接。

进度来自图像工作进程和命令的逐位校验。出错或超时在状态条中查看，运行 `status` 接续。取样后给用户各档的整批耗时范围、需看处数和扫描信息。片边能支持画幅修正时，在分级 JSON 的 `formats` 中按图片代号写 `name` 与 `reason`。成片标注跟随③的预览，交付时核对说明中列出的最终文件名。

Rules that the script cannot enforce for you:
- 导入后先做 `sample`，预设了档位也一样。按 `references/criteria.md` 对照总览、1:1 原图与增强图，逐候选提交类别、档位、把握度和一句依据。仅能用自动估计时向用户明说。示意里的数字是本图候选估数；抽样判断只更正对应候选。按 NEXT 展示页面，沿用给执行者的一段交代，复核者从首轮成片开始参与。
- Let the user pick the strength level and the agent on the page. Only pass `--level N` to `new` when the user already named a level in words.
- If a command prints HANDED OVER, the user gave the job to another agent on the page: tell them so and stop. Add `--take-over` only when the user tells you to take it back.
- If your commands have a time limit, give the user the address, end your turn, and when they say they submitted, run the same `wait` with `--timeout 5`.
- Never write your own detection or repair code to "catch what was missed": use `dust.py mark`. Free-hand repairs are where every model tested damaged real detail (water, facades, highlights, birds).
- Never write to the originals. Outputs go to `<project>/成片/`.
- 同档返工以保存的本轮基准比较，框外新增或撤销、框外重绘均为 0 才发布。比较算出不为 0 时自动放弃这次返工（还原蒙版、旧成片不动、退出码 4），如实告诉用户并给出 NEXT 里的选择（通常是画大框或改判通过；旧项目画大框也没用，只能改判通过或用原图另建项目），不要重跑同一条命令。
- The user accepts the work in the review page, not you. Do not declare an image done because the script finished.
- After `rework`, look at every `mark*.jpg` it produced (bottom row = contrast x4) before telling the user it is fixed. Say plainly what was not fixed.
- 选了复核者时，用户只需把页面的一段话交给执行者。首轮 `review` 后，执行者按这段话运行 `handoff`。复查站确认保存后，提示使用简短的交接命令。离线或保存尚未成功时，同一段话的分隔线下附有复核全文，执行者将其存为文件，运行提示里带 `--file` 的命令。
- `handoff` 尝试启动所选复核者。若输出要求转贴，执行者将 `项目/复核/交给复核者.md` 的路径和复核者名字告诉用户。执行者用 `wait` 接收提交，按 `NEXT:` 返工。如果手动复核中断，按 `status` 的轮次、最后活动时间和恢复命令接回。若复核进程退出且仍有待办，查看 `status`，按 NEXT 做：原因不明时可 `handoff <项目> --relaunch` 或请用户转贴；拒权（没开始复核就被拒，或被拒的正是复核必需的操作）只给转贴、不重启；没登录、参数不被接受、找不到命令、启动 30 秒内就退出，先请用户转贴，修好原因后才可重启一次，同类原因再失败就不要再重启。后台复核者还在运行却 2 小时没有进展时，`status`/`wait` 会提示可能卡住，按 NEXT 用 `--relaunch` 或转贴；同一次卡住 `wait` 只提示一次，再跑会继续等。Claude、Kimi Code、MiniMax Code 的后台复核没有用真实账号跑过。
- 复核者用 `audit` 看本轮检查图，用 `suggest --file 意见.json` 交意见及复验结论。每轮看完写 `"done": true`，接着运行 `audit`，直到 `ALL ACCEPTED`。中途中断时在 `项目/复核/交回执行者.md` 写明轮次、原因和下一步。复核会话按交代设置 `DUST_ROLE=reviewer` 与本家的 `DUST_AGENT`。详见 SKILL.md 的“执行者 + 复核者”。
- The page's per-agent hand-over texts are explained in `references/agent-prompts.md`. If the agent cannot be detected from the environment, set `DUST_AGENT` to YOUR OWN family: `claude|codex|gemini|deepseek|qwen|grok|minimax|kimi|zhipu` (Qoder, Grok Build/Cursor, MiniMax Code, Kimi Code, ZCode; any other agent: `DUST_AGENT=other`), as the page's prompts say. If you are not the executor (or reviewer) the user chose on the page, stop and ask the user; never borrow another agent's name.
- Reply to the user in their language. The review page is in Chinese.
