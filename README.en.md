<p align="center"><img src="docs/images/banner.jpg" alt="Four chibi AI characters cleaning a strip of film on a light table" width="100%"></p>

# film-dust-removal

A skill for AI coding agents. Film scans and camera-scanned negatives always carry dust, hairs and scratches. With this skill installed you tell your agent "clean the dust off the scans in this folder", it does the repair work, and you do the final check.

[中文说明](README.md) · [Full manual (Chinese)](使用说明.md) · [Known issues (Chinese)](docs/已知问题.md) · [Download](https://github.com/lixiangguoworenm-star/film-dust-removal/releases/latest)

> The review page and the manual are in Chinese only. The agent-facing instructions (`SKILL.md`) are in Chinese too; agents read them without trouble.

## How it differs from one-click dust removal

- **Originals are never written.** Results are saved as a separate file named `<original name>_除尘精修`.
- **Every change is accounted for.** Each repair can be opened in the review page. Before a result is published, the program compares it with the original pixel by pixel and requires zero change outside the repair areas.
- **You decide.** You inspect before/after at up to 800%, draw a box around anything left over or damaged, and the agent reworks it. Nothing is delivered until you submit "pass".

When the agent cannot tell dust from real detail (glints on water, distant lamps, rust), the rule is to leave it alone and list it for you.

<p align="center"><img src="docs/images/effect.jpg" alt="Before and after crops at 200%" width="820"></p>

## Requirements

- macOS. This is the only platform it has actually been used on. RAW and HEIC decoding use macOS's own decoder.
- An agent that can run commands on your machine (Claude Code, Codex, Antigravity, DeepSeek Harness and others, see below).
- Apple's Command Line Tools, and preferably [uv](https://docs.astral.sh/uv/) (otherwise Python 3.11+; the Python that ships with Apple's tools is 3.9, which is not enough).
- A Python environment for the image work. **Set it up once before first use**: ask the agent to "set up the Python environment as described in the 环境 section of SKILL.md and write its path into local.json in the skill folder". Without that step the skill builds a separate environment inside every project folder (it needs the network each time), and **RAW input will not start at all**: the skill never builds an environment on the fly for RAW.

Input: camera RAW, TIFF, PNG, JPG, WebP, HEIC, BMP; positives or un-inverted negatives (a negative stays a negative, so your own inversion workflow is unchanged).

## Install

Download `film-dust-removal.skill` from [Releases](https://github.com/lixiangguoworenm-star/film-dust-removal/releases/latest) (it is a zip archive: Claude's desktop app installs it on double-click; for other agents rename it to `.zip` and unpack), or clone the repository into your agent's skills folder:

```bash
git clone https://github.com/lixiangguoworenm-star/film-dust-removal.git ~/.claude/skills/film-dust-removal
```

| Agent | Skills folder |
|---|---|
| Claude (desktop app / Claude Code) | `~/.claude/skills/` |
| Codex, MiniMax Code | `~/.agents/skills/` |
| Antigravity (Gemini) | `~/.gemini/config/skills/` |
| DeepSeek Harness | `~/.dsh/skills/` |
| Grok Build (formerly Cursor) | `~/.cursor/skills/` |
| Qoder | `~/.qoder/skills/` |
| Kimi Code | `~/.kimi-code/skills/` |
| ZCode (Zhipu) | `~/.zcode/skills/` |
| Trae | `~/.trae/skills/` |
| anything else | put it anywhere and say: "read `<path>/film-dust-removal/SKILL.md` first and follow it" |

If several agents share one machine, keep one real copy and point the other locations at it with a symbolic link (`ln -s ~/.claude/skills/film-dust-removal ~/.agents/skills/film-dust-removal`). A Finder alias does not work.

## How it works

<p align="center"><img src="docs/images/flow.png" alt="Five steps: give the scans, choose a level, pick who does the work, review and rework, delivery" width="100%"></p>

1. **Give it the scans and one sentence.** A folder or a single file. The agent creates a `除尘项目` (project) folder next to the scans; work files and results go there, and the originals are only ever read.
2. **Choose how thorough it should be.** The agent samples your own images first; the page shows the suspected dust it found, with a 1:1 crop and its reasoning for each sample, and an estimated time for each of the four levels.
3. **Click a character card to start.** Each card stands for one agent. Clicking another agent's card gives you a ready-made prompt to paste there instead. Progress is shown live.
4. **Review.** Before on the left, after on the right. Press `N` to step through the changes, `M` to draw a box around a problem and choose what is wrong (dust left, hair left, soft mark left, poor repair, structure damaged, real detail removed, and so on). Then press **提交给 Agent** (submit). The agent reworks inside your boxes only.
5. **Delivery.** Once everything is submitted as passed, you get the finished files (in `除尘项目/成片/`) and a delivery note that states how many places were repaired, how the result was verified, how many candidates the agent actually looked at and what was left untouched.

<p align="center"><img src="docs/images/ui-compare.jpg" alt="The compare view: a hair in the original on the left, removed on the right" width="820"></p>

### The four levels

| Level | What it treats | Cost |
|---|---|---|
| 1 Conservative | sharp white specks and lines in clean areas only (sky, calm water, flat walls) | very low, 2–3 min for a 100 MP scan |
| 2 Standard | plus dust in textured areas, repaired only when two judging passes agree | medium |
| 3 Thorough | same automatic pass as level 2; the extra work is the review-and-rework loop afterwards: another model reviews each round, and soft white marks, fibres along ropes and wires and edge scratch bands are found and reworked one by one | high |
| 4 Maximum | level 3 plus a magnified check of people and main subjects; you decide the hard cases | highest |

For levels 3 and 4, choose a reviewer (a second agent) in step ② of the page. Without one, the automatic pass is the same as level 2 and only the rework is slightly more sensitive. These two levels have not been run end to end yet. For negatives, start at level 2: level 1 misses more on negatives.

## Which agents have really run it

| Agent | Status |
|---|---|
| Claude (Claude Code / desktop app) | full flow many times; the skill was developed here |
| Antigravity (Gemini) | full flow including rework, from a one-line request |
| DeepSeek Harness | twice: once with DeepSeek's own model, once with Claude Opus 5.5 over the API |
| MiniMax Code | once as the worker, with Codex as the reviewer |
| Codex (GPT) | as the reviewer |
| Qoder, Grok Build, Kimi Code, ZCode, Trae, VS Code Copilot | install paths and prompts prepared, not yet run for real |

## Notes on models, from our tests

No model was both clean and harmless, which is why this skill lets only its fixed scripts change pixels and uses the model for judging and for following the process.

**Without the skill (November 2026).** Six models each wrote their own program for the same four 6x17 colour negative scans (about 155 MP each). A few dozen of each model's largest repairs were then cut into anonymous tiles and judged blind by two Opus reviewers, with a third deciding where they disagreed. The number of tiles differs per model, hence the different denominators.

| Model | Obvious dust cleared | Real content removed (blind audit) | In short |
|---|---|---|---|
| GPT-6.2 Astra (Codex) | 96.1% | 17 of 48 | fast and cheap, best on long scratches and hairs; hurts highlights on water, facades and clouds |
| Gemini 4 Neon | 99.7% | 26 of 48 | cleanest, but damages textured areas (rust, ripples); only fit for open sky |
| Gemini 4 Carbon | 94.5% | 35 of 48 | most damage (window highlights, a bird, sky between treetops) and the slowest |
| Claude Opus 5.5 | 76.8% | 22 of 48 | leaves a lot and still does damage |
| GPT-6.2 Sol | 76.5% | 3 of 27 | most conservative: least damage, most dust left |
| Claude Fable 5.2 (workflow with reviewers, the ancestor of this skill) | 95.6% | 0 of 44 | least damage; most expensive; 16 hairs only half removed |

The Fable row was not a cold start, and the blind reviewers were Opus models, which favours it. Four images, one run each: treat the numbers as indicative.

**With the skill (December 2026).**

- **Claude (Claude Code / desktop app):** the smoothest experience; the page opens next to the chat. Levels 2 and up cost noticeably more usage.
- **Claude Opus 5.5 (inside DeepSeek Harness):** one 60 MP RAW at level 2 in about 50 minutes. It followed the rules, reported honestly what it had not looked at, and found its own way round a refused rework. With many candidates it only looks at the most obvious ones, so read the delivery note.
- **DeepSeek (V4.1-Flash, in DeepSeek Harness):** completed the full flow including rework. Cheap; a good fit for level 1.
- **Gemini (Antigravity):** completed the full flow. Use it with the skill, not on its own: it did the most damage when left to write its own repair code.
- **Codex (GPT):** a good reviewer; double-check what it flags on water, facades and clouds.

For important images, pick two different vendors for the worker and the reviewer. Whoever does the work, the final check is yours.

## Limitations

- Used on macOS only; RAW verified only with Sony A7CR ARW files.
- Level 1 has run many times, level 2 once for real, levels 3 and 4 not yet end to end (their extra checks depend on choosing a reviewer).
- A hair lying across a light/dark edge may only be half removed; larger hair repairs can leave a slightly grain-flat patch visible at boosted contrast.
- If you box only the remaining half of a half-removed hair, the program cannot fix it without touching pixels outside the box, so it abandons the whole rework round for that image, including the other boxes on it. Box the whole hair, including the part that was already removed.
- Disk use: about 3 GB per 60 MP RAW project, more with every rework round.

## Licence

Code and documentation: MIT (see `LICENSE`). The character designs come from the Bilibili creator ZipZipPipe; they remain the property of their original creator and are not covered by MIT (see `NOTICE.md`). The characters are fan-made personifications and are not affiliated with or endorsed by any AI vendor.
