import sys
from PIL import Image,ImageDraw,ImageFont
out=sys.argv[1];files=sys.argv[2:]
ims=[Image.open(f) for f in files]
s=0.5;W=int(780*s)
H=max(int(i.size[1]*s) for i in ims)+30
sheet=Image.new('RGB',(W*len(ims)+10*(len(ims)-1),H),'white')
d=ImageDraw.Draw(sheet)
try:f=ImageFont.truetype('/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc',16)
except:f=None
for k,(im,fn) in enumerate(zip(ims,files)):
    r=im.resize((W,int(im.size[1]*s)))
    sheet.paste(r,(k*(W+10),30));d.text((k*(W+10)+4,4),fn.split('/')[-1],fill='black',font=f)
sheet.save(out)
