"""Native PDF paths. Normalized health values must come from the assessment."""
from math import cos,sin,pi,ceil
from .report_layout import W,H,L,R,B,K,T,D,P,F,LIGHT,NA,wrap
from .report_math import number,rupees


def stack(p,y,values,height=26):
    total=sum(values)
    x=L
    for v,color in zip(values,(B,LIGHT,D)):
        w=(R-L)*float(v/total) if total else 0
        p.rect(x,y,w,height,color)
        x+=w


def gauge(p,label,value,lo,hi,caption):
    p.heading(label)
    x,y=L+116,p.y+132
    c=p.c
    value=number(value)
    if value is not None and not lo<=value<=hi:
        value=None
    for portion,color in [(1,D),(float((value-lo)/(hi-lo)) if value is not None else 0,B)]:
        if portion:
            c.setLineWidth(16)
            c.setStrokeColor(color)
            c.arc(x-87,H-y-87,x+87,H-y+87,180,-180*portion)
    for i in range(5):
        a=pi*i/4
        p.text(x-110*cos(a),y-110*sin(a)+4,str(lo+(hi-lo)*i//4)+("%" if not lo else ""),10,"s",T,"center")
    if value is not None:
        angle=pi*float((value-lo)/(hi-lo))
        p.line(x,y,x-86*cos(angle),y-86*sin(angle),K,3)
        p.dot(x,y,6,K)
        p.dot(x,y,3,F)
    p.text(L+257,y-76,NA if value is None else (f"{value:.1f}%" if not lo else f"{value:g}"),27,"b",B)
    for i,s in enumerate(wrap(caption,245,12)):
        p.text(L+257,y-48+i*17,s)
    p.y=y+39


def radar(p,values,basis):
    keys=["credit","income","debt","emi","overall"]
    labels=["Credit score","Income stability","Debt burden","EMI affordability","Overall risk"]
    nums=[number(values.get(k)) for k in keys]
    nums=[v if v is not None and 0<=v<=100 else None for v in nums]
    x,y=W/2,323
    def point(i,r):
        return x+r*sin(i*2*pi/5),y-r*cos(i*2*pi/5)
    def poly(coords,fill=False):
        c=p.c
        path=c.beginPath()
        for j,(u,v) in enumerate(coords):
            (path.lineTo if j else path.moveTo)(u,H-v)
        path.close()
        c.saveState()
        c.setStrokeColor(B if fill else D)
        c.setLineWidth(2 if fill else 1)
        if fill:
            c.setFillColor(B)
            c.setFillAlpha(.19)
        c.drawPath(path,stroke=1,fill=int(fill))
        c.restoreState()
    for r in range(24,121,24):
        poly([point(i,r) for i in range(5)])
    for i,label in enumerate(labels):
        p.line(x,y,*point(i,120))
        u,v=point(i,144)
        p.text(u,v+4,label,11,"s",K,["center","left","left","right","right"][i])
    pts=[point(i,float(v)*1.2) for i,v in enumerate(nums) if v is not None]
    if len(pts)==5:
        poly(pts,True)
    for u,v in pts:
        p.dot(u,v,5,F)
        p.dot(u,v,3.7,B)
    p.text(x,478,"Health scale    /    0      20      40      60      80      100     •     Higher is stronger",11,"s",B,"center")
    p.y=502
    p.rect(L,p.y,R-L,28,K)
    for dx,label in zip((8,160,243),("Risk parameter","Rating","Assessment basis")):
        p.text(L+dx,p.y+18,label,11,"s",F)
    p.y+=28
    for i,label in enumerate(["Credit history",*labels[1:4],"Overall risk grade"]):
        lines=wrap(basis.get(keys[i]),252,11)
        p.ensure(16+14*len(lines))
        p.text(L+8,p.y+20,label,11,"m")
        p.text(L+160,p.y+20,f"{nums[i]:.0f} / 100" if nums[i] is not None else "N/A",11,"s",B)
        for j,t in enumerate(lines):
            p.text(L+243,p.y+20+14*j,t,11)
        p.y+=19+14*len(lines)
        p.line(L,p.y,R,p.y)
    p.y+=10
    p.para("A missing indicator is left unscored. The outline requires all five values.",11)


def donut(p,principal,total):
    x,y=L+117,296
    p.dot(x,y,100,LIGHT)
    p.c.setFillColor(B)
    p.c.wedge(x-100,H-y-100,x+100,H-y+100,90,-360*float(principal/total),fill=1,stroke=0)
    p.dot(x,y,73,F)
    label=rupees(total)
    p.text(x,y-1,label,15 if len(label)<15 else 11,"b",K,"center")
    p.text(x,y+19,"Total repayment",11,"m",T,"center")
    for i,(name,v,color) in enumerate([("Principal",principal,B),("Interest",total-principal,LIGHT)]):
        yy=255+80*i
        p.dot(L+268,yy-4,6,color)
        p.text(L+282,yy,f"{name}   /   {v/total:.1%}",13,"s")
        p.text(L+282,yy+30,rupees(v),17,"b",K)
    stack(p,425,[principal,total-principal],15)
    p.y=452
    p.heading("Payment breakdown")
    for j,(key,v) in enumerate([("Component",None),("Principal",principal),("Interest",total-principal),("Total",total)]):
        p.ensure(40)
        values=["Monthly average","Yearly average","Total"] if not j else [rupees(v/p.months),rupees(v*12/p.months),rupees(v)]
        if any(len(s)>18 for s in values):
            p.heading(key)
            for name,s in zip(["Monthly average","Yearly average","Total"],values):
                p.row(name,s)
            continue
        p.text(L,p.y+21,key,11,"s",B if not j else K)
        for xx,s in zip([L+217,L+355,R],values):
            p.text(xx,p.y+21,s,11,"m",B if not j else T,"right")
        p.y+=35
        p.line(L,p.y,R,p.y)
    p.y+=14
    p.para(f"{p.months} instalments. Yearly averages are annualised. The last payment clears any remaining principal.",12)


def balance(p,principal,rows):
    n=len(rows)
    x=L+105
    w=R-x
    def xy(i,v):
        return x+i*w/n,421-210*float(v/principal)
    for i in range(5):
        v=principal*i/4
        _,y=xy(0,v)
        p.line(x,y,R,y)
        label=rupees(v)
        if len(label)>14:
            label=f"₹{v/10000000:.2f} Cr"
        p.text(x-9,y+4,label,11,"m",T,"right")
    prev=xy(0,principal)
    for i,row in enumerate(rows,1):
        pt=xy(i,row.outstanding)
        p.line(*prev,*pt,B,2)
        if not i%12 or i==n:
            p.dot(*pt,3,B)
        prev=pt
    ticks=min(n,6)
    for t in range(ticks+1):
        i=round(n*t/ticks)
        p.text(x+i*w/n,444,i,11,"m",T,"center")
    p.text(x+w/2,467,"Month of repayment",12,"s",K,"center")
    p.y=487
    p.heading("Outstanding principal")
    p.row("Opening balance",rupees(principal))
    for i,row in enumerate(rows,1):
        if i%12==0 or i==n:
            p.row(f"After {i} months",rupees(row.outstanding))
