"""Draws icon.png."""
from PIL import Image, ImageDraw
S = 2048
im = Image.new("RGBA", (S, S))
d = ImageDraw.Draw(im)
d.rounded_rectangle((200, 200, 1848, 1848), 370, fill="#0b6b57")
card = [(690, 480), (1190, 480), (1400, 690), (1400, 1568), (690, 1568)]
d.polygon(card, fill="#f3f5f4")
d.line(card + card[:2], fill="#f3f5f4", width=100, joint="curve")
for x in (740, 880, 1020, 1160):
    d.rounded_rectangle((x, 540, x + 76, 760), 20, fill="#0b6b57")
d.line([(810, 1170), (980, 1340), (1290, 1010)], fill="#0b6b57", width=120, joint="curve")
for x, y in ((810, 1170), (1290, 1010)):
    d.ellipse((x - 60, y - 60, x + 60, y + 60), fill="#0b6b57")
im.resize((1024, 1024), Image.LANCZOS).save("icon.png")
