"""A4 vector typesetting. Coordinates are points measured from the top."""
from functools import lru_cache
from io import BytesIO
from math import sin
from pathlib import Path
from threading import RLock

from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import A4
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas
from reportlab.lib.utils import simpleSplit

W,H = A4
L,R = 45, W-45
B,E,K,T,P,D,F,G,A,N = map(HexColor, ("#1645DE","#315EFF","#121419","#26354A","#EFF3FE","#BBC9E2","#FFFFFF","#15803D","#B45309","#DC2626"))
LIGHT = HexColor("#91A9FF")
LOCK = RLock()
NA = "Not available"


@lru_cache(maxsize=1)
def fonts():
    for name, weight in zip("rmsb", ["Regular","Medium","SemiBold","Bold"]):
        pdfmetrics.registerFont(TTFont("LA"+name, str(Path(__file__).parent / "fonts" / (weight+".ttf"))))


@lru_cache(maxsize=2)
def waves(back):
    return [[(x, 566+3.25*i-0.36*(x-300)+48*sin(x/68+i*.059)+13*sin(x/119-i*.08))
             for x in range(-5,610,5)] for i in range(54)]


def wrap(value,width,size=12,font="r"):
    result = []
    for line in simpleSplit(str(value or NA), "LA"+font, size, width):
        while pdfmetrics.stringWidth(line,"LA"+font,size)>width:
            end = min(len(line),int(width/size*2))
            while pdfmetrics.stringWidth(line[:end],"LA"+font,size)>width:
                end -= 1
            result.append(line[:end])
            line = line[end:]
        result.append(line)
    return result or [NA]


class Report:
    category = "CREDIT & REPAYMENT ANALYSIS"
    cover_lines = ("Loan", "Assessment", "Report")
    closing = ("Review the terms", "before signing.", "Keep this assessment with your loan records.")

    def __init__(self,stamp):
        fonts()
        self.buf = BytesIO()
        self.c = Canvas(self.buf,pagesize=A4,pageCompression=1)
        self.c.setTitle("Loan Assessment Report")
        self.c.setAuthor("Loan Advisor")
        self.stamp, self.count = stamp,0

    def text(self,x,y,v,size=12,font="r",color=T,align="left"):
        c = self.c
        c.setFillColor(color)
        c.setFont("LA"+font,size)
        {"left":c.drawString,"right":c.drawRightString,"center":c.drawCentredString}[align](x,H-y,str(v))

    def rect(self,x,y,w,h,color):
        self.c.setFillColor(color)
        self.c.rect(x,H-y-h,w,h,fill=1,stroke=0)

    def line(self,x,y,u,v,color=D,width=.8):
        self.c.setStrokeColor(color)
        self.c.setLineWidth(width)
        self.c.line(x,H-y,u,H-v)

    def dot(self,x,y,r,color):
        self.c.setFillColor(color)
        self.c.circle(x,H-y,r,stroke=0,fill=1)

    def start(self,dark=False):
        if self.count:
            if self.count > 1:
                self.line(L,781,R,781)
                self.text(L,803,"CONFIDENTIAL    /    LOAN ADVISOR    /    "+self.stamp.upper(),9,"s")
                self.text(R-20,803,f"{self.count:02}   /",10,"b",B,"right")
                self.c.doForm("total")
            self.c.showPage()
        self.count += 1

        if dark:
            self.rect(0,0,W,H,K)
        for i in range(3):
            self.rect(L+i*8,53-4*i,6,8+4*i,LIGHT if dark else B)
        self.text(L+30,61,"Loan Advisor",15,"b",F if dark else K)
        self.text(R,59,self.category,10,"s",LIGHT if dark else B,"right")
        if not dark:
            self.line(L,78,R,78)
            self.rect(R+36,115+35*(self.count%14),10,68,B)

    def page(self,title,subtitle):
        self.current = (title,subtitle)
        self.start()
        self.text(L,133,title,30,"b",K)
        self.y = 146
        self.para(subtitle,12)

    def ensure(self,height):
        if self.y + height > 764:
            self.page(self.current[0],"Continued")

    def para(self,v,size=13,color=T):
        for line in wrap(v,R-L,size):
            self.ensure(size*1.45)
            self.text(L,self.y+size,line,size,"r",color)
            self.y += size*1.45
        self.y += 10

    def heading(self,v):
        self.ensure(86)
        self.y += 23
        self.text(L,self.y,v,16,"b",B)
        self.line(L,self.y+10,R,self.y+10)
        self.y += 18

    def row(self,label,value):
        left = wrap(label,205,12)
        right = wrap(value if value is not None else NA,282,12,"s")
        height = max(len(left),len(right))*16+11
        self.ensure(min(height,555))
        for i in range(max(len(left),len(right))):
            self.ensure(22)
            if i < len(left):
                self.text(L,self.y+15,left[i])
            if i < len(right):
                self.text(R,self.y+15,right[i],12,"s",K,"right")
            self.y += 16
        self.y += 11
        self.line(L,self.y-3,R,self.y-3)

    def panel(self,left,right):
        self.y += 7
        self.rect(L,self.y,R-L,94,B)
        for (label,v),x,align in [(left,L+16,"left"),(right,R-16,"right")]:
            self.text(x,self.y+26,label.upper(),11,"s",F,align)
            self.text(x,self.y+70,v,26,"b",F,align)
        self.y += 110

    def cover(self,amount,months,name,ref,back=False):
        self.start(True)
        c = self.c
        c.saveState()
        clip = c.beginPath()
        clip.rect(0,0,W,H)
        c.clipPath(clip,stroke=0)
        if back:
            c.translate(0,14)
            c.scale(1,.65)
        for i,points in enumerate(waves(back)):
            path = c.beginPath()
            path.moveTo(points[0][0], H-points[0][1])
            for x,y in points[1:]:
                path.lineTo(x,H-y)
            c.setStrokeColorRGB(.18+.45*(1-i/54),.35+.38*(1-i/54),1)
            c.setLineWidth(1.15)
            c.drawPath(path)
        c.restoreState()
        if back:
            self.text(W/2,305,"NEXT STEPS",12,"s",LIGHT,"center")
            self.text(W/2,358,self.closing[0],34,"b",F,"center")
            self.text(W/2,402,self.closing[1],34,"b",F,"center")
            self.text(W/2,451,self.closing[2],14,"m",LIGHT,"center")
            self.text(W/2,488,ref,11,"s",F,"center")
        else:
            c.saveState()
            obj = c.beginText(L,H-181)
            obj.setTextRenderMode(7)
            for title in self.cover_lines:
                width = pdfmetrics.stringWidth(title, "LAb", 62)
                obj.setFont("LAb", 62 * min(1, (R-L)/width), 68)
                obj.textLine(title)
            c.drawText(obj)
            c.linearGradient(L,H-145,R,H-310,[HexColor("#AEC3FF"),HexColor("#5983FF"),E])
            c.restoreState()
            self.text(L,369,amount+"   /   "+months,18,"s",F)
            for i,line in enumerate(wrap(name,R-L,14,"m")[:2]):
                self.text(L,400+i*19,line,14,"m",LIGHT)
        self.rect(0,765,W,78,B)
        self.text(L,809,"CONFIDENTIAL    /    LOAN ADVISOR",10,"b",F)
        self.text(R,809,self.stamp,11,"m",F,"right")

    def finish(self):
        self.c.showPage()
        self.c.beginForm("total")
        self.text(R,803,f"{self.count:02}",10,"b",B,"right")
        self.c.endForm()
        self.c.save()
        return self.buf.getvalue()
