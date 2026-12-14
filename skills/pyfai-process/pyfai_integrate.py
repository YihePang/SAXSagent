#!/usr/bin/env python3
"""
pyFAI 1D 方位角积分脚本 (pyFAI ≥ 2024.10)
使用 .poni 标定文件，将 2D 衍射 .h5 图像积分转换为 1D 散射曲线。

运行环境: 必须在 pyfai conda 环境中执行
    conda activate pyfai

用法: python3 pyfai_integrate.py <sample.h5> \
        --poni calibration.poni \
        --npt 1000 \
        --output sample_integrated.txt \
        --plot-output sample_loglog.png

输出:
  stdout:  JSON 格式的积分结果（供 agent 解析）
  stderr:  人类可读日志
  file:    Q, I, Isigma 三列 tab-separated .txt
  file:    Log-Log 散射曲线 .png（如指定 --plot-output）
"""

import hdf5plugin  # 必须在 h5py 之前导入，注册 HDF5 滤镜
import h5py
import numpy as np
import sys
import os
import json
import argparse
import time


# ============================================================================
# 图像加载
# ============================================================================

def load_h5_image(filepath, data_path='/entry/data/data'):
    """从 HDF5 文件加载 2D 衍射图像"""
    with h5py.File(filepath, 'r') as f:
        if data_path not in f:
            available = _find_datasets(f)
            msg = (f"HDF5 路径 '{data_path}' 不存在。\n"
                   f"文件中可用的 2D dataset:\n" + "\n".join(f"  • {a}" for a in available))
            raise KeyError(msg)

        img = f[data_path][:]

    if img.ndim > 2:
        img = img.squeeze()

    if img.ndim == 3:
        print(f"[pyfai_integrate] 图像为 {img.shape[0]} 帧，取第 1 帧", file=sys.stderr)
        img = img[0]

    if img.ndim != 2:
        raise ValueError(f"无法将图像降至 2D，当前 shape={img.shape}")

    print(f"[pyfai_integrate] 加载图像: shape={img.shape}, dtype={img.dtype}", file=sys.stderr)
    return img.astype(np.float64)


def _find_datasets(f, prefix=''):
    """递归查找 HDF5 文件中的 2D+ dataset 路径"""
    datasets = []
    for key in f:
        path = f"{prefix}/{key}"
        item = f[key]
        if hasattr(item, 'shape') and item.shape is not None:
            if len(item.shape) >= 2 and item.shape[0] > 1 and item.shape[1] > 1:
                datasets.append(f"{path}  (shape={item.shape})")
            else:
                datasets.append(f"{path}  (shape={item.shape})")
        elif hasattr(item, 'keys'):
            datasets.extend(_find_datasets(item, path))
    return datasets


# ============================================================================
# 1D 积分
# ============================================================================

def integrate_image(img, poni_path, npt, mask_path, unit, method, error_model, radial_range, output_path, plot_output_path=None):
    """使用 pyFAI 进行 1D 方位角积分"""

    from pyFAI.integrator.azimuthal import AzimuthalIntegrator
    from pyFAI.io.ponifile import PoniFile

    # ---- 加载 .poni ----
    print(f"[pyfai_integrate] 加载 .poni: {poni_path}", file=sys.stderr)

    pf = PoniFile()
    pf.read_from_file(poni_path)

    ai = AzimuthalIntegrator(
        dist=pf.dist,
        poni1=pf.poni1,
        poni2=pf.poni2,
        rot1=pf.rot1,
        rot2=pf.rot2,
        rot3=pf.rot3,
        detector=pf.detector,
        wavelength=pf.wavelength,
    )

    print(f"[pyfai_integrate] 几何参数: dist={ai.dist:.4f}m, "
          f"λ={ai.wavelength*1e10:.4f}Å, "
          f"poni1={ai.poni1*1e3:.3f}mm, poni2={ai.poni2*1e3:.3f}mm",
          file=sys.stderr)

    # ---- 加载 mask ----
    mask = None
    if mask_path == 'auto':
        try:
            if hasattr(pf.detector, 'mask') and pf.detector.mask is not None:
                mask = pf.detector.mask
            elif hasattr(pf.detector, 'calc_mask'):
                mask = pf.detector.calc_mask()
            if mask is not None and mask.shape != img.shape:
                mask = None
            n_masked = np.sum(mask) if mask is not None else 0
            print(f"[pyfai_integrate] mask: 自动生成 ({n_masked} px)", file=sys.stderr)
        except Exception as e:
            print(f"[pyfai_integrate] ⚠️ auto mask failed: {e}", file=sys.stderr)
    elif mask_path and mask_path != 'none' and os.path.exists(mask_path):
        print(f"[pyfai_integrate] 加载 mask: {mask_path}", file=sys.stderr)
        if mask_path.endswith('.h5') or mask_path.endswith('.hdf5'):
            with h5py.File(mask_path, 'r') as f:
                for key in ['/entry/data/data', '/data/mask', '/mask']:
                    if key in f:
                        mask = f[key][:]
                        break
                if mask is None:
                    mask = _find_and_load_2d(f)
        else:
            import fabio
            mask = fabio.open(mask_path).data

        if mask is not None:
            mask = mask.astype(bool) if mask.dtype == bool else (mask > 0)
            print(f"[pyfai_integrate] Mask: {mask.sum()} 个像素被遮挡 "
                  f"({mask.sum()/mask.size*100:.1f}%)", file=sys.stderr)

    # ---- 构建 radial_range ----
    rr = None
    if radial_range:
        rr = radial_range

    # ---- 执行积分 ----
    print(f"[pyfai_integrate] 积分中... (npt={npt}, method={method}, unit={unit})",
          file=sys.stderr)

    t0 = time.time()

    result = ai.integrate1d(
        img,
        npt,
        unit=unit,
        method=method,
        mask=mask,
        radial_range=rr,
        error_model=error_model,
    )

    if unit.startswith('q'):
        q = result.radial
    elif unit.startswith('2th'):
        tth = result.radial
        q = 4.0 * np.pi * np.sin(tth / 2.0) / ai.wavelength
    elif unit.startswith('r_mm'):
        r_mm = result.radial / 1000.0
        tth = np.arctan(r_mm / ai.dist)
        q = 4.0 * np.pi * np.sin(tth / 2.0) / ai.wavelength
    else:
        q = result.radial

    I = result.intensity
    Isigma = result.sigma

    elapsed = time.time() - t0
    print(f"[pyfai_integrate] 积分完成 ({elapsed:.1f}s)", file=sys.stderr)

    # ---- 过滤无效点 ----
    valid = (
        (q > 0) &
        (I > 0) &
        (Isigma >= 0) &
        np.isfinite(q) &
        np.isfinite(I) &
        np.isfinite(Isigma)
    )
    n_invalid = np.sum(~valid)
    if n_invalid > 0:
        print(f"[pyfai_integrate] 移除 {n_invalid} 个无效数据点", file=sys.stderr)
        q = q[valid]
        I = I[valid]
        Isigma = Isigma[valid]

    # ---- 保存 .txt ----
    os.makedirs(os.path.dirname(output_path) or '.', exist_ok=True)

    header_lines = [
        f"# pyFAI 1D integration",
        f"# poni_file: {os.path.abspath(poni_path)}",
        f"# wavelength: {ai.wavelength*1e10:.4f} A",
        f"# dist: {ai.dist:.4f} m",
        f"# method: {method}",
        f"# npt: {npt}",
        f"# unit: Q (nm^-1)",
        f"#",
        f"Q\tI\tIsigma",
    ]

    with open(output_path, 'w') as f:
        f.write('\n'.join(header_lines) + '\n')
        for j in range(len(q)):
            f.write(f"{q[j]:.6e}\t{I[j]:.6e}\t{Isigma[j]:.6e}\n")

    print(f"[pyfai_integrate] ✅ 已保存: {output_path} ({len(q)} points)", file=sys.stderr)
    print(f"[pyfai_integrate]   Q: {q.min():.4f} ~ {q.max():.4f} nm⁻¹", file=sys.stderr)
    print(f"[pyfai_integrate]   I: {I.min():.2e} ~ {I.max():.2e}", file=sys.stderr)

    # ---- 绘图（可选）----
    plot_file = None
    if plot_output_path:
        sample_name = os.path.splitext(os.path.basename(output_path))[0]
        plot_file = _plot_loglog(q, I, Isigma, sample_name, plot_output_path)

    return {
        'status': 'success',
        'output_file': os.path.abspath(output_path),
        'plot_file': plot_file,
        'stats': {
            'q_min': round(float(q.min()), 6),
            'q_max': round(float(q.max()), 6),
            'n_points': len(q),
            'n_invalid': int(n_invalid),
            'i_min': round(float(I.min()), 4),
            'i_max': round(float(I.max()), 4),
            'method': method,
            'unit': unit,
            'elapsed_s': round(elapsed, 1),
        },
        'geometry': {
            'wavelength_A': round(float(ai.wavelength * 1e10), 4),
            'dist_m': round(float(ai.dist), 4),
            'poni1_mm': round(float(ai.poni1 * 1e3), 3),
            'poni2_mm': round(float(ai.poni2 * 1e3), 3),
        },
    }


def _find_and_load_2d(f):
    """寻找 HDF5 文件中的第一个 2D dataset"""
    for key in f:
        item = f[key]
        if hasattr(item, 'shape'):
            if item.shape and len(item.shape) == 2 and item.shape[0] > 1 and item.shape[1] > 1:
                return item[:]
        elif hasattr(item, 'keys'):
            result = _find_and_load_2d(item)
            if result is not None:
                return result
    return None


# ---- Nature/Science 期刊风格 Log-Log 绘图 ----

def _plot_loglog(q, I, Isigma, sample_name, output_path):
    """绘制 Log-Log 散射曲线 — Nature/Science 期刊风格"""
    try:
        import matplotlib
        matplotlib.use('Agg')
        import matplotlib.pyplot as plt
        import matplotlib.ticker as ticker
    except ImportError:
        print("[pyfai_integrate] ⚠️ matplotlib 不可用，跳过绘图", file=sys.stderr)
        return None

    # ---- 全局样式 ----
    matplotlib.rcParams.update({
        'font.family': 'sans-serif',
        'font.sans-serif': ['Arial', 'Helvetica', 'DejaVu Sans'],
        'font.size': 8,
        'axes.unicode_minus': False,
        'mathtext.fontset': 'dejavusans',
    })

    # Nature 标准单栏宽度 ~89mm, 这里用稍宽一点的双栏
    fig, ax = plt.subplots(figsize=(4.2, 3.2))

    # ---- 绘制数据 ----
    ax.errorbar(q, I, yerr=Isigma, fmt='o', markersize=1.8,
                capsize=0, elinewidth=0.4,
                markerfacecolor='#2166AC', markeredgecolor='none',
                ecolor='#92C5DE', alpha=0.9,
                label=sample_name)

    ax.set_xscale('log')
    ax.set_yscale('log')

    # ---- 坐标轴标签 ----
    ax.set_xlabel(r'$q$ (nm$^{-1}$)', fontsize=9, labelpad=4)
    ax.set_ylabel(r'$I(q)$ (a.u.)', fontsize=9, labelpad=4)

    # ---- 四边脊柱 ----
    for spine in ax.spines.values():
        spine.set_visible(True)
        spine.set_linewidth(0.6)

    # ---- 刻度: 向内 ----
    ax.tick_params(axis='both', which='major', direction='in', length=4,
                   width=0.6, labelsize=8, pad=3, top=False, right=False)
    ax.tick_params(axis='both', which='minor', direction='in', length=2,
                   width=0.4, top=False, right=False)

    # ---- Log-Log 坐标轴刻度: 只显示 10 的幂次 ----
    ax.xaxis.set_major_locator(ticker.LogLocator(base=10.0, numticks=6))
    ax.xaxis.set_minor_locator(
        ticker.LogLocator(base=10.0, subs=np.arange(2, 10) * 0.1, numticks=30))
    ax.xaxis.set_major_formatter(ticker.LogFormatterSciNotation(base=10.0))

    ax.yaxis.set_major_locator(ticker.LogLocator(base=10.0, numticks=6))
    ax.yaxis.set_minor_locator(
        ticker.LogLocator(base=10.0, subs=np.arange(2, 10) * 0.1, numticks=30))
    ax.yaxis.set_major_formatter(ticker.LogFormatterSciNotation(base=10.0))

    # ---- 极淡网格 (仅 majoxr lines, 辅助读数) ----
    ax.grid(True, which='major', linestyle='-', linewidth=0.2,
            color='#CCCCCC', alpha=0.6)
    ax.grid(True, which='minor', linestyle=':', linewidth=0.1,
            color='#E0E0E0', alpha=0.3)

    # ---- 图例 (简洁) ----
    ax.legend(fontsize=7, loc='best', frameon=True,
              fancybox=False, edgecolor='#999999', framealpha=0.9,
              borderpad=0.4, labelspacing=0.2, handlelength=1.2)

    plt.tight_layout(pad=0.8)

    os.makedirs(os.path.dirname(output_path) or '.', exist_ok=True)
    fig.savefig(output_path, dpi=300, bbox_inches='tight', facecolor='white',
                edgecolor='none')
    plt.close(fig)
    print(f"[pyfai_integrate] ✅ 曲线图已保存: {output_path}", file=sys.stderr)

    if sys.platform == 'darwin':
        os.system(f'open "{output_path}"')
        os.system(
            'osascript -e "delay 0.5" '
            '-e "tell application \\"Finder\\" to set sb to bounds of window of desktop" '
            '-e "set sw to item 3 of sb" '
            '-e "set sh to item 4 of sb" '
            '-e "tell application \\"Preview\\" to set bounds of front window to {sw-520, sh-390, sw-20, sh-30}"'
        )

    return os.path.abspath(output_path)


# ============================================================================
# 主入口
# ============================================================================

if __name__ == '__main__':
    parser = argparse.ArgumentParser(
        description='pyFAI 1D 方位角积分 — 2D .h5 图像 → Q, I, Isigma .txt',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
  python3 pyfai_integrate.py sample.h5 --poni calib.poni --npt 1000 -o integrated.txt

  python3 pyfai_integrate.py sample.h5 --poni calib.poni --npt 500 \\
      --mask mask.h5 --radial-range 0.01 3.0 --unit q_A^-1 --method splitpixel

输出格式: Q  I  Isigma (tab-separated, with header comments)
可直接用于 McSAS 粒径分析或 saxs-plot 绘图。
""")

    parser.add_argument('image', help='样品 .h5 文件路径')
    parser.add_argument('--poni', required=True,
                        help='.poni 标定文件路径')
    parser.add_argument('--npt', type=int, default=200,
                        help='积分点数 (默认: 200)')
    parser.add_argument('--output', '-o', default=None,
                        help='输出 .txt 路径 (默认: 与输入同名的 _integrated.txt)')
    parser.add_argument('--plot-output', default=None,
                        help='Log-Log 散射曲线 .png 路径 (默认: 不绘图)')
    parser.add_argument('--mask', default='auto',
                        help='mask 模式: auto (自动模块缝隙), none (无), 或文件路径')
    parser.add_argument('--radial-range', nargs=2, type=float, default=None,
                        metavar=('Q_MIN', 'Q_MAX'),
                        help='Q 范围 (Å⁻¹), 如 --radial-range 0.01 3.0')
    parser.add_argument('--unit', default='q_nm^-1',
                        choices=['q_A^-1', 'q_nm^-1', '2th_rad', '2th_deg', 'r_mm'],
                        help='输出单位 (默认: q_nm^-1)')
    parser.add_argument('--method', default='splitpixel',
                        choices=['splitpixel', 'splitbbox', 'bbox', 'csr', 'nosplit_csr',
                                 'full_csr', 'lut', 'csr_ocl'],
                        help='积分方法 (默认: splitpixel, 最精确)')
    parser.add_argument('--error-model', default='poisson',
                        choices=['poisson', 'azimuthal', 'std'],
                        help='误差估计模型 (默认: poisson)')
    parser.add_argument('--data-path', default='/entry/data/data',
                        help='HDF5 文件中图像数据的路径 (默认: /entry/data/data)')

    args = parser.parse_args()

    t0 = time.time()

    if not os.path.exists(args.image):
        print(f"Error: 图像文件不存在: {args.image}", file=sys.stderr)
        sys.exit(1)

    if not os.path.exists(args.poni):
        print(f"Error: .poni 文件不存在: {args.poni}", file=sys.stderr)
        sys.exit(1)

    sample_name = os.path.splitext(os.path.basename(args.image))[0]
    if args.output is None:
        args.output = f"{sample_name}_integrated.txt"

    try:
        img = load_h5_image(args.image, args.data_path)
    except KeyError as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)
    except Exception as e:
        print(f"Error: 无法读取图像: {e}", file=sys.stderr)
        sys.exit(1)

    result = integrate_image(
        img=img,
        poni_path=args.poni,
        npt=args.npt,
        mask_path=args.mask,
        unit=args.unit,
        method=args.method,
        error_model=args.error_model,
        radial_range=args.radial_range,
        output_path=args.output,
        plot_output_path=args.plot_output,
    )

    result['total_elapsed_s'] = round(time.time() - t0, 1)

    # ---- stdout: JSON ----
    print(json.dumps(result, ensure_ascii=False, indent=2))

    # ---- stderr: 摘要 ----
    print(f"\n[pyfai_integrate] {'='*50}", file=sys.stderr)
    if result['status'] == 'success':
        s = result['stats']
        g = result['geometry']
        print(f"[pyfai_integrate] ✅ 积分完成! ({result['total_elapsed_s']:.1f}s)", file=sys.stderr)
        print(f"[pyfai_integrate]   波长:     {g['wavelength_A']} Å", file=sys.stderr)
        print(f"[pyfai_integrate]   距离:     {g['dist_m']} m", file=sys.stderr)
        print(f"[pyfai_integrate]   Q 范围:   {s['q_min']:.4f} ~ {s['q_max']:.4f} nm⁻¹", file=sys.stderr)
        print(f"[pyfai_integrate]   数据点数: {s['n_points']}", file=sys.stderr)
        print(f"[pyfai_integrate]   输出:     {result['output_file']}", file=sys.stderr)
        if result.get('plot_file'):
            print(f"[pyfai_integrate]   图表:     {result['plot_file']}", file=sys.stderr)
    else:
        print(f"[pyfai_integrate] ❌ 积分失败: {result.get('error', 'unknown')}", file=sys.stderr)
    print(f"[pyfai_integrate] {'='*50}", file=sys.stderr)
