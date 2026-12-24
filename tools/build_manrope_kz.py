"""Собирает файлы app/static/fonts/manrope-kz-*.woff2.

В бесплатном Manrope (лицензия OFL) нет букв ә, ғ, қ, ң, ұ и знака ₸.
Скрипт дорисовывает их из деталей самого шрифта. Сайту он не нужен:
запускается руками, только если шрифт понадобится пересобрать.

Нужны fonttools и brotli (в requirements.txt их нет намеренно) и исходник
Manrope[wght].ttf из github.com/google/fonts, папка ofl/manrope:

    python3 tools/build_manrope_kz.py Manrope.ttf app/static/fonts
"""
import sys
from fontTools.ttLib import TTFont
from fontTools.varLib import instancer
from fontTools.pens.ttGlyphPen import TTGlyphPen
from fontTools.pens.recordingPen import DecomposingRecordingPen
from fontTools.pens.transformPen import TransformPen
from fontTools import subset
src,out=sys.argv[1:3]
def inst(w):return instancer.instantiateVariableFont(TTFont(src),{'wght':w})
for W in (400,600,700,800):
    f=inst(W);c=f.getBestCmap();g=f['glyf'];gs=f.getGlyphSet();hm=f['hmtx']
    X=lambda ch:(g[c[ord(ch)]].xMin,g[c[ord(ch)]].yMin,g[c[ord(ch)]].xMax,g[c[ord(ch)]].yMax)
    stem=X('l')[2]-X('l')[0]
    co=g[c[ord('т')]].getCoordinates(g)[0];bar=1080-min(y for x,y in co if y>500)
    CO=g[c[ord('Т')]].getCoordinates(g)[0];BAR=1440-min(y for x,y in CO if y>700)
    tail_y=X('ц')[1];tail_top=sorted({round(y) for x,y in g[c[ord('ц')]].getCoordinates(g)[0] if 60<y<400})[0]
    ext=X('ц')[2]-sorted({round(x) for x,y in g[c[ord('ц')]].getCoordinates(g)[0]})[-2] 
    new={}
    def add(ch,base,rects,adv,scale=None,srcf=None):
        p=TTGlyphPen(None);G=srcf or f
        if base:
            r=DecomposingRecordingPen(G.getGlyphSet());G.getGlyphSet()[G.getBestCmap()[ord(base)]].draw(r)
            r.replay(TransformPen(p,(scale,0,0,scale,0,0)) if scale else p)
        for x0,y0,x1,y1 in rects:
            p.moveTo((x0,y0));p.lineTo((x0,y1));p.lineTo((x1,y1));p.lineTo((x1,y0));p.closePath()
        new[ch]=(p.glyph(),round(adv))
    A=lambda ch:hm[c[ord(ch)]][0]
    add('ә','ə',[],A('ə'))
    s=1470/1140;lo=max(200,W-{400:110,600:150,700:165,800:180}[W])
    lf=inst(lo);add('Ә','ə',[],A('ə')*s*lf['hmtx'][lf.getBestCmap()[ord('ə')]][0]/A('ə'),s,lf)
    for a,b,y,t in(('ғ','г',500,bar),('Ғ','Г',660,BAR)):
        x0,_,x1,_=X(b);t=t*.92;add(a,b,[(x0-110,y-t/2,x0+(x1-x0)*.72,y+t/2)],A(b)) 
    for a,b in(('қ','к'),('Қ','К')):
        x1=X(b)[2]+45;add(a,b,[(x1-stem-60,0,x1,tail_top),(x1-stem,tail_y,x1,tail_top)],x1+25)
    for a,b in(('ң','н'),('Ң','Н')):
        x=X(b)[2];x1=x+stem*.45+150;add(a,b,[(x-stem,0,x1,tail_top),(x1-stem,tail_y,x1,tail_top)],x1+25)
    for a,b,y,t,h in(('ұ','ү',-60,bar,300),('Ұ','Ү',330,BAR,330)):
        m=A(b)/2;t=t*.85;add(a,b,[(m-h,y-t/2,m+h,y+t/2)],A(b))
    x0,_,x1,_=X('Т');m=(x0+x1)/2;gap=max(95,BAR*.75);y2=1440-BAR-gap
    add('₸',None,[(x0,1440-BAR,x1,1440),(x0,y2-BAR,x1,y2),(m-stem/2,0,m+stem/2,y2)],A('Т'))
    order=f.getGlyphOrder()[:]
    for ch,(gl,adv) in new.items():
        n='uni%04X.kz'%ord(ch) if 'uni%04X'%ord(ch) in order else 'uni%04X'%ord(ch)
        f.setGlyphOrder(f.getGlyphOrder()+[n]) if n not in f.getGlyphOrder() else None
        g.glyphs[n]=gl;g.glyphOrder=f.getGlyphOrder();gl.recalcBounds(g);hm[n]=(adv,gl.xMin)
        for t in f['cmap'].tables:
            if t.isUnicode():t.cmap[ord(ch)]=n
    for r in f['name'].names:
        if r.nameID in(1,4,16):r.string='Manrope KZ'
        if r.nameID==6:r.string='ManropeKZ-%d'%W
    f['OS/2'].usWeightClass=W
    o=subset.Options();o.flavor='woff2';o.layout_features=['*'];o.name_IDs=['*'];o.notdef_outline=True
    sb=subset.Subsetter(o);sb.populate(unicodes=[*range(0x20,0x17f),*range(0x400,0x530),0x1c7,*range(0x2010,0x2027),0x2030,0x2039,0x203a,0x20b8,0x20bd,0x2116,0x2122,0x2190,0x2191,0x2192,0x2193,0x2212,0x2605,0x2606,0x2713,0xd7]);sb.subset(f)
    f.flavor='woff2';f.save(f'{out}/manrope-kz-{W}.woff2');print(W,stem,bar,tail_y,tail_top)
