# 复核协议（执行者 ↔ 复核员）

复核员可以是任何模型或人，只要能看图。它只出报告，不改像素。执行者和复核员最好不是同一个模型。

导入时的 `sample` 属于执行者。它用于用户选档，执行者判断的抽样数和全图检测出的候选总数分别记录。复核员从首轮成片后的 `audit` 开始；纹理区正式修补仍按 `candidate-review.md` 裁决。

## 复核员要做的（每轮）

1. 读执行者这一轮的说明。
2. 对每张图，用原图和当前成片对照：
   - **全幅残留搜查**：按网格逐块 1:1 看，平滑区加看增强视图，找还在的白点、白线、柔和白痕。
   - **修补质量抽查**：看执行者改过的地方（两图逐像素比较即可定位），找接缝、色带、发平、偏亮偏暗、结构断裂或改向。
   - **误伤检查**：被去掉的东西里有没有真实细节。
   - 回看上一轮自己出的框。
3. 逐像素确认改动只发生在应改的地方（带外/遮罩外与上一版一致）。
4. 每张给结论，写报告。

判别标准用 `criteria.md`。用户已裁决的类别按说明里写的判，不再列为误伤。暗色痕迹等"待用户答复"的事项不计入返修。

## 报告格式

`外审/第N轮/<复核员名>.json`：

```json
{
  "round": 7,
  "images": [
    {"image": "F", "verdict": "fix"},
    {"image": "H", "verdict": "pass"}
  ],
  "findings": [
    {"image": "F", "x": 512, "y": 9528, "w": 205, "h": 68,
     "type": "damage", "confidence": "high",
     "note": "重填后斜向浅色叶带变成近竖向色带；(645,9575) 亮度由 123 降到 40"}
  ]
}
```

- `image`：批次里约定的图片代号。坐标是全幅像素坐标，框为左上角 + 宽高。
- `type`：`leftover`（残留）或 `damage`（误伤、修坏）。
- `confidence`：`high` / `medium` / `low`。低把握的也报，执行者自己再判。
- `note`：一句依据，尽量带可核对的量（坐标、亮度值、方向）。

同目录再写一份给人看的 `.md`：每张的结论、框的清单、一句总评。最后回执行者一句话：几张通过、几张返修、共几个框。

## 执行者每轮交给复核员的说明

```markdown
# 第 N 轮复核说明

上一轮的 X 个框已处理，Y 张已重建并替换成片（未动的：……）。每张都校验过：遮罩外像素与上一版一致。

## 用户的裁决（请按此判，不再列为误伤）
- ……

## 这一轮改了什么
1. ……（做法 + 涉及的位置 + 遮罩文件）

## 我自己看到的遗留
- ……（坐标 + 现象）

## 请你做的
- 对这 Y 张做全幅残留搜查和修补质量抽查；回看上一轮的框；重点看……
- 结果写到 外审/第N轮/……
- 仍等用户答复、不计入返修的：……
```

## 循环规则

- 只把上一轮"返修"的图送下一轮；已通过的图不再动，也不再送（除非后面又改了它）。
- 执行者如实报告：没修的框要写明为什么没修（例如"是水面高光的一部分"、"太淡，取不出稳定遮罩"）。
- 复核员和执行者意见不一致、又不是用户裁决过的类别 → 做 1:1 对比图交用户。
- 某处连续两轮被退 → 换补法，不要只调参数。
- 全部通过后，执行者向用户汇报时要分清三件事：复核员的结论、执行者自己实际看过多少处、哪些范围没有人看过。

## 用 dust.py 当复核者（页面上选的"复核者"）

页面 ② 选定复核者后，执行者在首轮 `review` 后运行 `handoff`，把 `项目/复核/交给复核者.md` 交给指定的复核会话。收到这份说明后，每条命令使用说明中的 `DUST_AGENT` 和 `DUST_ROLE=reviewer`。

```bash
python3 scripts/dust.py audit <项目> [--timeout 秒]     # 等到有东西可查，生成检查图，开一轮复核，打印要看什么和怎么交
python3 scripts/dust.py suggest <项目> --file 意见.json  # 交意见和复验结论；"done": true 收尾这一轮
python3 scripts/dust.py suggest <项目> 图 X Y W H 类型 [--confidence high|medium|low] [--note 依据]   # 或一条一条交
python3 scripts/dust.py suggest <项目> --recheck R1-2 fixed|not_fixed|worse [--note ...]
python3 scripts/dust.py suggest <项目> --done [--summary 一句话]
```

意见文件：

```json
{"findings": [{"image": "测试片_沙滩A", "x": 2180, "y": 1296, "w": 30, "h": 30, "category": "leftover_dust", "confidence": "high", "note": "中性白点，边缘 1 px"}],
 "rechecks": [{"id": "R1-2", "verdict": "not_fixed", "note": "上端还在"}],
 "verdicts": {"测试片_沙滩A": "fix"}, "summary": "A 两处", "done": true}
```

- `image` 用图名或代号；坐标是全图像素，检查图上的刻度就是全图坐标。`category` 必填（缺了按 `type` 推：leftover → `leftover_dust`，damage → `false_removal`）。
- 每条意见得到一个编号（`R轮-序号`）。用户在页面上逐条采纳或不采纳；自动模式下复核者收尾时自动采纳（低把握的除外），并替用户提交给执行者，最多连续 3 轮。
- 返工后 `audit` 会列出要复验的意见和它们的返工前后对比图。`not_fixed` → 新意见（下次自动检测放宽一次，再不行交给执行者手工处理），`worse` → 新意见"退回上一轮"。
- 用户拒绝过的同一处、或已经报过还没处理完的同一处，再报会被跳过。
- 每轮提交后继续运行 `audit`。执行者的 `wait` 会接收已提交的返工意见，复核者的 `audit` 会列出返工后的复验图。用户最终提交全部通过、执行者完成交付后，`audit` 返回 `ALL ACCEPTED`。
- 中途必须退出时，在 `项目/复核/交回执行者.md` 记下轮次、已提交的意见编号、未完成事项及原因。执行者可用 `status` 或 `wait` 看到交回信息；确认旧进程已退出后，按 `NEXT:` 重启或请用户手动转贴，继续当前项目的复核。

## 复查站提交的反馈

`scripts/review_station.py` 的用户点"提交给 Agent"后写出 `<复查站>/feedback/submit_round<N>.json`：

```json
{"reviewer": "user", "round": 1, "submitted_at": "2026-12-08 22:28:13",
 "strength": {"n": 3, "name": "彻底"},
 "images": [{"image": "A", "verdict": "fix", "strength": 4}, {"image": "B", "verdict": "pass", "strength": 3}],
 "findings": [{"image": "A", "x": 0, "y": 300, "w": 40, "h": 40, "type": "damage",
               "category": "bad_repair", "category_name": "修补效果不满意", "confidence": "high", "note": "补丁比周围亮"}],
 "not_reviewed": ["C"], "all_passed": false}
```

顶层 `strength` 是整批默认档位；每张图的 `strength` 是它实际用的档位（用户单独调过就不同于默认）。`findings` 的字段含义同下一节。`not_reviewed` 是用户还没看的图，既不算通过也不返工。`all_passed` 为真才算这一批验收完。实时状态在 `feedback/state.json`（只读它，不要改；要重置某张图就重新 `add`）。

## 人工复查页导出的清单

`scripts/review_ui.py` 生成的页面导出的 `返工清单_<图片>.json` 与上面的报告同构，另多两个字段：

- `category`：`leftover_dust` / `leftover_line` / `leftover_soft`（残留的三种）、`bad_repair`（修补效果不满意）、`broken_structure`（结构被修坏）、`false_removal`（误伤，请恢复）、`revert_prev`（这一处上一轮更好，请退回）、`other`。
- `category_name`：对应的中文名。`type` 仍是 `leftover` 或 `damage`，`confidence` 固定为 `high`。

处理方式：`leftover_*` → 在该框内重取遮罩再修（柔和白痕用低频重建）；`bad_repair` → 换补法，不要只放大遮罩；`broken_structure` → 沿线补法或撤销；`revert_prev` → 把这一块退回到上一轮返工之前的状态（`rework.py` 每轮留有快照）；`false_removal` → 撤销，恢复原像素，并把这类东西记入"不得动"清单，后面的图同样对待。处理完把每个框的结果（修了 / 撤销了 / 没动及原因）写回给用户，并重新生成复查页让他看同一位置。
