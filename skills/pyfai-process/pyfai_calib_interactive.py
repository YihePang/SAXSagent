#!/usr/bin/env python3
"""
pyFAI 交互式几何标定
一键选点：点 beam → 点环 → Enter → 自动分组识别 → 精修 → .poni

用法:
    conda activate pyfai
    python3 pyfai_calib_interactive.py calibrant.h5 --calibrant AgBh --detector eiger24m
"""

import hdf5plugin, h5py, numpy as np, sys, os, json, argparse, time
from pyFAI.detectors import detector_factory
from pyFAI.calibrant import CALIBRANT_FACTORY
from pyFAI.geometryRefinement import GeometryRefinement
from scipy.ndimage import binary_dilation


def main():
    parser = argparse.ArgumentParser(description='pyFAI Interactive Calibration')
    parser.add_argument('image', help='calibrant .h5 file')
    parser.add_argument('--wavelength', '-w', type=float, required=True)
    parser.add_argument('--calibrant', '-c', default='AgBh')
    parser.add_argument('--detector', '-d', default='eiger24m')
    parser.add_argument('--output', '-o', default='calibration.poni')
    parser.add_argument('--data-path', default='/entry/data/data')
    parser.add_argument('--mask', default='auto')
    args = parser.parse_args()

    wavelength_m = args.wavelength * 1e-10

    # ---- Load image ----
    with h5py.File(args.image, 'r') as f:
        img = f[args.data_path][:]
    img = img.squeeze()
    if img.ndim == 3:
        img = img[0]
    img = img.astype(np.float64)
    print(f"Image: {img.shape}")

    # ---- Detector & mask ----
    detector = detector_factory(args.detector)
    pix1, pix2 = detector.pixel1, detector.pixel2
    print(f"Detector: {args.detector}, pixel=({pix1*1e6:.0f}, {pix2*1e6:.0f})um")

    mask = None
    if args.mask == 'auto':
        try:
            if hasattr(detector, 'mask') and detector.mask is not None:
                mask = detector.mask
            elif hasattr(detector, 'calc_mask'):
                mask = detector.calc_mask()
            if mask is not None and mask.shape != img.shape:
                mask = None
        except Exception:
            pass

    # ---- Calibrant ----
    cal = CALIBRANT_FACTORY(args.calibrant)
    cal.wavelength = wavelength_m
    ring_2th = np.array(cal.get_2th())
    ring_d = wavelength_m / (2.0 * np.sin(ring_2th / 2.0)) * 1e10
    print(f"Calibrant: {args.calibrant}, {len(ring_2th)} rings")

    # ---- Display image with grid ----
    import matplotlib
    matplotlib.use('TkAgg')
    import matplotlib.pyplot as plt
    from matplotlib.colors import LogNorm

    img_display = img.copy()
    if mask is not None and np.any(mask):
        img_display[binary_dilation(mask, iterations=2)] = 0

    fig, ax = plt.subplots(figsize=(10, 10))
    vmin = max(1, np.percentile(img[img > 0], 1)) if np.any(img > 0) else 1
    vmax = np.percentile(img[img > 0], 99.9) if np.any(img > 0) else img.max()
    ax.imshow(img_display, cmap='viridis', norm=LogNorm(vmin=vmin, vmax=vmax),
              origin='lower')

    # Grid
    GRID = 200
    for x in range(0, img.shape[1], GRID):
        ax.axvline(x, color='white', alpha=0.25, linewidth=0.5)
        ax.text(x + 3, 8, str(x), color='white', fontsize=6, alpha=0.7)
    for y in range(0, img.shape[0], GRID):
        ax.axhline(y, color='white', alpha=0.25, linewidth=0.5)
        ax.text(5, y + 3, str(y), color='white', fontsize=6, alpha=0.7)

    ax.set_xlim(0, img.shape[1])
    ax.set_ylim(0, img.shape[0])
    ax.set_xlabel('X (pixels)')
    ax.set_ylabel('Y (pixels)')
    ax.set_title('1. Click BEAM CENTER (1 pt)  2. Click points on 2+ rings (~5 pts each)  3. Press ENTER')

    # ---- Pick a CJK-capable font ----
    from matplotlib.font_manager import findfont, FontProperties
    CJK_CANDIDATES = ['PingFang SC', 'Heiti SC', 'STHeiti', 'Songti SC', 'Arial Unicode MS',
                      'Noto Sans CJK SC', 'WenQuanYi Zen Hei', 'SimHei']
    instr_font = 'sans-serif'
    for fname in CJK_CANDIDATES:
        try:
            fp = FontProperties(family=fname)
            found = findfont(fp, fallback_to_default=False)
            if found and found != findfont(FontProperties(), fallback_to_default=False):
                instr_font = fname
                break
        except Exception:
            continue

    # ---- Instruction popup window (bilingual) ----
    fig_instr, ax_instr = plt.subplots(figsize=(7, 5))
    ax_instr.set_xlim(0, 1)
    ax_instr.set_ylim(0, 1)
    ax_instr.axis('off')

    instructions = (
        "交互式几何标定  |  Interactive Calibration\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
        "第一步  点击 Beam Center  |  Click the beam center\n"
        "       直接光束位置，1 次点击  |  1 click only\n\n"
        "第二步  在散射环上选点  |  Pick points on rings\n"
        "       每个可见环 ~5 个点，均匀分散  |  ~5 pts per ring\n"
        "       至少 2 个环  |  At least 2 rings\n\n"
        "第三步  按 Enter 结束  |  Press Enter to finish\n"
        "       脚本自动分组 + 匹配 + 精修\n"
        "       Auto-group → match → refine\n\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        "提示：在主图像窗口操作，本窗口仅供参考\n"
        "       Operate on the main image window"
    )
    ax_instr.text(0.5, 0.5, instructions, transform=ax_instr.transAxes,
                  fontsize=11, verticalalignment='center', horizontalalignment='center',
                  fontfamily=instr_font,
                  bbox=dict(boxstyle='round,pad=0.8', facecolor='lightyellow',
                            edgecolor='gray', alpha=0.95))
    fig_instr.canvas.manager.set_window_title('操作说明 / Instructions')
    fig_instr.tight_layout()

    plt.tight_layout()
    plt.show(block=False)
    fig_instr.show()
    plt.pause(0.5)

    # ---- Instructions (terminal) ----
    print("\n" + "=" * 60)
    print("  1. Click the BEAM CENTER first (1 click)")
    print("  2. Click ~5 points on each visible ring (at least 2 rings)")
    print("  3. Press ENTER when done")
    print("=" * 60)

    # ---- Collect points (on the main image figure) ----
    plt.figure(fig.number)  # ensure main figure is active for ginput
    plt.rcParams['lines.markersize'] = 12
    plt.rcParams['lines.markeredgewidth'] = 2
    all_pts = plt.ginput(n=-1, timeout=0, show_clicks=True, mouse_stop=2)
    plt.close(fig)
    plt.close(fig_instr)

    if len(all_pts) < 1 + 5:  # beam + at least 5 ring points
        print(f"ERROR: Need at least beam center + 5 ring points, got {len(all_pts)}")
        plt.close(fig_instr)
        sys.exit(1)

    # First point = beam center
    beam_x, beam_y = all_pts[0]
    ring_pts = all_pts[1:]  # all remaining points are ring points
    print(f"\nBeam center: ({beam_x:.1f}, {beam_y:.1f}) px")
    print(f"Ring points: {len(ring_pts)} total")

    # ---- Auto-group ring points by radius ----
    radii = [np.sqrt((x - beam_x)**2 + (y - beam_y)**2) for x, y in ring_pts]
    radii = np.array(radii)

    # Cluster by radius (simple: sort and split at large gaps)
    order = np.argsort(radii)
    sorted_radii = radii[order]
    sorted_pts = [ring_pts[i] for i in order]

    # Find gaps between consecutive sorted radii
    gaps = np.diff(sorted_radii)
    # Split at gaps > 15% of the mean radius
    split_threshold = np.mean(sorted_radii) * 0.15
    split_indices = [0] + list(np.where(gaps > split_threshold)[0] + 1) + [len(sorted_pts)]

    ring_groups = []
    for i in range(len(split_indices) - 1):
        start, end = split_indices[i], split_indices[i + 1]
        if end - start >= 3:  # at least 3 points to form a ring
            ring_groups.append(sorted_pts[start:end])

    print(f"Auto-grouped into {len(ring_groups)} rings:")
    for i, g in enumerate(ring_groups):
        r_vals = [np.sqrt((x - beam_x)**2 + (y - beam_y)**2) for x, y in g]
        print(f"  Ring {i}: {len(g)} pts, radius {np.mean(r_vals):.0f} +/- {np.std(r_vals):.0f} px")

    if len(ring_groups) < 2:
        print(f"ERROR: Need at least 2 rings, got {len(ring_groups)}")
        plt.close(fig_instr)
        sys.exit(1)

    # ---- Match rings globally ----
    # 思路: 尝试每个标样环作为最内层检测环的候选, 算 dist,
    #       然后检查其他检测环是否也匹配对应位置的标样环
    pixel_size_avg = (pix1 + pix2) / 2.0
    detected_radii = np.array([np.mean([np.sqrt((x - beam_x)**2 + (y - beam_y)**2)
                                         for x, y in g]) for g in ring_groups])

    best_global_match = None
    best_global_score = float('inf')

    # 尝试将第一个检测环对到每个可能的标样环
    for first_cal_idx in range(len(ring_2th) - len(detected_radii)):
        # 假设检测环 i 对应标样环 first_cal_idx + i
        dist_estimates = []
        for i, r_px in enumerate(detected_radii):
            cal_idx = first_cal_idx + i
            d_est = r_px * pixel_size_avg / np.tan(ring_2th[cal_idx])
            dist_estimates.append(d_est)

        dist_estimates = np.array(dist_estimates)
        # 检查所有 dist 估计是否在合理范围且一致
        if np.any(dist_estimates < 0.02) or np.any(dist_estimates > 3.0):
            continue
        # 评分: dist 估计值的离散度 (cv)
        mean_d = np.mean(dist_estimates)
        cv = np.std(dist_estimates) / mean_d if mean_d > 0 else float('inf')
        if cv < 0.2 and cv < best_global_score:  # cv < 20%
            best_global_score = cv
            best_global_match = {
                'first_cal_idx': first_cal_idx,
                'dist': mean_d,
                'cv': cv,
            }

    if best_global_match is None:
        print("ERROR: Cannot match rings globally. Try clicking rings further apart.")
        plt.close(fig_instr)
        sys.exit(1)

    assignments = []
    for i, group in enumerate(ring_groups):
        cal_idx = best_global_match['first_cal_idx'] + i
        assignments.append({
            'cal_idx': cal_idx,
            'd': float(ring_d[cal_idx]),
            'tth': float(ring_2th[cal_idx]),
            'r_px': detected_radii[i],
            'points': group,
        })
        print(f"  Ring {i} -> calibrant #{cal_idx} "
              f"(d={ring_d[cal_idx]:.3f}A, r={detected_radii[i]:.0f}px)")

    dist_initial = float(best_global_match['dist'])
    print(f"  Global match: first cal #{best_global_match['first_cal_idx']}, "
          f"dist={dist_initial:.4f}m, CV={best_global_match['cv']*100:.1f}%")

    # ---- Control points ----
    cp_data = []
    for a in assignments:
        for x, y in a['points']:
            cp_data.append([y, x, a['cal_idx']])
    cp_data = np.array(cp_data, dtype=np.float64)
    print(f"Control points: {len(cp_data)}")

    # ---- Refine ----
    ref = GeometryRefinement(
        data=cp_data, calibrant=cal,
        dist=dist_initial,
        poni1=beam_y * pix1, poni2=beam_x * pix2,
        rot1=0.0, rot2=0.0, rot3=0.0,
        pixel1=pix1, pixel2=pix2,
        detector=detector, wavelength=wavelength_m,
    )

    print(f"Refining...")
    prev = ref.chi2()
    ref.refine2(maxiter=1000000)  # let all params optimize
    new = ref.chi2()
    print(f"chi2: {prev:.4f} -> {new:.4f}")

    # ---- Save ----
    os.makedirs(os.path.dirname(args.output) or '.', exist_ok=True)
    ref.write(args.output)
    print(f"\n.poni saved: {args.output}")

    # ---- Show result overlay ----
    fig2, ax2 = plt.subplots(figsize=(8, 8))
    ax2.imshow(img_display, cmap='viridis', norm=LogNorm(vmin=vmin, vmax=vmax),
               origin='lower')
    from matplotlib.patches import Circle
    cx = ref.poni2 / pix2
    cy = ref.poni1 / pix1
    ax2.plot(cx, cy, 'r+', markersize=15, markeredgewidth=2)
    # 绘制所有标样环（亮绿粗线）
    for tth in ring_2th:
        r = ref.dist * np.tan(tth) / pixel_size_avg
        if r <= 0 or r > max(img.shape) * 1.5:
            continue
        ax2.add_patch(Circle((cx, cy), r, fill=False, edgecolor='lime',
                             linewidth=1.8, alpha=0.85))
    # Grid
    for x in range(0, img.shape[1], GRID):
        ax2.axvline(x, color='white', alpha=0.15, linewidth=0.5)
    for y in range(0, img.shape[0], GRID):
        ax2.axhline(y, color='white', alpha=0.15, linewidth=0.5)
    ax2.set_xlim(0, img.shape[1])
    ax2.set_ylim(0, img.shape[0])
    ax2.set_title(f'dist={ref.dist:.4f}m  beam=({ref.poni1*1e3:.1f},{ref.poni2*1e3:.1f})mm  chi2={new:.4f}')
    result_png = os.path.join(os.path.dirname(args.output) or '.',
                              f'{os.path.splitext(os.path.basename(args.output))[0]}_rings.png')
    fig2.savefig(result_png, dpi=150)
    plt.close(fig2)
    os.system(f'open "{result_png}"')
    print(f"Result image: {result_png}")

    # ---- JSON ----
    result = {
        'status': 'success',
        'poni_file': os.path.abspath(args.output),
        'refined_params': {
            'dist': round(float(ref.dist), 6),
            'poni1': round(float(ref.poni1), 6),
            'poni2': round(float(ref.poni2), 6),
            'rot1': round(float(ref.rot1), 6),
            'rot2': round(float(ref.rot2), 6),
            'rot3': round(float(ref.rot3), 6),
            'wavelength': round(float(ref.wavelength * 1e10), 4),
        },
        'fit_quality': {'chi2': round(float(new), 6), 'n_rings': len(assignments)},
        'beam_px': [round(float(beam_x), 1), round(float(beam_y), 1)],
        'rings': [{'cal_idx': a['cal_idx'], 'd': a['d'], 'n_pts': len(a['points'])}
                  for a in assignments],
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
