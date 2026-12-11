"""Render the Inkbox Remote app icon: the Inkbox octopus in a bucket hat, holding a phone."""
import sys
from pathlib import Path
from PIL import Image, ImageDraw, ImageFilter

HERE = Path(__file__).parent
S = 1024


def lerp(a, b, t):
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(len(a)))


def vgrad(w, h, top, bottom):
    im = Image.new("RGBA", (w, h))
    d = ImageDraw.Draw(im)
    for y in range(h):
        d.line([(0, y), (w, y)], fill=lerp(top, bottom, y / max(1, h - 1)))
    return im


def soft_shadow(img, strength, blur, pad=60):
    sh = Image.new("RGBA", (img.width + 2 * pad, img.height + 2 * pad), (0, 0, 0, 0))
    a = Image.new("L", sh.size, 0)
    a.paste(img.getchannel("A").point(lambda v: int(v * strength)), (pad, pad))
    sh.putalpha(a)
    return sh.filter(ImageFilter.GaussianBlur(blur))


def filled(mask, top, bottom):
    g = vgrad(mask.width, mask.height, top, bottom)
    g.putalpha(mask)
    return g


def bucket_hat(w):
    """A bucket hat w px wide: domed crown, band, downward-sloping brim. Drawn 2x."""
    k = 2
    W = w * k
    H = int(w * 0.72) * k
    hat = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    cx = W // 2
    crown_w = int(W * 0.60)
    crown_top = int(H * 0.02)
    crown_bot = int(H * 0.60)
    brim_bot = int(H * 0.97)
    brim_w = W
    # brim (behind crown): sloping skirt with a rounded lower edge
    brim = Image.new("L", (W, H), 0)
    bd = ImageDraw.Draw(brim)
    bd.polygon([(cx - crown_w // 2 - 10 * k, crown_bot - 30 * k), (cx + crown_w // 2 + 10 * k, crown_bot - 30 * k),
                (cx + brim_w // 2, brim_bot - int(H * 0.12)), (cx - brim_w // 2, brim_bot - int(H * 0.12))], fill=255)
    bd.ellipse([0, brim_bot - int(H * 0.24), W - 1, brim_bot], fill=255)
    hat.alpha_composite(filled(brim, (238, 168, 52, 255), (205, 112, 24, 255)))
    # brim stitching (two rows, following the lower edge)
    d = ImageDraw.Draw(hat)
    for inset, wd in ((int(H * 0.05), 4), (int(H * 0.09), 4)):
        box = [inset * 2, brim_bot - int(H * 0.24) + inset // 2, W - 1 - inset * 2, brim_bot - inset]
        for a0 in range(10, 170, 9):
            d.arc(box, a0, a0 + 4.5, fill=(170, 88, 18, 255), width=wd * k)
    # crown: dome
    crown = Image.new("L", (W, H), 0)
    cd = ImageDraw.Draw(crown)
    cd.rounded_rectangle([cx - crown_w // 2, crown_top, cx + crown_w // 2, crown_bot], radius=int(crown_w * 0.42), fill=255)
    cd.rectangle([cx - crown_w // 2, (crown_top + crown_bot) // 2, cx + crown_w // 2, crown_bot], fill=255)
    hat.alpha_composite(filled(crown, (255, 214, 104, 255), (242, 160, 44, 255)))
    # crown stitching seams
    for dx in (-0.22, 0.0, 0.22):
        x = cx + int(crown_w * dx)
        d.line([(x, crown_top + 40 * k), (x + int(dx * 40 * k), crown_bot - 60 * k)], fill=(214, 130, 30, 140), width=3 * k)
    # highlight
    hl = Image.new("L", (W, H), 0)
    ImageDraw.Draw(hl).ellipse([cx - crown_w // 2 + 26 * k, crown_top + 20 * k, cx - 20 * k, crown_top + 140 * k], fill=110)
    white = Image.new("RGBA", (W, H), (255, 255, 255, 0))
    white.putalpha(hl.filter(ImageFilter.GaussianBlur(16 * k)))
    hat.alpha_composite(white)
    # band
    band = Image.new("L", (W, H), 0)
    ImageDraw.Draw(band).rectangle([cx - crown_w // 2, crown_bot - 58 * k, cx + crown_w // 2, crown_bot - 18 * k], fill=255)
    band = Image.composite(band, Image.new("L", (W, H), 0), crown)
    hat.alpha_composite(filled(band, (96, 66, 190, 255), (66, 42, 140, 255)))
    return hat.resize((w, int(w * 0.72)), Image.LANCZOS)


def phone_img(pw, ph):
    k = 2
    pw2, ph2 = pw * k, ph * k
    ph_img = Image.new("RGBA", (pw2, ph2), (0, 0, 0, 0))
    d = ImageDraw.Draw(ph_img)
    d.rounded_rectangle([0, 0, pw2 - 1, ph2 - 1], radius=int(pw2 * 0.2), fill=(236, 232, 255, 255))
    b = int(pw2 * 0.04)
    d.rounded_rectangle([b, b, pw2 - 1 - b, ph2 - 1 - b], radius=int(pw2 * 0.17), fill=(16, 14, 34, 255))
    m = int(pw2 * 0.075)
    scr = vgrad(pw2 - 2 * m, ph2 - 2 * m, (72, 214, 255, 255), (118, 92, 255, 255))
    mask = Image.new("L", scr.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, scr.width - 1, scr.height - 1], radius=int(pw2 * 0.13), fill=255)
    ph_img.paste(scr, (m, m), mask)
    d.rounded_rectangle([pw2 // 2 - int(pw2 * 0.16), int(ph2 * 0.045), pw2 // 2 + int(pw2 * 0.16), int(ph2 * 0.075)],
                        radius=20, fill=(16, 14, 34, 255))
    # chat bubbles on screen
    for i, (x0, x1, col) in enumerate(((0.18, 0.66, (255, 255, 255, 230)), (0.36, 0.82, (40, 30, 90, 200)),
                                       (0.18, 0.58, (255, 255, 255, 230)))):
        y = int(ph2 * (0.22 + i * 0.13))
        d.rounded_rectangle([int(pw2 * x0), y, int(pw2 * x1), y + int(ph2 * 0.08)], radius=int(ph2 * 0.04), fill=col)
    return ph_img.resize((pw, ph), Image.LANCZOS)


# Inkbox brand palette (Drive: "Inkbox color palette.png")
DARK, MID, LAV, ICE, PINK = (62, 42, 83), (116, 98, 157), (190, 174, 218), (231, 239, 248), (249, 177, 181)


def brand_phone(pw, ph):
    k = 2
    W, H = pw * k, ph * k
    im = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle([0, 0, W - 1, H - 1], radius=int(W * 0.2), fill=ICE + (255,))
    b = int(W * 0.045)
    d.rounded_rectangle([b, b, W - 1 - b, H - 1 - b], radius=int(W * 0.17), fill=(33, 22, 46, 255))
    m = int(W * 0.08)
    scr = vgrad(W - 2 * m, H - 2 * m, LAV + (255,), PINK + (255,))
    mask = Image.new("L", scr.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, scr.width - 1, scr.height - 1], radius=int(W * 0.13), fill=255)
    im.paste(scr, (m, m), mask)
    d.rounded_rectangle([W // 2 - int(W * 0.15), int(H * 0.045), W // 2 + int(W * 0.15), int(H * 0.075)], radius=18,
                        fill=(33, 22, 46, 255))
    for i, (x0, x1, col) in enumerate(((0.17, 0.64, ICE + (255,)), (0.38, 0.83, DARK + (235,)), (0.17, 0.56, ICE + (255,)))):
        y = int(H * (0.2 + i * 0.12))
        d.rounded_rectangle([int(W * x0), y, int(W * x1), y + int(H * 0.075)], radius=int(H * 0.037), fill=col)
    # tap ripple
    cx, cy = int(W * 0.5), int(H * 0.72)
    for r, a in ((int(W * 0.2), 90), (int(W * 0.13), 150)):
        d.ellipse([cx - r, cy - r, cx + r, cy + r], outline=(255, 255, 255, a), width=5 * k)
    r = int(W * 0.06)
    d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(255, 255, 255, 240))
    return im.resize((pw, ph), Image.LANCZOS)


def icon(transparent=False):
    if transparent:
        bg = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    else:
        bg = vgrad(S, S, (44, 29, 60, 255), MID + (255,))
        glow = Image.new("RGBA", (S, S), (0, 0, 0, 0))
        ImageDraw.Draw(glow).ellipse([140, 220, 900, 980], fill=LAV + (90,))
        bg.alpha_composite(glow.filter(ImageFilter.GaussianBlur(130)))

    octo = Image.open(HERE / "mascot-bucket-hat-pink.png").convert("RGBA")
    ow = 780
    octo = octo.resize((ow, int(octo.height * ow / octo.width)), Image.LANCZOS)
    ox, oy = 28, 1024 - octo.height - 80

    # phone held behind the right tentacles
    phone = brand_phone(250, 450).rotate(-13, resample=Image.BICUBIC, expand=True)
    px, py = 640, 250
    bg.alpha_composite(soft_shadow(phone, 0.45, 22), (px - 60 + 12, py - 60 + 18))
    bg.alpha_composite(phone, (px, py))
    bg.alpha_composite(soft_shadow(octo, 0.45, 24), (ox - 60, oy - 60 + 22))
    bg.alpha_composite(octo, (ox, oy))
    return bg if transparent else bg.convert("RGB")


if __name__ == "__main__":
    out = Path(sys.argv[1] if len(sys.argv) > 1 else HERE / "build")
    out.mkdir(parents=True, exist_ok=True)
    im = icon()
    im.save(out / "icon-1024.png")
    # status-screen artwork: same scene on a transparent background, cropped
    art = icon(transparent=True)
    art = art.crop(art.getchannel("A").point(lambda v: 255 if v > 8 else 0).getbbox())
    art.save(out / "mascot.png")
    # asset catalog with the app icon (compiled by actool in build-ios.sh)
    cat = out / "Assets.xcassets" / "AppIcon.appiconset"
    cat.mkdir(parents=True, exist_ok=True)
    (out / "Assets.xcassets" / "Contents.json").write_text('{"info":{"author":"xcode","version":1}}')
    import json
    images = []
    for pt, scales in ((20, (2, 3)), (29, (2, 3)), (40, (2, 3)), (60, (2, 3))):
        for sc in scales:
            fn = f"icon-{pt}@{sc}x.png"
            im.resize((pt * sc, pt * sc), Image.LANCZOS).save(cat / fn)
            images.append({"filename": fn, "idiom": "iphone", "scale": f"{sc}x", "size": f"{pt}x{pt}"})
    im.save(cat / "icon-1024.png")
    images.append({"filename": "icon-1024.png", "idiom": "ios-marketing", "scale": "1x", "size": "1024x1024"})
    (cat / "Contents.json").write_text(json.dumps({"images": images, "info": {"author": "xcode", "version": 1}}))
    print(out)
