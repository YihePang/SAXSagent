#!/usr/bin/env python3
"""
SAXS 背景扣除脚本
从样品积分曲线中扣除背景（溶剂/空曝）散射。

用法:
    python3 pyfai_subtract_bkg.py sample.txt bkg.txt --scale 1.0 -o corrected.txt

参数:
    --scale k : 背景缩放因子。k = (T_sample/T_bkg) × (t_sample/t_bkg)
                通常 k≈1（相同曝光/透射率）
"""

import numpy as np
import sys, os, json, argparse, time
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt


def load_integrated(filepath):
    """加载 pyFAI 积分输出的 Q, I, Isigma .txt"""
    # 跳过以 # 开头的注释行
    q, i, sigma = [], [], []
    with open(filepath, 'r') as f:
        for line in f:
            if line.startswith('#') or line.strip() == '' or line.startswith('Q'):
                continue
            parts = line.strip().split('\t')
            if len(parts) < 3:
                continue
            try:
                q.append(float(parts[0]))
                i.append(float(parts[1]))
                sigma.append(float(parts[2]))
            except ValueError:
                continue
    return np.array(q), np.array(i), np.array(sigma)


def subtract_background(sample_file, bkg_file, scale, output_path, plot_output,
                        sample_label, bkg_label, q_min=0.1, auto_scale=True):
    """核心背景扣除逻辑 + 自动 k 调整 + Q 截取"""

    # ---- 加载 ----
    print(f"[bkg_sub] 加载样品: {sample_file}", file=sys.stderr)
    q_s, I_s, sigma_s = load_integrated(sample_file)
    print(f"[bkg_sub]   样品: {len(q_s)} pts, Q={q_s.min():.4f}~{q_s.max():.4f}", file=sys.stderr)

    print(f"[bkg_sub] 加载背景: {bkg_file}", file=sys.stderr)
    q_b, I_b, sigma_b = load_integrated(bkg_file)
    print(f"[bkg_sub]   背景: {len(q_b)} pts, Q={q_b.min():.4f}~{q_b.max():.4f}", file=sys.stderr)

    # ---- 插值到同一 Q 网格 ----
    if not np.array_equal(q_s, q_b):
        print(f"[bkg_sub]   插值背景到样品 Q 网格...", file=sys.stderr)
        I_b = np.interp(q_s, q_b, I_b)
        sigma_b = np.interp(q_s, q_b, sigma_b)

    # ---- 自动调整 k（如果扣除后出现负值）----
    k = scale
    if auto_scale:
        I_corr_test = I_s - k * I_b
        # 只在高 Q 区检查（低 Q 区 beam stop 附近噪声大）
        q_high = q_s > np.median(q_s)
        n_neg = np.sum(I_corr_test[q_high] < 0)
        n_total = len(I_corr_test[q_high])

        if n_neg > n_total * 0.01:  # >1% 负值 → 需要缩 k
            print(f"[bkg_sub]   k={k:.3f} → {n_neg} 个负值点, 自动缩小 k...", file=sys.stderr)
            # 迭代缩 k 直到负值 < 1%
            for _ in range(50):
                k *= 0.9
                I_corr_test = I_s - k * I_b
                n_neg = np.sum(I_corr_test[q_high] < 0)
                if n_neg <= n_total * 0.01:
                    break
            print(f"[bkg_sub]   调整后 k={k:.4f} ({n_neg} 个负值点)", file=sys.stderr)

    # ---- 扣除 ----
    I_corr = I_s - k * I_b
    sigma_corr = np.sqrt(sigma_s**2 + (k * sigma_b)**2)

    # ---- Q 截取（默认 Q ≥ 0.1 nm⁻¹）----
    mask_q = q_s >= q_min
    n_trimmed = np.sum(~mask_q)
    if n_trimmed > 0:
        print(f"[bkg_sub]   Q 截取: 移除 Q < {q_min} nm⁻¹ 的 {n_trimmed} 个点", file=sys.stderr)
    # 先对所有数组做 Q 截取
    q_all = q_s[mask_q] if n_trimmed > 0 else q_s
    I_corr_all = I_corr[mask_q] if n_trimmed > 0 else I_corr
    sigma_corr_all = sigma_corr[mask_q] if n_trimmed > 0 else sigma_corr
    I_s_all = I_s[mask_q] if n_trimmed > 0 else I_s
    sigma_s_all = sigma_s[mask_q] if n_trimmed > 0 else sigma_s
    I_b_all = I_b[mask_q] if n_trimmed > 0 else I_b
    sigma_b_all = sigma_b[mask_q] if n_trimmed > 0 else sigma_b

    q_out = q_all
    I_corr = I_corr_all; sigma_corr = sigma_corr_all
    I_s_plot = I_s_all; sigma_s_plot = sigma_s_all
    I_b_plot = I_b_all; sigma_b_plot = sigma_b_all

    # ---- 保存 ----
    os.makedirs(os.path.dirname(output_path) or '.', exist_ok=True)
    with open(output_path, 'w') as f:
        f.write(f"# Background subtracted\n")
        f.write(f"# sample: {os.path.basename(sample_file)}\n")
        f.write(f"# background: {os.path.basename(bkg_file)}\n")
        f.write(f"# scale: {k}\n")
        f.write(f"# q_min: {q_min} nm^-1\n")
        f.write(f"# Q (nm^-1)\tI\tIsigma\n")
        for j in range(len(q_out)):
            f.write(f"{q_out[j]:.6e}\t{I_corr[j]:.6e}\t{sigma_corr[j]:.6e}\n")

    print(f"[bkg_sub] ✅ 已保存: {output_path} ({len(q_out)} pts)", file=sys.stderr)
    print(f"[bkg_sub]   Q: {q_out.min():.4f} ~ {q_out.max():.4f} nm⁻¹", file=sys.stderr)
    print(f"[bkg_sub]   I_corr: {I_corr.min():.2e} ~ {I_corr.max():.2e}", file=sys.stderr)
    print(f"[bkg_sub]   k = {k:.4f}", file=sys.stderr)

    # ---- 绘图 ----
    plot_file = None
    if plot_output:
        plot_file = _plot_comparison(q_out, I_s_plot, sigma_s_plot,
                                     I_b_plot, sigma_b_plot,
                                     I_corr, sigma_corr,
                                     sample_label, bkg_label, k, plot_output)

    return {
        'status': 'success',
        'output_file': os.path.abspath(output_path),
        'plot_file': plot_file,
        'stats': {
            'q_min': round(float(q_out.min()), 6),
            'q_max': round(float(q_out.max()), 6),
            'n_points': len(q_out),
            'n_trimmed': int(n_trimmed),
            'i_sample_median': round(float(np.median(I_s_plot)), 4),
            'i_bkg_median': round(float(np.median(I_b_plot)), 4),
            'i_corr_median': round(float(np.median(I_corr)), 4),
            'scale': round(k, 4),
            'scale_initial': scale,
            'auto_scaled': k != scale,
        },
    }


def _plot_comparison(q, I_s, s_s, I_b, s_b, I_c, s_c,
                     sample_label, bkg_label, scale, output_path):
    """三线对比图：样品、背景、扣除后 — Nature/Science 期刊风格"""
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    import matplotlib.ticker as ticker

    matplotlib.rcParams.update({
        'font.family': 'sans-serif',
        'font.sans-serif': ['Arial', 'Helvetica', 'DejaVu Sans'],
        'font.size': 8,
        'axes.unicode_minus': False,
        'mathtext.fontset': 'dejavusans',
    })

    fig, ax = plt.subplots(figsize=(4.2, 3.2))

    # ---- 三线数据: 样品(蓝) / 背底(黑灰) / 扣除后(红) ----
    ax.errorbar(q, I_s, yerr=s_s, fmt='o', markersize=1.2, capsize=0,
                elinewidth=0.3, markerfacecolor='#2166AC', markeredgecolor='none',
                ecolor='#92C5DE', alpha=0.6, label=f'{sample_label} (sample)')
    ax.errorbar(q, I_b, yerr=s_b, fmt='o', markersize=1.2, capsize=0,
                elinewidth=0.3, markerfacecolor='#555555', markeredgecolor='none',
                ecolor='#BBBBBB', alpha=0.6,
                label=f'{bkg_label} (bkg $\\times${scale:.2f})')
    ax.errorbar(q, I_c, yerr=s_c, fmt='o', markersize=1.2, capsize=0,
                elinewidth=0.3, markerfacecolor='#D73027', markeredgecolor='none',
                ecolor='#FC8D59', alpha=0.85, label='Corrected')

    ax.set_xscale('log')
    ax.set_yscale('log')

    # ---- 坐标轴 ----
    ax.set_xlabel(r'$q$ (nm$^{-1}$)', fontsize=9, labelpad=4)
    ax.set_ylabel(r'$I(q)$ (a.u.)', fontsize=9, labelpad=4)

    # ---- 四边脊柱 ----
    for spine in ax.spines.values():
        spine.set_visible(True)
        spine.set_linewidth(0.6)

    # ---- 刻度 ----
    ax.tick_params(axis='both', which='major', direction='in', length=4,
                   width=0.6, labelsize=8, pad=3, top=False, right=False)
    ax.tick_params(axis='both', which='minor', direction='in', length=2,
                   width=0.4, top=False, right=False)

    # ---- Log 刻度 ----
    ax.xaxis.set_major_locator(ticker.LogLocator(base=10.0, numticks=6))
    ax.xaxis.set_minor_locator(
        ticker.LogLocator(base=10.0, subs=np.arange(2, 10) * 0.1, numticks=30))
    ax.xaxis.set_major_formatter(ticker.LogFormatterSciNotation(base=10.0))
    ax.yaxis.set_major_locator(ticker.LogLocator(base=10.0, numticks=6))
    ax.yaxis.set_minor_locator(
        ticker.LogLocator(base=10.0, subs=np.arange(2, 10) * 0.1, numticks=30))
    ax.yaxis.set_major_formatter(ticker.LogFormatterSciNotation(base=10.0))

    # ---- 网格 ----
    ax.grid(True, which='major', linestyle='-', linewidth=0.2,
            color='#CCCCCC', alpha=0.6)
    ax.grid(True, which='minor', linestyle=':', linewidth=0.1,
            color='#E0E0E0', alpha=0.3)

    # ---- 图例 ----
    ax.legend(fontsize=6.5, loc='best', frameon=True,
              fancybox=False, edgecolor='#999999', framealpha=0.9,
              borderpad=0.4, labelspacing=0.2, handlelength=1.0)

    plt.tight_layout(pad=0.8)

    os.makedirs(os.path.dirname(output_path) or '.', exist_ok=True)
    fig.savefig(output_path, dpi=300, bbox_inches='tight', facecolor='white',
                edgecolor='none')
    plt.close(fig)
    print(f"[bkg_sub] 📷 对比图已保存: {output_path}", file=sys.stderr)
    if sys.platform == 'darwin':
        os.system(f'open "{output_path}"')
    return os.path.abspath(output_path)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='SAXS 背景扣除')
    parser.add_argument('sample', help='样品积分 .txt')
    parser.add_argument('background', help='背景积分 .txt')
    parser.add_argument('--scale', '-k', type=float, default=1.0,
                        help='背景缩放因子 (默认: 1.0)')
    parser.add_argument('--output', '-o', default=None,
                        help='输出文件路径')
    parser.add_argument('--plot-output', default=None,
                        help='对比图 .png 路径')
    parser.add_argument('--sample-label', default='Sample',
                        help='样品图例标签')
    parser.add_argument('--bkg-label', default='Background',
                        help='背景图例标签')
    parser.add_argument('--q-min', type=float, default=0.1,
                        help='Q 截取下限 (nm⁻¹), 默认 0.1')
    parser.add_argument('--no-auto-scale', action='store_true',
                        help='禁用 k 自动调整，使用用户指定的 k 值')

    args = parser.parse_args()

    if not os.path.exists(args.sample):
        print(f"Error: 样品文件不存在: {args.sample}", file=sys.stderr)
        sys.exit(1)
    if not os.path.exists(args.background):
        print(f"Error: 背景文件不存在: {args.background}", file=sys.stderr)
        sys.exit(1)

    if args.output is None:
        base = os.path.splitext(os.path.basename(args.sample))[0]
        args.output = f"{base}_corrected.txt"

    result = subtract_background(
        sample_file=args.sample,
        bkg_file=args.background,
        scale=args.scale,
        output_path=args.output,
        plot_output=args.plot_output,
        sample_label=args.sample_label,
        bkg_label=args.bkg_label,
        q_min=args.q_min,
        auto_scale=not args.no_auto_scale,
    )

    print(json.dumps(result, ensure_ascii=False, indent=2))
