#!/usr/bin/env python3
"""
SAXS 数据预处理：离散点剔除 + 范围截取

用法:
    conda activate mcsas
    python3 preprocess_saxs.py corrected.txt --output preprocessed.txt

算法:
    1. 离散点剔除 — 中值滤波 + MAD 检测，去掉明显偏离趋势的噪点
    2. 范围截取 — 起点 = 最高强度点；终点 = 衍射峰出现之前（高q区自动检峰）
"""

import numpy as np
import sys
import os
import json
import argparse


# ============================================================================
# 数据加载
# ============================================================================

def load_saxs_data(filepath):
    """加载 Q, I, Isigma 三列数据（跳过 # 注释行）"""
    q, i, sigma = [], [], []
    with open(filepath, 'r') as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith('#'):
                continue
            parts = line.split('\t')
            if len(parts) < 2:
                continue
            try:
                q.append(float(parts[0]))
                i.append(float(parts[1]))
                s = float(parts[2]) if len(parts) >= 3 else 0.0
                sigma.append(s)
            except ValueError:
                continue
    return np.array(q), np.array(i), np.array(sigma)


def save_saxs_data(filepath, q, I, sigma):
    """保存为 pyFAI 兼容格式"""
    os.makedirs(os.path.dirname(filepath) or '.', exist_ok=True)
    with open(filepath, 'w') as f:
        f.write("# SAXS preprocessed data\n")
        f.write("# columns: q (nm^-1)\tI\tIsigma\n")
        f.write("# q\tI\tIsigma\n")
        for j in range(len(q)):
            f.write(f"{q[j]:.6e}\t{I[j]:.6e}\t{sigma[j]:.6e}\n")


# ============================================================================
# 步骤 1 — 离散点剔除
# ============================================================================

def remove_outliers(q, I, sigma, window=21, up_threshold=0.15, max_iterations=3):
    """
    迭代剔除显著高于散射曲线下降趋势线的离散点（仅正偏差）。

    自适应选择趋势线估计方法：
    - 干净数据（离群 < 20%）：中值滤波（精确）
    - 噪声数据（离群 ≥ 20%）：20 分位数底线（抗尖峰污染）

    算法:
      1. 首轮用中值滤波 → 若离群率 ≥ 20% 则后续轮切到百分位底线
      2. 每轮剔除 > 趋势 + up_threshold 的正偏差点
      3. 重新计算趋势，重复直到收敛

    Parameters
    ----------
    window : int
        滤波窗口
    up_threshold : float
        向上偏离阈值（log10 单位）
    max_iterations : int
        最大迭代轮数
    """
    from scipy.ndimage import median_filter

    n_total_removed = 0
    q_clean, I_clean, sigma_clean = q.copy(), I.copy(), sigma.copy()

    for iteration in range(max_iterations):
        if len(I_clean) < 10:
            break

        logI = np.log10(np.maximum(I_clean, 1e-30))

        # 迭代中值滤波 — 每轮去掉极端尖峰后，下轮趋势线自动更干净
        logI_baseline = median_filter(logI, size=window, mode='nearest')
        pos_residual = logI - logI_baseline

        is_outlier = pos_residual > up_threshold
        is_outlier[0] = False
        is_outlier[-1] = False

        n_new = np.sum(is_outlier)
        if n_new == 0:
            break

        n_total_removed += n_new
        q_clean = q_clean[~is_outlier]
        I_clean = I_clean[~is_outlier]
        sigma_clean = sigma_clean[~is_outlier]

    return (q_clean, I_clean, sigma_clean,
            None, int(n_total_removed),
            np.zeros(len(q_clean)),
            up_threshold)


# ============================================================================
# 步骤 2a — 起点截取（最高强度点）
# ============================================================================

def find_start_cut(q, I, search_fraction=0.10):
    """
    在数据开头一小段中找到强度最高点作为起始位置。

    SAXS 曲线扣除背底后，散射峰位于 beam stop 刚过的低 q 区域。
    只需扫描前 search_fraction（默认 10%）的数据，找到 argmax。
    该点之前的点视为 beam stop 残余噪声，直接截掉。
    """
    n = len(I)
    # 只在开头一小段搜索
    search_end = max(3, int(n * search_fraction))
    imax = int(np.argmax(I[:search_end]))
    return imax, float(q[imax])


# ============================================================================
# 步骤 2b — 终点截取（衍射峰检测）
# ============================================================================

def find_end_cut(q, I, smooth_window=7, min_rise=5.0):
    """
    在高 q 区域找到衍射峰的谷底，在此截断。

    用绝对涨幅而非涨辐比 — 衍射峰 I 从 ~80→~400（涨 ~320），
    噪声谷底 I 从 ~48→~50（涨 ~2），绝对涨幅天然区分两者。

    算法:
      1. 最小值滤波截平尖峰（>10× 局部地板的值截掉）
      2. 中值平滑，在 q > q[1/4] 区域找所有局部极小值
      3. 对每个谷底计算绝对涨幅 = max(I_after) - I_valley
      4. 取绝对涨幅最大的谷底 → 衍射峰起点
      5. 若最大涨幅 < min_rise → 无衍射峰

    Parameters
    ----------
    smooth_window : int
        I 平滑窗口
    min_rise : float
        最小绝对涨幅（强度单位），默认 5.0
    """
    from scipy.ndimage import median_filter

    n = len(q)
    # 抗尖峰预处理：用最小值滤波找局部"地板"，
    # 把高出地板 10× 的值截掉。这样窄尖峰被压平，宽衍射峰保留。
    from scipy.ndimage import minimum_filter
    floor_window = max(smooth_window, 21)
    I_floor = minimum_filter(I, size=floor_window, mode='nearest')
    I_clipped = np.minimum(I, I_floor * 10.0)

    # 在截平后的数据上做中值平滑
    I_sm = median_filter(I_clipped, size=smooth_window, mode='nearest')

    # 从数据 1/4 处开始搜索（衍射峰可能在中高 q 区域的任何位置，
    # 不仅仅是最末尾。1/4 处确保已越过 Guinier 区和主要的 power-law 衰减）
    search_start = max(3, n // 4)

    # 找所有局部极小值（谷底），记录后续局部涨幅
    # 只看谷底后面 20 个点内的涨幅，避免远处末尾噪点的干扰
    # 涨辐比本身足以区分衍射峰(2-5×)和噪声(1.0-1.1×)，无需额外过滤
    local_window = 20
    valleys = []
    for i in range(search_start + 1, n - 2):
        if I_sm[i] < I_sm[i-1] and I_sm[i] <= I_sm[i+1]:
            I_valley = I_sm[i]
            after_end = min(i + local_window, n)
            I_after_max = np.max(I_sm[i:after_end])
            # 用绝对涨幅而非涨辐比：
            # 衍射峰 I 从 ~80 涨到 ~400（涨幅 ~320）
            # 噪声谷底 I 从 ~48 涨到 ~50（涨幅 ~2）
            # 比值会因谷底深浅失真（48→50 比值可能更大），绝对涨幅不会
            absolute_rise = I_after_max - I_valley
            valleys.append((i, absolute_rise, I_valley, I_after_max))

    if not valleys:
        return n - 1, float(q[-1]), False, None

    # 取绝对涨幅最大的谷底
    best = max(valleys, key=lambda v: v[1])
    best_idx, best_rise = best[0], best[1]

    if best_rise < min_rise:
        return n - 1, float(q[-1]), False, None

    # 截取到谷底之前
    cut_idx = best_idx - 1
    peak_q = q[best_idx]
    q_end = q[cut_idx]
    return int(cut_idx), float(q_end), True, float(peak_q)


# ============================================================================
# 主处理
# ============================================================================

def preprocess(filepath, output_path, plot_output=None,
               outlier_window=21, up_threshold=0.15,
               peak_smooth_window=9,
               start_from_max=True):
    """
    SAXS 数据预处理主流程

    Returns
    -------
    result : dict 包含处理统计信息
    """
    # ---- 加载 ----
    q, I, sigma = load_saxs_data(filepath)
    n_original = len(q)
    print(f"[preprocess] 加载数据: {n_original} pts, "
          f"q = {q.min():.4f} ~ {q.max():.4f} nm⁻¹", file=sys.stderr)

    # ---- 步骤 1: 起点截取（先于离散点剔除，保护散射峰）----
    start_idx = 0
    q_start = q[0]
    n_before_start = 0
    if start_from_max:
        q_orig, I_orig = q.copy(), I.copy()  # 保留原始用于绘图
        start_idx, q_start = find_start_cut(q, I)
        n_before_start = start_idx
        q = q[start_idx:]
        I = I[start_idx:]
        sigma = sigma[start_idx:]
        if n_before_start > 0:
            print(f"[preprocess] 步骤 1: 起点截取 → q_start = {q_start:.4f} nm⁻¹ "
                  f"(去除前 {n_before_start} 个点)", file=sys.stderr)
    else:
        print(f"[preprocess] 步骤 1: 保留全部起点 (q_min = {q[0]:.4f} nm⁻¹)",
              file=sys.stderr)
        q_orig, I_orig = q.copy(), I.copy()

    # ---- 步骤 2: 终点检测（在离群剔除之前，用宽平滑找谷底）----
    # 宽平滑抹平窄尖峰，只保留衍射峰这种宽缓结构
    end_idx, q_end, found_peak, peak_q = find_end_cut(
        q, I, smooth_window=peak_smooth_window)

    if found_peak:
        print(f"[preprocess] 步骤 2: 检测到衍射峰 @ q ≈ {peak_q:.4f} nm⁻¹, "
              f"截取终点 → q_end = {q_end:.4f} nm⁻¹", file=sys.stderr)
    else:
        print(f"[preprocess] 步骤 2: 未检测到衍射峰，保留全部高 q 数据",
              file=sys.stderr)

    # ---- 步骤 3: 离散点剔除 + 终点截断 ----
    # 先剔除离群点，再按步骤 2 找到的谷底位置截断
    q, I, sigma, outlier_mask, n_removed, residuals, threshold = remove_outliers(
        q, I, sigma, window=outlier_window, up_threshold=up_threshold)

    if n_removed > 0:
        print(f"[preprocess] 步骤 3: 剔除 {n_removed} 个离散点 "
              f"(阈值=趋势 +{threshold:.2f} log10)", file=sys.stderr)
    else:
        print(f"[preprocess] 步骤 3: 未检测到离散点", file=sys.stderr)

    n_after_outlier = len(q)

    # ---- 按步骤 2 检测到的谷底位置截断 ----
    if found_peak:
        # 在剔除离群点后的数据上重新定位谷底对应的索引
        # 用 q 值匹配（离群剔除不改变 q 顺序，但会改变索引）
        cut_mask = q <= q_end
        q = q[cut_mask]
        I = I[cut_mask]
        sigma = sigma[cut_mask]

    n_final = len(q)

    # ---- 保存 ----
    save_saxs_data(output_path, q, I, sigma)
    print(f"[preprocess] ✅ 已保存: {output_path} ({n_final} pts)", file=sys.stderr)
    print(f"[preprocess]    q: {q.min():.4f} ~ {q.max():.4f} nm⁻¹", file=sys.stderr)
    print(f"[preprocess]    n_original={n_original} → n_outlier_removed={n_removed} "
          f"→ n_after_range={n_final}", file=sys.stderr)

    # ---- 绘图（可选）----
    plot_file = None
    if plot_output:
        plot_file = _plot_preprocess_comparison(
            filepath, output_path, n_removed, found_peak, q_start, q_end, plot_output)

    return {
        'status': 'success',
        'output_file': os.path.abspath(output_path),
        'plot_file': plot_file,
        'stats': {
            'n_original': n_original,
            'n_outlier_removed': n_removed,
            'n_after_outlier': n_after_outlier,
            'q_start': round(float(q_start), 6),
            'q_end': round(float(q_end), 6),
            'q_min': round(float(q.min()), 6),
            'q_max': round(float(q.max()), 6),
            'n_final': n_final,
            'found_peak': found_peak,
            'peak_q': round(float(peak_q), 6) if peak_q else None,
        },
    }


# ============================================================================
# 绘图
# ============================================================================

def _plot_preprocess_comparison(original_path, preprocessed_path,
                                n_removed, found_peak, q_start, q_end,
                                output_path):
    """绘制预处理前后对比图"""
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt

    q_orig, I_orig, _ = load_saxs_data(original_path)
    q_proc, I_proc, _ = load_saxs_data(preprocessed_path)

    fig, ax = plt.subplots(figsize=(5, 3.5))

    # 原始数据（浅灰）
    ax.loglog(q_orig, I_orig, 'o', markersize=1.2, color='#BBBBBB',
              alpha=0.6, label=f'Original ({len(q_orig)} pts)')

    # 预处理后（蓝）
    ax.loglog(q_proc, I_proc, 'o', markersize=1.5, color='#2166AC',
              alpha=0.85, label=f'Preprocessed ({len(q_proc)} pts)')

    # 标注截取线
    if q_start > q_orig.min():
        ax.axvline(q_start, color='#D73027', linestyle='--', linewidth=0.8,
                   alpha=0.7, label=f'Start cut: {q_start:.3f}')
    if found_peak and q_end < q_orig.max():
        ax.axvline(q_end, color='#D73027', linestyle='--', linewidth=0.8,
                   alpha=0.7, label=f'Peak cut: {q_end:.3f}')

    ax.set_xlabel(r'$q$ (nm$^{-1}$)', fontsize=10)
    ax.set_ylabel(r'$I(q)$ (a.u.)', fontsize=10)
    ax.legend(fontsize=7, loc='best')
    ax.set_title(f'SAXS Preprocessing — {n_removed} outliers removed')
    plt.tight_layout()

    os.makedirs(os.path.dirname(output_path) or '.', exist_ok=True)
    fig.savefig(output_path, dpi=150, bbox_inches='tight')
    plt.close(fig)

    if sys.platform == 'darwin':
        os.system(f'open "{output_path}"')

    return os.path.abspath(output_path)


# ============================================================================
# CLI
# ============================================================================

if __name__ == '__main__':
    parser = argparse.ArgumentParser(
        description='SAXS 数据预处理: 离散点剔除 + 范围截取',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
  python3 preprocess_saxs.py corrected.txt -o preprocessed.txt
  python3 preprocess_saxs.py corrected.txt -o preprocessed.txt --plot comparison.png
        """)

    parser.add_argument('input', help='输入 corrected.txt (Q I Isigma 三列)')
    parser.add_argument('--output', '-o', required=True, help='输出文件路径')
    parser.add_argument('--plot-output', default=None, help='对比图 .png 路径')
    parser.add_argument('--outlier-window', type=int, default=11,
                        help='中值滤波窗口大小 (默认: 11)')
    parser.add_argument('--up-threshold', type=float, default=0.15,
                        help='向上偏离阈值，log10 单位 (默认: 0.15)')
    parser.add_argument('--peak-smooth-window', type=int, default=9,
                        help='检峰平滑窗口 (默认: 9)')
    parser.add_argument('--no-start-from-max', action='store_true',
                        help='不做起点截取')

    args = parser.parse_args()

    if not os.path.exists(args.input):
        print(f"Error: 文件不存在: {args.input}", file=sys.stderr)
        sys.exit(1)

    result = preprocess(
        filepath=args.input,
        output_path=args.output,
        plot_output=args.plot_output,
        outlier_window=args.outlier_window,
        up_threshold=args.up_threshold,
        peak_smooth_window=args.peak_smooth_window,
        start_from_max=not args.no_start_from_max,
    )

    print(json.dumps(result, ensure_ascii=False, indent=2))
