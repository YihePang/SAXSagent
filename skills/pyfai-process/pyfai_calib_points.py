#!/usr/bin/env python3
"""
pyFAI 半交互式几何标定
步骤 1: 打开图像 → 在 Preview 中悬浮查看像素坐标 → 告诉 agent
步骤 2: agent 根据你指定的环上点做标定

用法:
    python3 pyfai_calib_simple.py image.h5 --calibrant AgBh --detector eiger24m --wavelength 1.0332
    --beam 112,94 --ring1 "200,120;250,130;300,125" --ring2 ...
"""

import hdf5plugin, h5py, numpy as np, sys, os, json, argparse
from pyFAI.detectors import detector_factory
from pyFAI.calibrant import CALIBRANT_FACTORY
from pyFAI.geometryRefinement import GeometryRefinement


def calibrate_from_points(image_path, wavelength, calibrant_name, detector_name,
                          beam_px, ring_points_list, data_path, mask_mode, output_path):
    """从用户指定的点做标定"""
    wavelength_m = wavelength * 1e-10

    # 加载图像
    with h5py.File(image_path, 'r') as f:
        img = f[data_path][:]
    img = img.squeeze()
    if img.ndim == 3:
        img = img[0]
    img = img.astype(np.float64)

    # 探测器
    detector = detector_factory(detector_name)
    pix1, pix2 = detector.pixel1, detector.pixel2
    pixel_size_avg = (pix1 + pix2) / 2.0

    # mask
    mask = None
    if mask_mode == 'auto':
        try:
            if hasattr(detector, 'mask') and detector.mask is not None:
                mask = detector.mask
            elif hasattr(detector, 'calc_mask'):
                mask = detector.calc_mask()
            if mask is not None and mask.shape != img.shape:
                mask = None
        except Exception:
            pass

    # 标样
    cal = CALIBRANT_FACTORY(calibrant_name)
    cal.wavelength = wavelength_m
    ring_2th = np.array(cal.get_2th())
    ring_d = wavelength_m / (2.0 * np.sin(ring_2th / 2.0)) * 1e10

    # beam center
    beam_cx, beam_cy = beam_px

    # 计算每个环的像素半径
    ring_radii_px = []
    for pts in ring_points_list:
        radii = [np.sqrt((x - beam_cx)**2 + (y - beam_cy)**2) for x, y in pts]
        ring_radii_px.append(np.mean(radii))
        print(f"[calib] 环 #{len(ring_radii_px)}: {len(pts)} 点, 平均半径={np.mean(radii):.0f}px")

    # 匹配到标样环
    assignments = []
    for r_px in ring_radii_px:
        dist_candidates = r_px * pixel_size_avg / np.tan(ring_2th)
        valid = (dist_candidates > 0.02) & (dist_candidates < 3.0)
        if not np.any(valid):
            continue
        valid_dists = dist_candidates[valid]
        valid_indices = np.where(valid)[0]
        median_dist = np.median(valid_dists)
        best_idx = valid_indices[np.argmin(np.abs(valid_dists - median_dist))]
        assignments.append({
            'cal_idx': int(best_idx), 'd': float(ring_d[best_idx]),
            'tth': float(ring_2th[best_idx]), 'r_px': r_px,
        })

    # 初始 dist
    assigned_tth = np.array([a['tth'] for a in assignments])
    assigned_r = np.array([a['r_px'] for a in assignments])
    dist_initial = float(np.median(assigned_r * pixel_size_avg / np.tan(assigned_tth)))

    print(f"\n[calib] 环识别:")
    for a in assignments:
        print(f"  标样环 #{a['cal_idx']:2d}  d={a['d']:.3f}A  r={a['r_px']:.0f}px")
    print(f"[calib] 初始 dist = {dist_initial:.4f}m")

    # 构建控制点
    cp_data = []
    for assign, pts in zip(assignments, ring_points_list):
        for x, y in pts:
            cp_data.append([y, x, assign['cal_idx']])
    cp_data = np.array(cp_data, dtype=np.float64)

    # 精修
    ref = GeometryRefinement(
        data=cp_data, calibrant=cal,
        dist=dist_initial,
        poni1=beam_cy * pix1, poni2=beam_cx * pix2,
        rot1=0.0, rot2=0.0, rot3=0.0,
        pixel1=pix1, pixel2=pix2,
        detector=detector, wavelength=wavelength_m,
    )

    print(f"[calib] 精修中 ({len(cp_data)} 控制点)...")
    prev = ref.chi2()
    ref.refine2(maxiter=1000000, fix=['poni1', 'poni2'])
    new = ref.chi2()
    print(f"[calib] χ²: {prev:.4f} → {new:.4f}")

    # 保存
    os.makedirs(os.path.dirname(output_path) or '.', exist_ok=True)
    ref.write(output_path)
    print(f"[calib] ✅ {output_path}")

    return {
        'status': 'success', 'poni_file': os.path.abspath(output_path),
        'refined_params': {
            'dist': round(float(ref.dist), 6),
            'poni1': round(float(ref.poni1), 6),
            'poni2': round(float(ref.poni2), 6),
            'rot1': round(float(ref.rot1), 6), 'rot2': round(float(ref.rot2), 6),
            'rot3': round(float(ref.rot3), 6),
            'wavelength': round(float(ref.wavelength * 1e10), 4),
        },
        'fit_quality': {
            'chi2': round(float(new), 6),
            'n_rings': len(assignments), 'n_cp': len(cp_data),
        },
    }


def parse_points(s):
    """解析 'x1,y1;x2,y2;x3,y3' 格式"""
    pts = []
    for part in s.split(';'):
        x, y = part.strip().split(',')
        pts.append((float(x), float(y)))
    return pts


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('image', help='标样 .h5')
    parser.add_argument('--wavelength', '-w', type=float, required=True)
    parser.add_argument('--calibrant', '-c', default='AgBh')
    parser.add_argument('--detector', '-d', default='eiger24m')
    parser.add_argument('--output', '-o', default='calibration.poni')
    parser.add_argument('--data-path', default='/entry/data/data')
    parser.add_argument('--mask', default='auto')
    parser.add_argument('--beam', required=True, help='beam center, e.g. "112,94"')
    parser.add_argument('--rings', nargs='+', required=True,
                        help='rings, e.g. "200,120;250,130;300,125" "400,200;420,210;430,190"')

    args = parser.parse_args()
    beam_px = tuple(float(x) for x in args.beam.split(','))
    ring_pts = [parse_points(r) for r in args.rings]

    result = calibrate_from_points(
        args.image, args.wavelength, args.calibrant, args.detector,
        beam_px, ring_pts, args.data_path, args.mask, args.output,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
