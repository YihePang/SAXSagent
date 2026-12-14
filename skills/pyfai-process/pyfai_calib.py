#!/usr/bin/env python3
"""
pyFAI 几何标定脚本 (pyFAI ≥ 2024.10)
从标样（LaB6/CeO2 等）的 .h5 散射图像自动检测散射环，
拟合探测器几何参数，生成 .poni 标定文件。

运行环境: 必须在 pyfai conda 环境中执行
    conda activate pyfai

用法: python3 pyfai_calib.py <calibrant.h5> \
        --wavelength 1.54 --calibrant LaB6 \
        --detector pilatus --pixel-size 172e-6 \
        --dist 0.5 --output calibration.poni

输出:
  stdout:  JSON 格式的标定结果（供 agent 解析）
  stderr:  人类可读日志
  file:    .poni 标定文件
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
    """从 HDF5 文件加载 2D 散射图像"""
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
        print(f"[pyfai_calib] 图像为 {img.shape[0]} 帧，取第 1 帧", file=sys.stderr)
        img = img[0]

    if img.ndim != 2:
        raise ValueError(f"无法将图像降至 2D，当前 shape={img.shape}")

    print(f"[pyfai_calib] 加载图像: shape={img.shape}, dtype={img.dtype}", file=sys.stderr)
    return img.astype(np.float64)


def show_scattering_image(img, output_path, title='Scattering Image'):
    """保存散射图像为 PNG 并在 macOS 上打开 Preview"""
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    from matplotlib.colors import LogNorm

    fig, ax = plt.subplots(figsize=(6, 6))
    vmin = max(1, np.percentile(img[img > 0], 1)) if np.any(img > 0) else 1
    vmax = np.percentile(img[img > 0], 99.9) if np.any(img > 0) else img.max()
    im = ax.imshow(img, cmap='viridis', norm=LogNorm(vmin=vmin, vmax=vmax), origin='lower')
    ax.set_xlabel('X (pixels)')
    ax.set_ylabel('Y (pixels)')
    ax.set_title(title)
    plt.colorbar(im, ax=ax, label='Intensity (log scale)')
    plt.tight_layout()
    fig.savefig(output_path, dpi=150)
    plt.close(fig)
    print(f"[pyfai_calib] 📷 散射图像已保存: {output_path}", file=sys.stderr)
    if sys.platform == 'darwin':
        os.system(f'open "{output_path}"')


def show_masked_image(img, mask, output_path, title='Masked Scattering Image'):
    """保存带 mask 叠加的散射图像 — mask 区域用红色高亮"""
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    from matplotlib.colors import LogNorm

    fig, ax = plt.subplots(figsize=(6, 6))
    vmin = max(1, np.percentile(img[img > 0], 1)) if np.any(img > 0) else 1
    vmax = np.percentile(img[img > 0], 99.9) if np.any(img > 0) else img.max()

    # 散射图像：mask 区域设为黑色（膨胀 2px 使模块缝隙可见）
    img_display = img.copy()
    if mask is not None and np.any(mask):
        from scipy.ndimage import binary_dilation
        mask_dilated = binary_dilation(mask, iterations=2)
        img_display[mask_dilated] = 0

    ax.imshow(img_display, cmap='viridis', norm=LogNorm(vmin=vmin, vmax=vmax), origin='lower')

    n_masked = np.sum(mask) if mask is not None else 0
    ax.set_xlabel('X (pixels)')
    ax.set_ylabel('Y (pixels)')
    ax.set_title(f'{title}\n({n_masked} pixels masked, shown in white)')
    plt.tight_layout()
    fig.savefig(output_path, dpi=150)
    plt.close(fig)
    print(f"[pyfai_calib] 📷 带 mask 散射图像已保存: {output_path}", file=sys.stderr)
    if sys.platform == 'darwin':
        os.system(f'open "{output_path}"')


def show_calibrated_rings(img, mask, geometry_ref, matches_2th, output_path,
                          title='Calibrated Rings'):
    """在带 mask 的散射图像上叠加精修后的标定环（红色），使用 pyFAI 坐标"""
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    from matplotlib.colors import LogNorm
    from pyFAI.integrator.azimuthal import AzimuthalIntegrator

    # ---- 构建 base 图像（mask 区域为白色）----
    img_display = img.copy()
    if mask is not None and np.any(mask):
        from scipy.ndimage import binary_dilation
        mask_dilated = binary_dilation(mask, iterations=2)
        img_display[mask_dilated] = 0

    fig, ax = plt.subplots(figsize=(7, 7))
    vmin = max(1, np.percentile(img[img > 0], 1)) if np.any(img > 0) else 1
    vmax = np.percentile(img[img > 0], 99.9) if np.any(img > 0) else img.max()

    ax.imshow(img_display, cmap='viridis', norm=LogNorm(vmin=vmin, vmax=vmax),
              origin='lower')

    # ---- 画标定环（以精修后的 beam center 为圆心）----
    dist = geometry_ref.dist
    poni1_m = geometry_ref.poni1
    poni2_m = geometry_ref.poni2
    pixel1 = geometry_ref.pixel1
    pixel2 = geometry_ref.pixel2
    cx = poni2_m / pixel2
    cy = poni1_m / pixel1

    from matplotlib.patches import Circle
    for i, tth in enumerate(matches_2th):
        r_pixel = dist * np.tan(float(tth)) / ((pixel1 + pixel2) / 2.0)
        if r_pixel > max(img.shape) * 1.5 or r_pixel <= 0:
            continue
        circle = Circle((cx, cy), r_pixel, fill=False, edgecolor='red',
                        linewidth=1.5, alpha=0.85)
        ax.add_patch(circle)

    # 标注精修后的 beam center
    ax.plot(cx, cy, 'r+', markersize=12, markeredgewidth=2,
            label=f'refined beam ({poni1_m*1e3:.1f}, {poni2_m*1e3:.1f})mm')
    ax.legend(loc='upper right', fontsize=8)
    n_masked = np.sum(mask) if mask is not None else 0

    ax.set_xlabel('X (pixels)')
    ax.set_ylabel('Y (pixels)')
    ax.set_title(f'{title}\n({len(matches_2th)} rings, dist={dist:.4f}m, '
                 f'beam=({poni1_m*1e3:.1f}, {poni2_m*1e3:.1f})mm, '
                 f'{n_masked} px masked)')
    ax.set_xlim(0, img.shape[1])
    ax.set_ylim(0, img.shape[0])
    plt.tight_layout()
    fig.savefig(output_path, dpi=150)
    plt.close(fig)
    print(f"[pyfai_calib] 📷 标定环叠加图已保存: {output_path}", file=sys.stderr)
    if sys.platform == 'darwin':
        os.system(f'open "{output_path}"')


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


def _find_and_load_2d_mask(f):
    """寻找 HDF5 文件中的第一个 2D dataset 作为 mask"""
    for key in f:
        item = f[key]
        if hasattr(item, 'shape') and item.shape is not None:
            if len(item.shape) == 2 and item.shape[0] > 1 and item.shape[1] > 1:
                return item[:].astype(bool)
        elif hasattr(item, 'keys'):
            result = _find_and_load_2d_mask(item)
            if result is not None:
                return result
    return None


# ============================================================================
# 散射环检测与标定
# ============================================================================

def detect_and_calibrate(img, wavelength, calibrant_name, detector_name,
                         pixel_size, dist, poni1, poni2, npt, output_path,
                         mask_mode='auto', show_mask=False, show_rings=False,
                         fix_poni=False):
    """核心标定逻辑 — 适配 pyFAI ≥ 2024.10 新版 API"""

    # ---- 新版 pyFAI 导入 ----
    from pyFAI.detectors import detector_factory
    from pyFAI.calibrant import CALIBRANT_FACTORY
    from pyFAI.integrator.azimuthal import AzimuthalIntegrator
    from pyFAI.geometryRefinement import GeometryRefinement
    from scipy.signal import find_peaks
    from scipy.ndimage import gaussian_filter1d

    wavelength_m = wavelength * 1e-10  # Å → m

    # ---- 探测器 ----
    detector = detector_factory(detector_name)
    pix1 = pixel_size if pixel_size else detector.pixel1
    pix2 = pixel_size if pixel_size else detector.pixel2
    if pixel_size:
        detector.pixel1 = pixel_size
        detector.pixel2 = pixel_size
    detector_shape = detector.shape if hasattr(detector, 'shape') else img.shape
    print(f"[pyfai_calib] 探测器: {detector_name}, "
          f"pixel=({pix1*1e6:.0f}, {pix2*1e6:.0f})μm, "
          f"shape={detector_shape}", file=sys.stderr)

    # ---- 构建 mask ----
    mask = None
    if mask_mode == 'none':
        print(f"[pyfai_calib] mask: 跳过", file=sys.stderr)
    elif mask_mode == 'auto':
        # 从探测器自动生成模块缝隙 mask
        try:
            if hasattr(detector, 'mask') and detector.mask is not None:
                mask = detector.mask
            elif hasattr(detector, 'calc_mask'):
                mask = detector.calc_mask()
            if mask is not None and mask.shape != img.shape:
                mask = None  # shape 不匹配则放弃
            n_masked = np.sum(mask) if mask is not None else 0
            print(f"[pyfai_calib] mask: 自动生成模块缝隙 mask ({n_masked} 像素被遮罩)", file=sys.stderr)
        except Exception as e:
            print(f"[pyfai_calib] ⚠️ 自动 mask 生成失败: {e}, 跳过 mask", file=sys.stderr)
            mask = None
    else:
        # 加载用户提供的 mask 文件
        if os.path.exists(mask_mode):
            print(f"[pyfai_calib] mask: 加载 {mask_mode}", file=sys.stderr)
            if mask_mode.endswith('.h5') or mask_mode.endswith('.hdf5'):
                with h5py.File(mask_mode, 'r') as f:
                    for key in ['/entry/data/data', '/data/mask', '/mask']:
                        if key in f:
                            mask = f[key][:]
                            break
                    if mask is None:
                        mask = _find_and_load_2d_mask(f)
            else:
                import fabio
                mask = fabio.open(mask_mode).data
            if mask is not None:
                mask = mask.astype(bool)
                print(f"[pyfai_calib] mask: {np.sum(mask)} 个像素被遮罩", file=sys.stderr)
        else:
            print(f"[pyfai_calib] ⚠️ mask 文件不存在: {mask_mode}, 跳过 mask", file=sys.stderr)

    # ---- 显示 mask 叠加图 ----
    if show_mask:
        mask_img_path = os.path.join(os.path.dirname(output_path) or '.',
                                     f'{os.path.splitext(os.path.basename(output_path))[0]}_masked.png')
        os.makedirs(os.path.dirname(mask_img_path) or '.', exist_ok=True)
        show_masked_image(img, mask, mask_img_path)

    # ---- 标样 ----
    cal = CALIBRANT_FACTORY(calibrant_name)
    cal.wavelength = wavelength_m  # pyFAI ≥ 2025.07: use property, not set_wavelength()
    ring_2th = np.array(cal.get_2th())  # radians
    # Q = 4π·sin(θ)/λ, 单位 m⁻¹, 转为 Å⁻¹ (×1e-10)
    ring_q = 4.0 * np.pi * np.sin(ring_2th / 2.0) / wavelength_m * 1e-10  # Å⁻¹
    ring_d = wavelength_m / (2.0 * np.sin(ring_2th / 2.0)) * 1e10  # Å
    print(f"[pyfai_calib] 标样: {calibrant_name}, "
          f"波长={wavelength} Å, 理论环数={len(ring_2th)}", file=sys.stderr)
    print(f"[pyfai_calib]   理论环 d (Å): {np.array2string(ring_d, precision=2)}",
          file=sys.stderr)

    # ---- 初始 beam center ----
    if poni1 is None:
        poni1 = detector_shape[1] * pix1 / 2.0
    if poni2 is None:
        poni2 = detector_shape[0] * pix2 / 2.0

    # ---- 自动搜索初始距离 ----
    print(f"[pyfai_calib] 自动搜索样品-探测器距离...", file=sys.stderr)

    best_dist = None
    best_matches = []
    best_n_matches = 0
    best_score = float('inf')

    # 在 0.1 ~ 5.0m 范围内搜索（对数步长）
    dist_candidates = np.logspace(np.log10(0.1), np.log10(5.0), 30)

    for d_cand in dist_candidates:
        ai_try = AzimuthalIntegrator(
            dist=d_cand, poni1=poni1, poni2=poni2,
            rot1=0.0, rot2=0.0, rot3=0.0,
            detector=detector, wavelength=wavelength_m,
        )
        q_try, I_try = ai_try.integrate1d(img, min(npt, 500),
                                          unit="q_A^-1", method="splitpixel",
                                          mask=mask)
        I_s = gaussian_filter1d(I_try.astype(np.float64), sigma=3)
        prom = max(np.percentile(I_s, 10), (I_s.max() - I_s.min()) * 0.02)
        p_idx, _ = find_peaks(I_s, prominence=prom,
                              distance=max(3, npt // 200), width=2)
        peaks_q_try = q_try[p_idx]

        # 匹配标样环
        tol = max(0.02, np.median(np.diff(q_try)) * 5)
        match_count = 0
        match_score = 0.0
        for ring_idx, rq in enumerate(ring_q):
            if len(peaks_q_try) == 0:
                break
            dq = np.min(np.abs(peaks_q_try - rq))
            if dq < tol:
                match_count += 1
                match_score += dq

        if match_count > best_n_matches or (
           match_count == best_n_matches and match_score < best_score):
            best_n_matches = match_count
            best_score = match_score
            best_dist = d_cand

    dist = best_dist if best_dist else dist
    print(f"[pyfai_calib] 最佳初始距离: dist={dist:.4f}m "
          f"(匹配 {best_n_matches} 个环, score={best_score:.4f})", file=sys.stderr)

    # ---- 用最佳 dist 做积分 + 寻峰 ----
    ai = AzimuthalIntegrator(
        dist=dist, poni1=poni1, poni2=poni2,
        rot1=0.0, rot2=0.0, rot3=0.0,
        detector=detector, wavelength=wavelength_m,
    )

    print(f"[pyfai_calib] 初始积分寻峰 (npt={npt}, dist={dist:.3f}m)...",
          file=sys.stderr)
    q, I = ai.integrate1d(img, npt, unit="q_A^-1", method="splitpixel", mask=mask)

    I_smooth = gaussian_filter1d(I.astype(np.float64), sigma=3)
    prominence = max(np.percentile(I_smooth, 10), (I_smooth.max() - I_smooth.min()) * 0.02)
    peaks_idx, peaks_props = find_peaks(
        I_smooth,
        prominence=prominence,
        distance=max(3, npt // 100),
        width=2,
    )
    peaks_q = q[peaks_idx]
    peaks_intensity = I_smooth[peaks_idx]

    sort_idx = np.argsort(peaks_intensity)[::-1]
    peaks_q = peaks_q[sort_idx]
    peaks_intensity = peaks_intensity[sort_idx]

    print(f"[pyfai_calib] 检测到 {len(peaks_q)} 个峰: "
          f"Q={np.array2string(peaks_q, precision=4)} Å⁻¹",
          file=sys.stderr)

    # ---- 峰-标样环匹配 ----
    matches = []
    tolerance_q = max(0.02, np.median(np.diff(q)) * 5)

    for ring_idx, rq in enumerate(ring_q):
        if len(peaks_q) == 0:
            break
        distances = np.abs(peaks_q - rq)
        best_idx = np.argmin(distances)
        dq = distances[best_idx]

        if dq < tolerance_q:
            matches.append({
                'ring_index': ring_idx,
                'ring_d': round(float(ring_d[ring_idx]), 3),
                'ring_2th': round(float(ring_2th[ring_idx]), 6),
                'ring_q_theory': round(float(rq), 4),
                'peak_q': round(float(peaks_q[best_idx]), 4),
                'dq': round(float(dq), 4),
                'peak_intensity': round(float(peaks_intensity[best_idx]), 2),
            })

    print(f"[pyfai_calib] 成功匹配 {len(matches)}/{len(ring_2th)} 个标样环 "
          f"(tolerance={tolerance_q:.4f} Å⁻¹)", file=sys.stderr)

    if len(matches) < 3:
        error_msg = (
            f"匹配到的散射环太少（{len(matches)} 个，至少需要 3 个）。\n"
            f"可能的原因：\n"
            f"  1. 初始距离 ({dist}m) 偏差过大 — 尝试调整 --dist 参数\n"
            f"  2. 波长或标样类型不匹配\n"
            f"  3. 标样散射环信号太弱\n"
            f"检测到的峰 Q: {np.array2string(peaks_q, precision=4)}\n"
            f"标样环理论 Q: {np.array2string(ring_q, precision=4)}"
        )
        print(f"[pyfai_calib] ❌ {error_msg}", file=sys.stderr)
        return {
            'status': 'error',
            'error': 'too_few_matches',
            'detail': error_msg,
            'n_matches': len(matches),
            'n_required': 3,
            'peaks_detected': peaks_q.tolist(),
            'calibrant_q_theory': ring_q.tolist(),
        }

    # ---- 生成控制点 ----
    # 对每个匹配环，在图像上沿多个方位角采样，
    # 找到实际环位置（沿径向强度最大点）作为控制点
    print(f"[pyfai_calib] 生成控制点...", file=sys.stderr)

    img_center_y, img_center_x = img.shape[0] / 2.0, img.shape[1] / 2.0
    pixel_size_avg = (pix1 + pix2) / 2.0

    all_control_points = []  # list of [y_pixel, x_pixel, ring_index]
    n_azimuth = 36
    azimuth_angles = np.linspace(0, 2 * np.pi, n_azimuth, endpoint=False)

    for match in matches:
        ring_idx = match['ring_index']
        tth = ring_2th[ring_idx]

        # 预测像素半径
        r_pred = dist * np.tan(tth) / pixel_size_avg

        if r_pred <= 5 or r_pred >= min(img.shape) / 2.0 - 5:
            print(f"[pyfai_calib]   环 {ring_idx} 预测半径 {r_pred:.0f}px 超出图像范围，跳过",
                  file=sys.stderr)
            continue

        ring_points = []
        search_halfwidth = max(5, int(r_pred * 0.08))

        for phi in azimuth_angles:
            r_samples = np.arange(
                max(1, int(r_pred - search_halfwidth)),
                min(min(img.shape) / 2.0 - 1, int(r_pred + search_halfwidth)),
                dtype=int,
            )

            if len(r_samples) < 5:
                continue

            # 沿径向采样
            xs = np.clip((img_center_x + r_samples * np.cos(phi)).astype(int), 0, img.shape[1] - 1)
            ys = np.clip((img_center_y + r_samples * np.sin(phi)).astype(int), 0, img.shape[0] - 1)
            radial_profile = img[ys, xs]

            # 找最大强度点
            peak_r_idx = np.argmax(radial_profile)
            r_actual = r_samples[peak_r_idx]

            y_actual = img_center_y + r_actual * np.sin(phi)
            x_actual = img_center_x + r_actual * np.cos(phi)

            ring_points.append([y_actual, x_actual, ring_idx])

        if len(ring_points) >= n_azimuth // 2:
            all_control_points.extend(ring_points)
            print(f"[pyfai_calib]   环 {ring_idx} (d={match['ring_d']}Å): "
                  f"收集到 {len(ring_points)} 个控制点, r≈{r_pred:.0f}px",
                  file=sys.stderr)

    if len(all_control_points) < 3 * 3:
        error_msg = f"控制点太少（{len(all_control_points)} 个，至少需要 9 个）"
        print(f"[pyfai_calib] ❌ {error_msg}", file=sys.stderr)
        return {
            'status': 'error',
            'error': 'too_few_control_points',
            'detail': error_msg,
            'n_control_points': len(all_control_points),
            'n_matches': len(matches),
            'matches': matches,
        }

    # ---- 几何精修（pyFAI 2024.10+ API）----
    print(f"[pyfai_calib] 开始几何精修 ({len(all_control_points)} 个控制点)...", file=sys.stderr)

    cp_data = np.array(all_control_points, dtype=np.float64)
    # GeometryRefinement 期望 data shape (N, 3):
    #   col0: pos in dim0 / y (pixels)
    #   col1: pos in dim1 / x (pixels)
    #   col2: ring index in calibrant

    ref = GeometryRefinement(
        data=cp_data,
        calibrant=cal,
        dist=dist,
        poni1=poni1,
        poni2=poni2,
        rot1=0.0, rot2=0.0, rot3=0.0,
        pixel1=pix1,
        pixel2=pix2,
        detector=detector,
        wavelength=wavelength_m,
    )

    try:
        prev_chi2 = ref.chi2()
        # 如果用户明确指定了 beam center，固定 ponis 只精修 dist 和 tilt
        fix_params = ['poni1', 'poni2'] if fix_poni else None
        ref.refine2(maxiter=1000000, fix=fix_params)
        new_chi2 = ref.chi2()
        print(f"[pyfai_calib] 精修完成: χ² {prev_chi2:.3f} → {new_chi2:.3f}", file=sys.stderr)

    except Exception as e:
        print(f"[pyfai_calib] ⚠️ 精修过程出错: {e}", file=sys.stderr)
        # 使用初始参数创建 GeometryRefinement
        print(f"[pyfai_calib] 使用初始几何参数保存 .poni...", file=sys.stderr)
        ref = GeometryRefinement(
            data=None,
            calibrant=cal,
            dist=dist, poni1=poni1, poni2=poni2,
            rot1=0.0, rot2=0.0, rot3=0.0,
            pixel1=pix1, pixel2=pix2,
            detector=detector, wavelength=wavelength_m,
        )
        new_chi2 = ref.chi2() if hasattr(ref, 'chi2') else float('nan')

    # ---- 保存 .poni ----
    os.makedirs(os.path.dirname(output_path) or '.', exist_ok=True)
    ref.write(output_path)

    print(f"[pyfai_calib] ✅ .poni 已保存: {output_path}", file=sys.stderr)

    # ---- 叠加标定环 ----
    if show_rings:
        rings_2th = [ring_2th[m['ring_index']] for m in matches]
        rings_img_path = os.path.join(
            os.path.dirname(output_path) or '.',
            f'{os.path.splitext(os.path.basename(output_path))[0]}_rings.png')
        os.makedirs(os.path.dirname(rings_img_path) or '.', exist_ok=True)
        show_calibrated_rings(img, mask, ref, rings_2th, rings_img_path)

    # ---- 输出结果 ----
    result = {
        'status': 'success',
        'poni_file': os.path.abspath(output_path),
        'refined_params': {
            'dist': round(float(ref.dist), 6),
            'poni1': round(float(ref.poni1), 6),
            'poni2': round(float(ref.poni2), 6),
            'rot1': round(float(ref.rot1), 6),
            'rot2': round(float(ref.rot2), 6),
            'rot3': round(float(ref.rot3), 6),
            'wavelength': round(float(ref.wavelength * 1e10), 4),
        },
        'fit_quality': {
            'chi2': round(float(new_chi2) if not np.isnan(float(new_chi2)) else float('nan'), 4),
            'n_rings_detected': len(peaks_q),
            'n_rings_matched': len(matches),
            'n_control_points': len(all_control_points),
        },
        'matches': matches,
        'detected_peaks_q': peaks_q.tolist(),
        'calibrant': calibrant_name,
        'wavelength_input': wavelength,
        'detector': detector_name,
        'pixel_size_um': round(pixel_size * 1e6, 1) if pixel_size else None,
    }

    return result


# ============================================================================
# 主入口
# ============================================================================

if __name__ == '__main__':
    parser = argparse.ArgumentParser(
        description='pyFAI 几何标定 — 从标样 .h5 散射图像生成 .poni 文件',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
  python3 pyfai_calib.py LaB6.h5 --wavelength 1.54 --calibrant LaB6 \\
      --detector pilatus2m --pixel-size 172e-6 --dist 0.5 --output calib.poni

  python3 pyfai_calib.py CeO2.h5 --wavelength 0.8856 --calibrant CeO2 \\
      --detector eiger4m --pixel-size 75e-6 --dist 1.2 --output calib.poni
""")

    parser.add_argument('image', help='标样 .h5 文件路径')
    parser.add_argument('--wavelength', '-w', type=float, required=True,
                        help='X 射线波长 (Å), 如 Cu Kα=1.54')
    parser.add_argument('--calibrant', '-c', default='LaB6',
                        help='标样名称: LaB6, CeO2, Ni, AgBeh, NaCl 等 (默认: LaB6)')
    parser.add_argument('--detector', '-d', default='pilatus2m',
                        help='探测器型号 (默认: pilatus2m, 如 pilatus2m / eiger4m / pilatus300k)')
    parser.add_argument('--pixel-size', '-p', type=float, default=None,
                        help='像素尺寸 (m), 如 172e-6 (Pilatus 2M)')
    parser.add_argument('--dist', type=float, default=0.5,
                        help='样品-探测器距离初始估计 (m), 默认 0.5。标定后会精修此值。')
    parser.add_argument('--poni1', type=float, default=None,
                        help='Beam center Y (m), 默认图像中心')
    parser.add_argument('--poni2', type=float, default=None,
                        help='Beam center X (m), 默认图像中心')
    parser.add_argument('--npt', type=int, default=1000,
                        help='初始积分的点数 (默认: 1000)')
    parser.add_argument('--output', '-o', default='calibration.poni',
                        help='输出 .poni 文件路径 (默认: calibration.poni)')
    parser.add_argument('--data-path', default='/entry/data/data',
                        help='HDF5 文件中图像数据的路径 (默认: /entry/data/data)')
    parser.add_argument('--mask', default='auto',
                        help='mask 模式: auto (自动模块缝隙mask), none (无mask), 或 mask 文件路径 (.h5/.edf)')
    parser.add_argument('--show-image', action='store_true',
                        help='加载图像后弹出窗口显示散射图案')
    parser.add_argument('--show-mask', action='store_true',
                        help='mask 构建后弹出窗口显示带 mask 叠加的散射图像')
    parser.add_argument('--show-rings', action='store_true',
                        help='标定完成后在图像上叠加红色标定环')

    args = parser.parse_args()

    t0 = time.time()

    if not os.path.exists(args.image):
        print(f"Error: 图像文件不存在: {args.image}", file=sys.stderr)
        sys.exit(1)

    try:
        img = load_h5_image(args.image, args.data_path)
    except KeyError as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)
    except Exception as e:
        print(f"Error: 无法读取图像: {e}", file=sys.stderr)
        sys.exit(1)

    # 如果用户要求，弹出图像窗口
    if args.show_image:
        sample_name = os.path.splitext(os.path.basename(args.image))[0]
        img_output = os.path.join(os.path.dirname(args.output) or '.', f'{sample_name}_scattering.png')
        os.makedirs(os.path.dirname(img_output) or '.', exist_ok=True)
        show_scattering_image(img, img_output, title=f'{sample_name} — Scattering Image')

    result = detect_and_calibrate(
        img=img,
        wavelength=args.wavelength,
        calibrant_name=args.calibrant,
        detector_name=args.detector,
        pixel_size=args.pixel_size,
        dist=args.dist,
        poni1=args.poni1,
        poni2=args.poni2,
        npt=args.npt,
        output_path=args.output,
        mask_mode=args.mask,
        show_mask=args.show_mask,
        show_rings=args.show_rings,
        fix_poni=(args.poni1 is not None or args.poni2 is not None),
    )

    elapsed = time.time() - t0
    result['elapsed_s'] = round(elapsed, 1)

    # ---- stdout: JSON ----
    print(json.dumps(result, ensure_ascii=False, indent=2))

    # ---- stderr: 摘要 ----
    print(f"\n[pyfai_calib] {'='*50}", file=sys.stderr)
    if result['status'] == 'success':
        p = result['refined_params']
        q = result['fit_quality']
        print(f"[pyfai_calib] ✅ 标定成功! ({elapsed:.1f}s)", file=sys.stderr)
        print(f"[pyfai_calib]   距离:     {p['dist']:.4f} m", file=sys.stderr)
        print(f"[pyfai_calib]   Beam Center: ({p['poni1']*1e3:.3f}, {p['poni2']*1e3:.3f}) mm", file=sys.stderr)
        print(f"[pyfai_calib]   检测环数: {q['n_rings_detected']}", file=sys.stderr)
        print(f"[pyfai_calib]   匹配环数: {q['n_rings_matched']}", file=sys.stderr)
        print(f"[pyfai_calib]   控制点数: {q['n_control_points']}", file=sys.stderr)
        print(f"[pyfai_calib]   χ²:       {q['chi2']:.4f}", file=sys.stderr)
        print(f"[pyfai_calib]   .poni:     {result['poni_file']}", file=sys.stderr)
    else:
        print(f"[pyfai_calib] ❌ 标定失败: {result.get('error', 'unknown')}", file=sys.stderr)
        print(f"[pyfai_calib]   {result.get('detail', '')}", file=sys.stderr)
    print(f"[pyfai_calib] {'='*50}", file=sys.stderr)
