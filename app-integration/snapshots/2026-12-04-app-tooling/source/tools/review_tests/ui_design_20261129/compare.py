import os
from PIL import Image,ImageDraw,ImageFont
f=ImageFont.truetype('/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc',22)
os.makedirs('compare',exist_ok=True)
names=sorted({n.rsplit('-',1)[0] for n in os.listdir('after') if n.endswith('.png')})
for w in [360,390,430]:
  for n in names:
    a=f'before/{n}-{w}.png';b=f'after/{n}-{w}.png'
    if not(os.path.exists(a) and os.path.exists(b)):continue
    A,B=Image.open(a),Image.open(b);H=max(A.size[1],B.size[1])+50;W=A.size[0]
    s=Image.new('RGB',(W*2+30,H),'white');d=ImageDraw.Draw(s)
    s.paste(A,(0,50));s.paste(B,(W+30,50));d.text((10,10),f'변경 전 · {n} · {w}px',fill='#555',font=f);d.text((W+40,10),f'변경 후 · {n} · {w}px',fill='#0a5bd3',font=f)
    s.save(f'compare/{n}-{w}.png')
print(len(os.listdir('compare')))
