"""Show a single saved setting on the local Windows desktop, never over HTTP."""
import os
from threading import Lock

LABELS = {
    "llm.api_key": "大模型 API Key",
    "embedding.api_key": "文档检索模型 API Key",
    "anysearch.api_key": "AnySearch API Key",
    "amap.key": "高德 Web 服务 Key",
    "amap.sig_private_key": "高德签名私钥",
}
from .vault import AMAP_SLOTS
for i,(key,sig) in enumerate(AMAP_SLOTS,2):
    LABELS["amap."+key]=f"高德 Web 服务 Key {i}"
    LABELS["amap."+sig]=f"高德签名私钥 {i}"
_lock = Lock()


def permitted(host, origin, peer, marker, port):
    return (peer == "127.0.0.1" and host in (f"127.0.0.1:{port}", f"localhost:{port}")
            and origin == f"http://{host}" and marker == "desktop")


def present(field, read):
    if os.name != "nt" or field not in LABELS or not _lock.acquire(False):
        return "unavailable"
    try:
        import tkinter as tk
        window = tk.Tk()
        window.withdraw()
        try:
            window.title("路脉 · 查看密钥")
            window.resizable(False, False)
            window.configure(bg="#f2f7fc")
            window.attributes("-topmost", True)
            window.geometry("530x220+%d+%d" % (max(0,(window.winfo_screenwidth()-530)//2),
                                               max(0,(window.winfo_screenheight()-220)//2)))
            tk.Label(window,text=LABELS[field],font=("Microsoft YaHei UI",14,"bold"),
                     fg="#12365b",bg="#f2f7fc").pack(pady=(21,9))
            label = tk.Label(window,text="确认在本机显示 15 秒？\n请先停止投屏或共享屏幕。",
                             font=("Microsoft YaHei UI",11),wraplength=490,
                             fg="#2d4d6b",bg="#f2f7fc")
            label.pack(fill="x",expand=True)
            bar = tk.Frame(window,bg="#f2f7fc")
            bar.pack(pady=18)
            tk.Button(bar,text="关闭",width=12,command=window.quit).pack(side="left",padx=8)
            def reveal():
                confirm.destroy()
                try:
                    value = read(field)
                    label.configure(text=value or "没有已保存的密钥",font=("Consolas",12))
                except Exception:
                    label.configure(text="无法读取，请使用保存密钥的 Windows 账户。")
                window.after_cancel(expiry)
                window.after(15000,window.quit)
            confirm = tk.Button(bar,text="确认查看",width=12,command=reveal)
            confirm.pack(side="left",padx=8)
            window.protocol("WM_DELETE_WINDOW",window.quit)
            window.bind("<Escape>",lambda event:window.quit())
            expiry=window.after(30000,window.quit)
            window.deiconify()
            window.mainloop()
        finally:
            window.destroy()
        return "closed"
    except Exception:
        return "unavailable"
    finally:
        _lock.release()
