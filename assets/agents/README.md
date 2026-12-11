# 界面角色素材

复查站（开始页 / 列表页）的背景和右上角的角色头像。人物形象来自 B 站 UP 主 ZipZipPipe；这里的图和动画按这些形象制作（部分借助 AI 绘图和视频模型生成），只用于这个技能的界面。

形象版权归原作者 ZipZipPipe，不在仓库的 MIT 许可范围内：可以随这个技能原样分发，其他用途请先联系原作者。这些形象和各家 AI 公司没有关系。

| id | 角色 | 文件 |
|---|---|---|
| claude | Claude | `claude.mp4`（5 秒循环）、`claude.jpg`（睁眼静帧，动画关闭或系统要求减少动态时用）、`claude-chip.png`（头像） |
| codex | Codex · GPT | `codex.*` |
| gemini | 反重力 · Gemini | `gemini.*` |
| deepseek | DeepSeek | `deepseek.*` |
| qwen | Qoder · 通义 | `qwen.*` |
| grok | Grok Build（原 Cursor） | `grok.*` |
| minimax | MiniMax Code | `minimax.*` |
| kimi | Kimi Code | `kimi.*` |
| zhipu | ZCode · 智谱 | `zhipu.*` |
| other | 其他 Agent（带问号的影子少女） | `other.*` |

- 视频是 1280×720、H.264、无声，约 5 秒循环；首末帧与睁眼静帧相同，循环无跳变。
- 由 `review_station.py` 在 `/agents/<文件名>` 提供（支持按字节范围读取，Safari 才能播放视频）。
- 对比页（`review-viewer.html`）只跟随角色的强调色，**不放背景**，以免影响看颜色。
