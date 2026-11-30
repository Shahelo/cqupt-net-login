# -*- coding: utf-8 -*-
"""
生成程序图标 icon.ico（不依赖任何外部素材，纯 PIL 画）。
蓝色渐变圆角方块 + 白色 WiFi 信号弧 —— 一眼能看出是"连网"。
"""
from PIL import Image, ImageDraw

SIZE = 256
SS = 4                                  # 超采样倍数，先画大图再缩小，边缘更干净
W = SIZE * SS


def lerp(a, b, t):
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


def main():
    # 垂直渐变底
    top, bottom = (56, 110, 246), (123, 59, 246)
    grad = Image.new("RGB", (W, W))
    gd = grad.load()
    for y in range(W):
        c = lerp(top, bottom, y / (W - 1))
        for x in range(W):
            gd[x, y] = c

    # 圆角遮罩
    mask = Image.new("L", (W, W), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, W - 1, W - 1], radius=int(W * 0.22),
                                           fill=255)
    img = Image.new("RGBA", (W, W), (0, 0, 0, 0))
    img.paste(grad, (0, 0), mask)

    d = ImageDraw.Draw(img)
    cx, cy = W // 2, int(W * 0.76)       # 弧心（发射点）
    white = (255, 255, 255, 255)
    # 三道弧：从 205° 到 335°，越外越细
    for r, w in ((W * 0.42, int(W * 0.075)),
                 (W * 0.29, int(W * 0.085)),
                 (W * 0.16, int(W * 0.095))):
        box = [cx - r, cy - r, cx + r, cy + r]
        d.arc(box, start=205, end=335, fill=white, width=w)
    # 发射点
    r = int(W * 0.055)
    d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=white)

    img = img.resize((SIZE, SIZE), Image.LANCZOS)
    img.save("icon.ico",
             sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (16, 16)])
    img.save("icon.png")
    print("已生成 icon.ico / icon.png")


if __name__ == "__main__":
    main()
