---
name: pyfai-process
description: |
  使用 pyFAI 进行几何标定和 1D 方位角积分。
  当用户提到"几何标定"、"pyFAI"、"pyfai"、"积分"、"方位角积分"、"一维转换"、"detector calibration"、"poni"时触发。
allowed-tools: Read, Bash, Write
---

# pyFAI 几何标定规则

## 交互规范

1. **步骤开头说明**：每个步骤开始时，用中文交代这一步在做什么。
2. **用户操作提示**：需要用户确认或选择时，用清晰的中文提示。

---

## 步骤 1：选择标样文件并生成 .poni

### 1.0 什么是几何标定

在开始之前，先向用户解释几何标定的概念和目的：

```
「📐 什么是几何标定？

  X 射线散射实验用 2D 探测器记录散射图案。要把图像上的像素位置
  转换成有物理意义的散射矢量 Q（Å⁻¹），必须知道探测器相对于
  样品的精确几何关系 — 这就是几何标定。

  具体来说，pyFAI 通过分析标样的散射环（已知 d-spacing），
  自动拟合出 6 个几何参数：
    • 样品-探测器距离
    • Beam center（X, Y）
    • 探测器倾斜角（rot1, rot2, rot3）
  
  拟合结果保存为 .poni 文件，后续做 1D 积分时直接复用。

  现在我们需要从这批实验数据中选择标样文件来做标定。
  标样一般是单独测量的标准样品：
    🔵 小角散射（SAXS）→ 一般用 AgBh
    🔴 广角散射（WAXS）→ 一般用 LaB6」
```

### 1.1 列出可用文件

用 `ls data/` 列出 `.h5` 文件，以表格展示：

```
| # | 文件名 | 大小 |
|---|--------|------|
| 1 | xxx.h5 | ... |
| 2 | yyy.h5 | ... |
```

用中文提示：

```
「请选择这批实验中的标样文件：

  🔵 小角（SAXS）→ 一般用 AgBh
  🔴 广角（WAXS）→ 一般用 LaB6
  
  输入数字编号：」
```

### 1.2 确认标定参数

用户选择文件后，按以下三步引导用户确认参数：

**第一步：告诉用户需要指定哪些参数**

```
「几何标定需要知道以下实验参数：

  🔹 能量 / 波长   — 二选一，另一个自动换算（E·λ = 12.398 keV·Å）
  🔹 标样材料       — 决定了用来拟合的散射峰 d-spacing（小角散射一般是AgBh，广角散射一般是LaB6）
  🔹 探测器型号     — 决定了像素尺寸等探测器几何信息」
```

**第二步：展示预设选项**

```
「以下是常见线站的默认参数组合：

| # | 线站/设备 | 能量 | 波长 | 标样 | 探测器 |
|---|----------|------|------|------|--------|
| 1 | HEPS 粉光小角散射线站 | 12 keV | 1.0332 Å | AgBh | eiger2 4m |
| 2 | 上海小角散射线站 | 10 keV | 1.2398 Å | AgBh | pilatus4 1m |
| 3 | 普通散射光机 | 8 keV | 1.5498 Å | AgBh | pilatus 2m |」
```

**第三步：询问用户选择方式**

```
「你是自己设定参数，还是选择一个预设？

  — 回复预设编号（1/2/3）
  — 或直接输入参数，如 `energy=12 calibrant=AgBh detector=eiger24m`」
```

**用户选择预设后**：根据预设编号自动填充参数，并确认：

| 预设 | 能量 | 波长 | 标样 | 探测器（pyFAI 名） |
|------|------|------|------|---------------------|
| 1 | 12 keV | 1.0332 Å | AgBh | `eiger24m` |
| 2 | 10 keV | 1.2398 Å | AgBh | `pilatus41m` |
| 3 | 8 keV | 1.5498 Å | LaB6 | `pilatus2m` |

```
「已选择预设 1 — HEPS 粉光小角散射线站：

  🔹 能量: 12 keV  →  波长: 1.0332 Å
  🔹 标样: AgBh
  🔹 探测器: eiger2 4M

  确认无误回复「开始标定」，或指定修改如 `energy=10`。」
```

### 1.3 创建运行目录

参数确认后，立即创建工作目录：

```bash
TIMESTAMP=$(date +"%Y%m%d_%H%M%S")
RUN_DIR="results/calibration_{TIMESTAMP}"
mkdir -p "${RUN_DIR}"
```

### 1.4 交互式选点标定

**说明**：弹出带像素网格的散射图像，用户交互式点击选点，脚本自动识别环并精修几何参数。

第一步：打开交互窗口

```bash
conda activate pyfai && python3 skills/pyfai-process/pyfai_calib_interactive.py \
  "{calibrant_image_absolute_path}" \
  --wavelength {wavelength} \
  --calibrant {calibrant} \
  --detector {detector} \
  --output "{run_dir}/calibration.poni" \
  --data-path "/entry/data/data" \
  --mask auto
```

第二步：指导用户操作

```
「📷 散射图像已打开（带白色像素网格，每 200px 标注）。

  请按以下步骤操作：
  
  1️⃣  点击 Beam Center（直接光束位置）— 1 次
  2️⃣  在第 1 个可见散射环上点击 ~5 个点（沿环分散）
  3️⃣  在第 2 个可见散射环上点击 ~5 个点
  4️⃣  按 Enter 结束选点

  ⚠️ 至少选 2 个环，每个环至少 3 个点。」
```

第三步：用户完成选点后，脚本自动：

1. **分组** — 按像素半径把点聚类到不同环
2. **匹配** — 全局搜索每个环对应哪个标样环（AgBh/LaB6），确保环间距一致
3. **精修** — `GeometryRefinement.refine2()` 拟合 6 个几何参数
4. **保存** — 输出 `.poni` + 带绿环叠加的验证图 `calibration_rings.png`

第四步：展示结果，确认保存

标定完成后，验证图自动打开。向用户展示结果并确认：

```
「✅ 几何标定完成！绿环验证图已打开。

| 指标 | 值 |
|------|-----|
| 匹配环数 | {n_rings} 个 |
| 拟合 χ² | {chi2} |
| 样品-探测器距离 | {dist} m |
| Beam Center | ({poni1}, {poni2}) mm |

.poni 将保存至：{run_dir}/calibration.poni

确认保存？回复「保存」写入 .poni，回复「重来」重新选点。」
```

> 如果绿环与散射环不重合 → 回复「重来」重新标定。
> 
> .poni 文件内容：Dist、Poni1、Poni2、Rot1、Rot2、Rot3、Wavelength、Detector、PixelSize。

如果用户确认保存，脚本已将 .poni 写入运行目录。

---

## 步骤 2：1D 方位角积分

**说明**：使用步骤 1 生成的 `.poni`，对样品和背景图像分别做方位角积分，得到 1D 散射曲线。

### 2.1 积分样品

```bash
conda activate pyfai && python3 skills/pyfai-process/pyfai_integrate.py \
  "{sample_image_absolute_path}" \
  --poni "{run_dir}/calibration.poni" \
  --npt 200 \
  --mask auto \
  --output "{run_dir}/sample_integrated.txt" \
  --plot-output "{run_dir}/images/sample_loglog.png"
```

### 2.2 积分背景

```bash
conda activate pyfai && python3 skills/pyfai-process/pyfai_integrate.py \
  "{background_image_absolute_path}" \
  --poni "{run_dir}/calibration.poni" \
  --npt 200 \
  --mask auto \
  --output "{run_dir}/background_integrated.txt" \
  --plot-output "{run_dir}/images/background_loglog.png"
```

> **⚠️ 背景和样品必须使用同一个 `.poni`**（同一实验配置）。

---

## 步骤 3：背景扣除

**说明**：从样品信号中扣除背景（溶剂/空曝/空池）散射。

```
I_corrected = I_sample - k × I_background
σ_corrected = sqrt(σ_sample² + (k × σ_background)²)
```

### 3.1 执行扣除

**k 默认为 1，无需询问用户。** 直接对所有样品执行扣除：

```bash
conda activate pyfai && python3 skills/pyfai-process/pyfai_subtract_bkg.py \
  "{run_dir}/sample_integrated.txt" \
  "{run_dir}/background_integrated.txt" \
  --scale 1 \
  --output "{run_dir}/corrected.txt" \
  --plot-output "{run_dir}/images/corrected_comparison.png"
```

> **k 自动调整规则**：扣除后若高 Q 区出现 >1% 负值，自动迭代缩小 k（每次 ×0.9）直到负值可忽略。**仅在 k 被调整时告知用户**，否则无需提及。
>
> 输出三线对比图：蓝色=样品、黑灰=背景、红色=扣除后。

### 3.2 展示结果

```
「✅ 背景扣除完成！

| 指标 | 值 |
|------|-----|
| 缩放因子 k | {k}（{"⚠️ 已自动调整" if auto_scaled else "默认"}）|
| q 范围 | {q_min:.4f} ~ {q_max:.4f} nm⁻¹ |
| I_sample 中位数 | {i_sample_median:.2e} |
| I_bkg 中位数 | {i_bkg_median:.2e} |
| I_corr 中位数 | {i_corr_median:.2e} |

扣除后文件：{run_dir}/corrected.txt」
```

> 仅当 `auto_scaled` 为 true 时，追加一句说明：
> `「⚠️ 扣除后出现负值，k 已自动从 {scale_initial} 调整为 {scale}。」`
> 其余情况不需要额外说明 k。

### 3.3 绘制扣除后散射曲线

**扣除完成后，必须对每个 corrected.txt 调用 `plot_saxs.py` 显示最终曲线：**

```bash
conda activate mcsas && python3 skills/saxs-plot/plot_saxs.py \
  "{run_dir}/corrected_{name}.txt" \
  "{run_dir}/images/"
```

> 每条曲线单独生成一张图，方便用户检查扣除效果。不要跳过此步骤。

### 3.4 建议数据预处理

扣除完成后，向用户说明：

```
「扣除后的数据可直接用于后续分析。但在进入 McSAS 粒径拟合之前，
建议对散射曲线做一次 **数据预处理**：

  🔹 离散点剔除 — 去掉探测器漏光导致的异常尖峰
  🔹 范围截取   — 去掉 beam stop 残余噪声（低 q）和 WAXS 衍射峰（高 q）

  预处理后的数据更干净，McSAS 拟合会更准确、更稳定。

  是否进行预处理？」
```

> 用户回复「是」/「预处理」/「y」→ 触发 `saxs-preprocess` skill。
> 用户回复「否」/「跳过」/「n」→ 流程结束，提示用户可随时做粒径分析。

---

## 步骤 4：数据预处理

> **触发条件**：用户在步骤 3.4 中选择「是」。
> **执行方式**：调用 `saxs-preprocess` skill（详见 `skills/saxs-preprocess/SKILL.md`）。

### 4.1 执行预处理

对每个 `corrected_*.txt` 调用预处理脚本：

```bash
conda activate mcsas && python3 skills/saxs-preprocess/preprocess_saxs.py \
  "{run_dir}/corrected_{name}.txt" \
  --output "{run_dir}/preprocessed_{name}.txt" \
  --plot-output "{run_dir}/images/preprocessed_{name}_comparison.png"
```

### 4.2 展示结果 + 绘制最终曲线

预处理完成后，用表格汇总每个文件的处理统计，并用 `plot_saxs.py` 绘制每条最终曲线：

```bash
conda activate mcsas && python3 skills/saxs-plot/plot_saxs.py \
  "{run_dir}/preprocessed_{name}.txt" \
  "{run_dir}/images/"
```

```
「✅ 预处理完成！

| 样品 | 原始 | 离群 | 谷底Q | 终点Q | 最终 | q范围 |
|------|------|------|-------|-------|------|-------|
| 3698 | 198 | 6 (3%) | 2.96 | 2.93 | 71 | 0.14~2.93 |
| 3699 | 198 | 7 (4%) | 2.92 | 2.89 | 70 | 0.14~2.89 |
| 3700 | 198 | 59 (30%) | 2.89 | 2.85 | 52 | 0.14~2.85 |」
```

### 4.3 询问是否进入粒径分析

```
「预处理完成！是否继续做 **McSAS 粒径分析**？

  — 回复「做粒径分析」→ 将预处理数据拷贝到 data/ 并触发 mcsas-analysis
  — 回复「结束」→ 流程结束，数据已保存在 {run_dir}/ 」
```

> 用户选择粒径分析时：
> 1. 将每个 `preprocessed_{name}.txt` 拷贝到 `data/` 目录
> 2. 触发 `mcsas-analysis` skill

---

## 目录结构

```
results/{sample_name}_{YYYYMMDD_HHMMSS}/
├── calibration.poni              # 几何标定结果
├── calibration_rings.png         # 标定环验证图
├── sample_{name}_integrated.txt  # 样品 1D 积分
├── background_integrated.txt     # 背景 1D 积分
├── corrected_{name}.txt          # 背景扣除后
├── preprocessed_{name}.txt       # 预处理后（离散点剔除 + 范围截取）
└── images/
    ├── sample_{name}_loglog.png
    ├── background_loglog.png
    ├── corrected_{name}_loglog.png
    ├── corrected_{name}_comparison.png
    └── preprocessed_{name}_comparison.png
```

## 关键规则

- **环境**：所有 pyFAI 命令必须在 `pyfai` conda 环境下执行，先 `conda activate pyfai`
- **绝对路径**：图像文件**必须传绝对路径**
- **HDF5 路径**：默认读取 `/entry/data/data`，可用 `--data-path` 覆盖
- **HDF5 滤镜**：`.h5` 文件需要 `import hdf5plugin` 在 `h5py` 之前（脚本已内置）
- **标样选择**：小角用 AgBh，广角用 LaB6 / CeO₂
- **同一 .poni**：积分时样品和背景必须使用同一个 `.poni`（同一实验配置）
- **Q 单位**：积分输出默认 **nm⁻¹**（`--unit q_nm^-1`），所有绘图和数据标注统一使用 nm⁻¹
- **Q 截取**：背景扣除后截取 Q ≥ 0.1 nm⁻¹，去掉 beam stop 附近的低 Q 噪声
- **k 自动调整**：扣除后高 Q 区负值 >1% → 自动迭代缩 k（×0.9/次）
- **背景扣除**：`I_corrected = I_sample - k × I_bkg`，k 默认为 1
