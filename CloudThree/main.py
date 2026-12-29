"""Cloud Three – Windows 64-bit, Python 3.13. Double-click Start.cmd."""
from __future__ import annotations

import os
import sys
from pathlib import Path

# Launcher uses -I -S -B. Do not resolve imports from the user's current folder.
sys.path.append(str(Path(__file__).resolve().parent))
import queue
import gc
import threading
import tkinter as tk
from tkinter import messagebox, ttk
from datetime import datetime
import time

import access
import deps
import cloud
import engine
from wire import Row


NAVY="#122941"
INK="#182F43"
MUTE="#475F72"
BG="#F1F5F8"
WHITE="#FFFFFF"
AQUA="#006A61"
PALE="#E2F4EE"
RED="#992D34"
AMBER="#894600"
DIM="#D5DEE6"

def txt(box, text, size=11, color=INK, bold=False, **kw):
    return tk.Label(box, text=text, bg=kw.pop("bg",box["bg"]), fg=color, anchor="w",
                    font=("Microsoft JhengHei UI",-size,"bold" if bold else "normal"),
                    justify="left", **kw)


def btn(box, text, fn, accent=AQUA, plain=False):
    return tk.Button(box, text=text, command=fn, bg=WHITE if plain else accent,
                     activebackground="#E5EDF3" if plain else NAVY,
                     activeforeground=INK if plain else WHITE, fg=accent if plain else WHITE,
                     disabledforeground="#8796A6", padx=15, pady=8, borderwidth=0,
                     highlightthickness=1, relief="flat", cursor="hand2",
                     font=("Microsoft JhengHei UI",-14,"bold"))


def chk(parent, text, var, fn, color=INK):
    return tk.Checkbutton(parent, text=text, variable=var, command=fn, anchor="w",
                          bg=parent["bg"], activebackground=parent["bg"],
                          fg=color, selectcolor=WHITE, justify="left", cursor="hand2",
                          font=("Microsoft JhengHei UI",-14,"bold"), padx=2)


class Example:
    """Offline, in-memory example; never constructs a network client."""
    account = "offline"
    def __init__(self):
        self.example = {}
        ids = (engine.SAMPLE_ID,) + tuple(f"00000000-0000-4000-8000-{n:012d}" for n in (101,102,103))
        for i, (title, date) in enumerate(engine.SAMPLE_ROWS + (("範例保留項目","2001-01-04 13:00"),)):
            stamp=int(datetime.strptime(date,"%Y-%m-%d %H:%M").replace(tzinfo=engine.TPE).timestamp())
            self.example[ids[i]] = Row(ids[i],title,stamp-20,stamp,i!=1,
                                       "demo","user",ids[i],status="idle")

    def page(self, archived, cursor):
        return [x for x in self.example.values() if x.archived == archived], ""

    def read(self, key):
        if key not in self.example:
            raise cloud.MissingRow("模擬資料不存在")
        return self.example[key]

    def delete_one(self,row,permission):
        if row not in permission.rows or self.account != permission.account:
            raise access.Stop("範例資料核對失敗。")
        del self.example[row.id]


class App:
    def __init__(self, root):
        self.root = root
        root.title("Cloud Three   ｜   指定對話管理")
        root.configure(bg=BG)
        root.minsize(790,535)
        root.geometry(f"960x{min(798,root.winfo_screenheight()-90)}")
        root.protocol("WM_DELETE_WINDOW",self.close)
        root.option_add("*Font", ("Microsoft JhengHei UI",-14))
        self.jobs = queue.Queue()
        self.cancel = threading.Event()
        self.busy = self.writing = self.closing = self.demo = False
        self.remote = self.review = None
        self.checks = [tk.BooleanVar() for _ in range(3)]
        self.links = [tk.StringVar() for _ in range(3)]
        self.link_entries = []
        self.ack = tk.BooleanVar()
        self.phrase = tk.StringVar()
        self.login_label = "尚未登入"
        self.progress_labels = []
        self._ui()
        self.idle_screen()
        root.after(100,self.poll)

    def _ui(self):
        top=tk.Frame(self.root, bg=NAVY,padx=24,pady=15)
        top.pack(fill="x")
        txt(top,"Cloud Three",23,WHITE,True).pack(side="left")
        txt(top,"  /  指定對話管理",16,"#BFD2E5").pack(side="left",padx=8)
        self.mode=txt(top,"未連線",14,"#8FE3CD",True)
        self.mode.pack(side="right")

        foot=tk.Frame(self.root,bg=WHITE,padx=22,pady=14)
        foot.pack(side="bottom",fill="x")
        self.go=btn(foot,"登入並唯讀掃描",self.connect)
        self.go.pack(side="right",padx=(10,0))
        self.stop_btn=btn(foot,"停止",self.stop,RED,True)
        self.back=btn(foot,"離線演練",self.offline,NAVY,True)
        self.back.pack(side="right",padx=(8,0))
        self.ticker=txt(foot,"",13,MUTE,wraplength=350)
        self.ticker.pack(side="left",fill="x",expand=True)

        bl=tk.Frame(self.root,bg=BG,padx=23,pady=13)
        bl.pack(fill="x")
        self.head=txt(bl,"",19,INK,True)
        self.head.pack(anchor="w")
        self.info=txt(bl,"",14,MUTE,wraplength=745)
        self.info.pack(anchor="w",pady=(4,0))

        main=tk.Frame(self.root,bg=BG)
        main.pack(fill="both",expand=True,padx=(23,8))
        self.canvas=tk.Canvas(main,bg=BG,bd=0,highlightthickness=0)
        bar=ttk.Scrollbar(main,orient="vertical",command=self.canvas.yview)
        bar.pack(side="right",fill="y")
        self.canvas.pack(side="left",fill="both",expand=True)
        self.canvas.configure(yscrollcommand=bar.set)
        self.area=tk.Frame(self.canvas,bg=BG)
        self.box=self.canvas.create_window((0,0),window=self.area,anchor="nw")
        self.area.bind("<Configure>",lambda e:self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>",lambda e:self.canvas.itemconfigure(self.box,width=e.width))
        def wheel(event):
            if self.area.winfo_height()>self.canvas.winfo_height():
                self.canvas.yview_scroll(-int(event.delta/120),"units")
        self.root.bind_all("<MouseWheel>",wheel)

    def clean(self):
        self.target_fields=[]
        self.progress_labels=[]
        self.link_entries=[]
        for obj in self.area.winfo_children():
            obj.destroy()
        self.canvas.yview_moveto(0)
        self.phrase.set("")
        self.ack.set(False)
        for var in self.checks: var.set(False)
        for var in self.links: var.set("")

    def card(self,bg=WHITE):
        c=tk.Frame(self.area,bg=bg,padx=17,pady=11,highlightbackground=DIM,highlightthickness=1)
        c.pack(fill="x",pady=(0,9))
        return c

    def heading(self,title,subtitle,mode):
        self.head.configure(text=title)
        self.info.configure(text=subtitle)
        self.mode.configure(text=mode)

    def status(self,text,colour=MUTE):
        self.ticker.configure(text=text,fg=colour)

    def idle_screen(self):
        self.review=self.remote=None
        self.login_label="尚未登入"
        self.demo=False
        self.clean()
        self.heading("先指定三筆對話，再登入核對",
            "資料只供本次使用。離線演練使用虛構資料，無需填表。時間以台北時間為準。","01   /   唯讀掃描")
        c=self.card()
        c.columnconfigure(1, weight=3)
        c.columnconfigure(3, weight=4)
        for col, header in enumerate(("項目","完整對話標題","原更新時間","原對話私人網址")):
            txt(c,header,14,INK,True).grid(row=0,column=col,sticky="w",padx=5,pady=3)
        self.target_fields=[]
        for i in range(3):
            txt(c,f"{i+1:02d}",14,AQUA,True).grid(row=i+1,column=0,padx=5)
            line=[]
            for col,width in enumerate((19,19,24),1):
                entry=ttk.Entry(c,width=width,font=("Microsoft JhengHei UI",-14))
                entry.grid(row=i+1,column=col,sticky="ew",padx=5,pady=5,ipady=4)
                line.append(entry)
            self.target_fields.append(tuple(line))
        txt(c,"時間格式為 YYYY-MM-DD HH:MM。第一筆必填私人網址，其餘兩筆可選填。"
              "請從原對話複製，不要自行拼接或使用分享連結。",13,MUTE,wraplength=675).grid(
                  row=4,column=0,columnspan=4,sticky="w",padx=5,pady=5)
        c=self.card()
        txt(c,"帳戶與連線",16,INK,True).pack(anchor="w")
        for line in ("首次使用會先徵求同意，再從 GitHub 和 PyPI 下載固定版本元件並檢查 SHA-256。",
                     "透過官方 Codex 程式另開瀏覽器登入，授權只供本次使用。工具不讀既有 Cookie 或登入檔。",
                     "使用當次授權連線至 codex-cloud-backend.chatgpt.com，不將對話或登入資料寫入報表。"):
            txt(c,line,14,MUTE,wraplength=684).pack(anchor="w",pady=(5,0))
        c=self.card("#FFF4E3")
        txt(c,"刪除功能屬實驗性質",16,AMBER,True).pack(anchor="w")
        txt(c,"雲端刪除介面尚無官方支援保證。工具僅對核對過的 UUID 逐筆送出請求，"
              "會檢查可見分支，但無法排除服務端未列出的關聯。若無法確認有無附屬對話，請只做唯讀掃描。"
              "刪除無法復原，也沒有整批回復功能。",14,AMBER,wraplength=684).pack(anchor="w",pady=(5,1))
        self.go.configure(text="登入並唯讀掃描",state="normal",bg=AQUA,command=self.connect)
        self.back.configure(text="離線演練",state="normal",command=self.offline)
        self.status("尚未連線。離線演練不會開啟登入頁。")

    def post(self,key,*args):
        self.jobs.put((key,args))

    def run(self,job,write=False):
        if self.busy: return
        self.cancel.clear()
        self.busy=True
        self.writing=write
        self.go.configure(state="disabled")
        self.back.configure(state="disabled")
        self.stop_btn.pack(side="right",padx=(5,0))
        self.stop_btn.configure(text="停止後續" if write else "停止",state="normal")
        def runner():
            try:
                result=job()
                self.post("finish",result)
            except Exception as e:
                why=str(e) if isinstance(e,(deps.Missing,deps.SetupError)) else engine.friendly(e)
                self.post("failure",why)
        gc.collect()
        self.worker=threading.Thread(target=runner,daemon=False)
        self.worker.start()

    def log(self,value):
        self.post("status",value)

    def poll(self):
        while not self.jobs.empty():
            key,args=self.jobs.get()
            if key=="status":
                if not self.cancel.is_set(): self.status(args[0])
            elif key=="progress":
                self.progress_labels[args[0]].configure(text=args[1],fg=AQUA)
            else:
                self.worker.join()
                self.worker=None
                self.busy=False
                self.writing=False
                self.stop_btn.pack_forget()
                if key=="failure":
                    self.idle_screen()
                    self.status("未完成，已停止。",RED)
                    if not self.closing:
                        messagebox.showwarning("已停止",args[0],parent=self.root)
                elif isinstance(args[0],engine.Report):
                    self.show_report(args[0])
                elif not self.cancel.is_set():
                    self.remote,self.review,self.login_label=args[0]
                    self.display()
                else: self.idle_screen()
                if self.closing and not isinstance(args[0],engine.Report):
                    self.root.destroy()
                    return
                self.closing=False
        if not self.busy and self.review and time.monotonic()>=self.review.until:
            self.go.configure(state="disabled")
            self.status("掃描已逾 10 分鐘，請重新登入核對。",RED)
        self.root.after(120,self.poll)

    def stop(self):
        self.cancel.set()
        self.stop_btn.configure(state="disabled")
        self.status("停止後續操作，等待本次請求結束。",AMBER)

    def close(self):
        if self.busy:
            self.closing=True
            self.stop()
        else:
            self.remote=self.review=None
            self.root.destroy()

    def connect(self):
        try:
            selection=engine.from_inputs(tuple(tuple(entry.get() for entry in row)
                                               for row in self.target_fields))
        except access.Stop as exc:
            self.status(str(exc),RED)
            return
        answer=messagebox.askokcancel("唯讀掃描與登入授權",
            "如果本機沒有已驗證的元件，將下載 OpenAI Codex CLI 0.180.0、grpcio 1.76.0 及 typing_extensions 4.15.0，存放於個人應用程式快取。\n\n"
            "同意後會在預設瀏覽器開啟官方登入頁，讓本工具使用這次專屬授權讀取雲端對話資料。"
            "此授權也能在你稍後明確確認時送出刪除請求。此步驟不會刪除。\n\n"
            "請選擇與原對話相同的個人帳戶與工作區。",default="cancel",parent=self.root)
        if not answer: return
        self.clean()
        self.heading("正在核對本次指定的三筆對話","登入期間請保留本視窗。","01   /   唯讀掃描")
        self.demo=False
        def work():
            self.log("準備登入元件…")
            exe=deps.ensure(self.log,True)
            if self.cancel.is_set(): raise access.Stop("已取消。")
            self.log("啟動隔離的登入程序…")
            auth=access.login(exe,self.log,self.cancel)
            if self.cancel.is_set(): raise access.Stop("已取消。")
            remote=cloud.Cloud(auth)
            return remote,engine.scan(remote,self.log,self.cancel,selection),auth.label
        self.run(work)

    def offline(self):
        self.clean()
        self.demo=True
        def fake():
            remote=Example()
            return remote,engine.scan(remote,self.log,self.cancel,engine.DEMO),"離線範例   •   無帳戶連線   •   UUID 僅作演練"
        self.run(fake)

    def display(self):
        r=self.review
        self.clean()
        self.heading("逐筆核對名稱、時間與 UUID" if not self.demo else "離線演練   /   模擬清單",
            self.login_label+f"   ｜   本次看見 {len(r.before)} 筆，時間為台北時間",
            "02   /   核對清單" if not self.demo else "離線   /   不會刪除")
        for i,m in enumerate(r.matches):
            c=self.card()
            line=tk.Frame(c,bg=WHITE)
            line.pack(fill="x")
            b=chk(line,m.title,self.checks[i],self.validate)
            b.configure(wraplength=525,justify="left")
            b.pack(side="left")
            if self.demo: b.configure(text=m.title+"  ·  範例")
            if not r.ready: b.configure(state="disabled")
            tag = m.issue or ("需核對原網址" if m.need_link else ("已封存" if m.row.archived else "未封存"))
            result=txt(line,tag,14,RED if m.issue else AMBER if m.need_link else AQUA,True)
            result.pack(side="right")
            self.progress_labels.append(result)
            if m.row:
                detail=tk.Frame(c,bg=WHITE)
                detail.pack(fill="x",pady=(3,0))
                tk.Label(detail,text=m.row.id,fg=INK,bg=WHITE,font=("Consolas",-15)).pack(side="left")
                txt(detail,"更新  "+engine.minute(m.row.updated)+"   •   "+("已封存" if m.row.archived else "未封存"),13,MUTE).pack(side="right")
                if m.need_link and not m.issue:
                    extra=tk.Frame(c,bg=WHITE)
                    extra.pack(fill="x",pady=(6,0))
                    txt(extra,"時間已變動，貼上原對話網址",13,AMBER,True).pack(side="left",padx=(0,9))
                    entry=ttk.Entry(extra,textvariable=self.links[i],font=("Consolas",-13))
                    entry.pack(side="left",fill="x",expand=True)
                    entry.bind("<KeyRelease>",lambda event:self.validate())
                    entry.bind("<<Paste>>",lambda event:self.root.after_idle(self.validate))
                    self.link_entries.append(entry)
        if r.ready:
            c=self.card("#FFF4E3")
            txt(c,"每次只送出一個 UUID。被拒絕或結果不明就停，已完成的操作無法回復。",14,AMBER,True,wraplength=675).pack(anchor="w")
            txt(c,"雲端可能不列出所有關聯。只要不確定是否有附屬對話，就不要確認。",14,AMBER,wraplength=675).pack(anchor="w",pady=3)
            chk(c,"我已確認這三筆沒有附屬對話，了解刪除無法復原。",self.ack,self.validate,AMBER).pack(anchor="w")
            line=tk.Frame(c,bg=c["bg"])
            line.pack(fill="x",pady=5)
            txt(line,"請輸入「"+engine.PHRASE+"」",14,INK,True).pack(side="left",padx=(0,9))
            t=ttk.Entry(line,textvariable=self.phrase,width=22,font=("Microsoft JhengHei UI",-15))
            t.pack(side="left")
            t.bind("<KeyRelease>",lambda event:self.validate())
            t.bind("<<Paste>>",lambda event:self.root.after_idle(self.validate))
            self.status("等待核對，尚未送出任何刪除請求。")
        else:
            c=self.card("#FFF4E3")
            txt(c,"未通過全部核對，刪除已鎖定。請確認是否使用原帳戶，勿重新命名或取消封存。",14,AMBER,True,wraplength=685).pack(anchor="w")
            self.status("只有完整核對三筆才能繼續。",RED)
        self.back.configure(text="清空並返回",state="normal",command=self.idle_screen)
        self.go.configure(text="模擬確認" if self.demo else "檢視最後確認",bg=RED,command=self.execute,state="disabled")
        self.validate()

    def proof(self):
        return engine.approve(self.review,[x.get() for x in self.checks],
            [x.get().strip() for x in self.links],self.phrase.get(),self.ack.get())

    def validate(self):
        if not self.review or self.busy: return
        try:
            self.proof()
            self.go.configure(state="normal")
            self.status("僅限這三筆。下一步仍有確認視窗。",AQUA)
        except access.Stop as e:
            self.go.configure(state="disabled")
            if self.review.ready: self.status(str(e),AMBER)

    def execute(self):
        try: proof=self.proof()
        except access.Stop as e:
            self.status(str(e),RED)
            return
        names="\n".join(f"{r.title}   •   {r.id}" for r in proof.rows)
        prompt = ("離線模擬，不會連到任何帳戶。" if self.demo else
                  "確認依序永久刪除下列三筆？此動作無法復原，也無法保證伺服器不會連帶處理未列出的附屬對話。")
        if not messagebox.askyesno("離線演練" if self.demo else "最後確認",
               prompt+"\n\n"+self.login_label+"\n\n"+names+"\n\n若工作區、名稱或 UUID 有疑慮，請選「否」。",
               icon="warning",default="no",parent=self.root):
            self.ack.set(False)
            self.phrase.set("")
            self.validate()
            return
        if time.monotonic() >= proof.until:
            self.status("確認已逾時，請重新掃描。",RED)
            return
        self.heading("正在核對每一步的變更",self.login_label,"03   /   演練" if self.demo else "03   /   執行與驗證")
        def lock(node):
            for ch in node.winfo_children():
                if isinstance(ch,(tk.Checkbutton,ttk.Entry)): ch.configure(state="disabled")
                else: lock(ch)
        lock(self.area)
        remote=self.remote
        self.run(lambda:engine.execute(remote,proof,self.log,self.cancel,
            lambda i,s:self.post("progress",i,s)),write=True)

    def show_report(self,report):
        names=tuple(match.title for match in self.review.matches)
        was_demo=self.demo
        self.remote=self.review=None
        self.clean()
        ok=len(report.completed)==3
        self.heading("演練結束，未變更帳戶" if was_demo else
            ("已核對移除三筆" if ok else "已停下，請核對結果"),
            "此頁只在本次視窗顯示。工具不會自動重試刪除。","離線演練" if was_demo else "結果   /   逐筆狀態")
        c=self.card()
        for name in names:
            tag=("模擬成功" if was_demo else "已核對移除") if name in report.completed else (
                 "結果待核實，勿重送" if name==report.uncertain else "未送出")
            line=tk.Frame(c,bg=WHITE,pady=10)
            line.pack(fill="x")
            txt(line,name,16,INK,True,wraplength=510).pack(side="left")
            txt(line,tag,14,AQUA if name in report.completed else RED,True).pack(side="right")
        c=self.card(PALE if ok else "#FFF4E3")
        txt(c,("離線範例   •   " if was_demo else "")+report.note,15,AQUA if ok else AMBER,True,wraplength=690).pack(anchor="w")
        txt(c,"驗證範圍限於目前帳戶能讀取的清單及單筆查詢，無法查證後端保留副本。",14,MUTE,wraplength=690).pack(anchor="w",pady=5)
        self.status("沒有對真實雲端發出請求。" if was_demo else "本次連線已結束。")
        self.go.configure(text="關閉",state="normal",bg=NAVY,command=self.close)
        self.back.configure(text="返回首頁" if was_demo else "結束本次操作",
                            state="normal",command=self.idle_screen if was_demo else self.close)
        if not was_demo: self.back.pack_forget()


if __name__ == "__main__":
    # No transport diagnostics or per-user TLS overrides are needed by this app.
    for key in list(os.environ):
        if key.upper().startswith(("GRPC_", "SSLKEYLOGFILE")):
            os.environ.pop(key,None)
    root = tk.Tk()
    app = App(root)
    root.mainloop()
