# -*- coding: utf-8 -*-
"""
把作者画的图（E:\\CSP 里以 3c 开头的图片）处理成界面用的吉祥物资源。

处理内容：
  1. 白底去掉（从四角泛洪填充，不会误伤角色身上的白色部分）
  2. 裁掉多余空白（按 alpha 包住内容）
  3. 生成 1x / 2x / 3x 三档尺寸，界面按屏幕缩放挑一档用
     —— 这样运行时不需要 Pillow，Tk 直接读 PNG 就行，exe 也小

用法：
    python tools/prepare_assets.py                # 默认扫 E:\\CSP
    python tools/prepare_assets.py "D:\\其他目录"
"""
import os
import sys

try:
    from PIL import Image, ImageDraw
except ImportError:
    print("需要 Pillow：pip install pillow")
    sys.exit(1)

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
OUT_DIR = os.path.join(ROOT, "assets")

DEFAULT_SRC = r"E:\CSP"
# 渲染高度（96 DPI 下的逻辑像素），三档对应缩放 100% / 200% / 300%
BASE_HEIGHT = 72
SCALES = (1, 2, 3)
MAX_IMAGES = 3           # 界面上最多摆几张（"适量"）
TOLERANCE = 28           # 判白底的容差，太小去不干净，太大会啃到角色


def find_sources(src):
    """找所有 3c 开头的图片，按修改时间排序（新的优先）。"""
    exts = (".png", ".jpg", ".jpeg", ".webp", ".bmp")
    found = []
    if os.path.isfile(src):
        return [src]
    for name in os.listdir(src):
        if not name.lower().startswith("3c"):
            continue
        if os.path.splitext(name)[1].lower() not in exts:
            continue
        found.append(os.path.join(src, name))
    found.sort(key=lambda p: os.path.getmtime(p), reverse=True)
    return found


def strip_white_background(img):
    """从四个角泛洪填充白底，变成透明。

    只从边缘开始填，所以角色衣服上的白色不会被挖空。
    """
    img = img.convert("RGBA")
    w, h = img.size
    # 用一个绝不会出现在图里的哨兵色标记背景
    sentinel = (255, 0, 255, 255)
    for xy in ((0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1)):
        r, g, b, a = img.getpixel(xy)
        if a < 8:
            continue                      # 角上本来就是透明的，不用处理
        try:
            ImageDraw.floodfill(img, xy, sentinel, thresh=TOLERANCE)
        except Exception:
            pass

    px = img.load()
    for y in range(h):
        for x in range(w):
            if px[x, y] == sentinel:
                px[x, y] = (255, 255, 255, 0)
    return img


def trim(img, pad=6):
    """按 alpha 裁掉四周空白。"""
    alpha = img.split()[3]
    box = alpha.getbbox()
    if not box:
        return img
    l, t, r, b = box
    l, t = max(0, l - pad), max(0, t - pad)
    r, b = min(img.width, r + pad), min(img.height, b + pad)
    return img.crop((l, t, r, b))


def resize_to_height(img, height):
    ratio = height / img.height
    return img.resize((max(1, round(img.width * ratio)), height), Image.LANCZOS)


def main():
    src = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_SRC
    if not os.path.exists(src):
        print(f"找不到目录 {src}")
        return 1

    sources = find_sources(src)[:MAX_IMAGES]
    if not sources:
        print(f"{src} 里没有 3c 开头的图片")
        return 1

    os.makedirs(OUT_DIR, exist_ok=True)
    # 清掉旧资源，避免残留
    for name in os.listdir(OUT_DIR):
        if name.startswith("mascot"):
            os.remove(os.path.join(OUT_DIR, name))

    print(f"来源：{src}")
    for idx, path in enumerate(sources, 1):
        print(f"  [{idx}] {os.path.basename(path)}")
        img = Image.open(path)
        img = strip_white_background(img)
        img = trim(img)
        for s in SCALES:
            out = resize_to_height(img, BASE_HEIGHT * s)
            name = f"mascot{idx}@{s}x.png"
            out.save(os.path.join(OUT_DIR, name))
            print(f"      -> assets/{name}  {out.width}x{out.height}")

    # 记一份清单，界面按数量布置
    with open(os.path.join(OUT_DIR, "mascots.txt"), "w", encoding="utf-8") as f:
        for idx in range(1, len(sources) + 1):
            f.write(f"mascot{idx}\n")
    print(f"\n共 {len(sources)} 张，输出到 {OUT_DIR}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
