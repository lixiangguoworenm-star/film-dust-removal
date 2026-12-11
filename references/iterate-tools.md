# `scripts/iterate/` 返修循环工具

项目命令自动设置极性。直接调用低层检测工具时，每次处理一张图，从该图的 `project.json` 记录取 `polarity` 和 `base`，分别设为 `NF_POLARITY` 和 JSON 数组 `NF_BASE`。使用该图原极性的 16 位工作像素。负片的检测及 QA 增强先去片基再取反，修补仍在原极性上进行。

这些脚本来自一次 20 张 6x17 批次的实际返修（7 轮复核后全部通过）。路径已改成环境变量，但**没有在全新项目里从头重跑验证过**；目录约定比较死，换项目时先用一张图走通，再跑整批。个别脚本里的中文文件夹名（`成片/`、`成片_精修/`、`原图/`）是约定的一部分。

## 环境变量与目录约定

```
DUST_ROOT=/path/批次根目录       # 下有 原图/  成片/  成片_精修/
DUST_WORK=$DUST_ROOT/工作目录    # 下有 map.txt、wk_A/ wk_B/ ...、外审/、qa/
DUST_PY=/path/venv/bin/python
```

- `原图/<名>.tif`：最初的扫描。`成片/<名>_除尘.tiff`：第一遍除尘的结果，也是返修循环里的"参照图"（遮罩外必须与它逐像素一致）。`成片_精修/<名>_除尘精修.tiff`：交付文件，每次重建后被替换。
- `map.txt`：每行 `字母 成片文件名`，例如 `A 扫描-001_除尘.tiff`。脚本里一律用字母指代图片。
- `wk_<字母>/`：`final.npy`（这一阶段的底图）、`v4.npy`（当前结果）、`gate_full.npy`（有效天空区）、各种遮罩。
  - `loc_<标签>.npy`：局部遮罩，值 1 = 天空类补法，2 = 通用补法。每轮一个标签。
  - `dir_mask.npy` + `dir_angle.json`：沿线修补。`lf_mask.npy`（+ 可选 `lf_scratch.npy`）：低频重建。`restore.npy`：撤销。

如果是从 `scripts/run_img.sh` + `finalize.py` 的结果接着做返修：把那一版的结果存成 `wk_<字母>/final.npy`，把它当作 `成片/` 里的参照图即可。

## 常用命令

```bash
# 看复核员的框：参照 | 当前 | 改动图
$DUST_PY -I tri.py 外审/第N轮/复核员.json qa/rN/tri 4 0 1 2 3        # GAIN=4 可加大对比

# 残留 → 取局部遮罩（只出遮罩和预览）
LM_WR=0.3 $DUST_PY -I locmask.py 外审/第N轮/复核员.json qa/rN/loc rNa 0 1 2
$DUST_PY -I boxmask.py rNa qa/rN/box.jpg  F,512,9528,205,68
BM_SRC=final $DUST_PY -I boxmask.py rNa qa/rN/box.jpg  O,10576,6330,60,60,1,1   # 重取已修位置

# 重建一张：遮罩 → 修补 → 沿线 → 低频 → 补丁自检 → 出片并校验 → 替换交付文件
zsh run_v5.sh F          # 成功时打印 "F OK: ... outside new masks 0 ... outside all masks 0"

# 看结果：参照 | 上一版交付 | 当前，放大
$DUST_PY -I zoom.py qa/rN/z.jpg F,612,9560,60,4

# 对外对比图：原始扫描 vs 交付，全幅 + 修补最密处的 100% 局部
$DUST_PY -I compare_web.py
```

一次只建一张（16 GB 内存下同时建两张会崩）。大图一张要几分钟，放后台跑。

## 各脚本一句话

| 脚本 | 作用 |
|---|---|
| `scan4.py` `build4.py` `cls4.py` `feat5.py` `make_sheets5.py` | 全幅残留扫描、成分分类（周围纯颗粒的自动修，其余出候选图） |
| `mask4.py` | 汇总所有遮罩（含 `loc_*`、`restore`）成 `mask4_sky/smo/gen.npy` |
| `apply4.py` | 按遮罩修补，写 `v4.npy` |
| `dirfill.py` `lffill.py` | 沿线修补、低频重建（含 scratch 模式） |
| `qa_patch.py` | 补丁偏离自检；`flag=togen` / `flag=drop` 把偏离大的改补法或撤销 |
| `finalize_v4.py` | 校验改动只在遮罩内，写 TIFF 并逐位核对 |
| `run_v4.sh` `run_v5.sh` | 串起以上步骤 |
| `locmask.py` `boxmask.py` `extra_mask.py` `trace.py` | 取遮罩（按复核框、按手工框、按规格文件、沿亮线追踪） |
| `tri.py` `zoom.py` `fview.py` `crop.py` `preview.py` | 各种对照视图 |
| `compare_web.py` | 对外传播用的修前修后对比图 |
