"""Download preferences and a real GitHub skin transfer test."""
import threading
from config import get_config_option, set_config_option

_window_lock=threading.Lock()

def open_download_settings(*_):
    if not _window_lock.acquire(blocking=False): return
    def run():
        import tkinter as tk
        from tkinter import ttk, messagebox
        from utils.download.skin_cache import cache
        try:
            root=tk.Tk();root.title('aarose 代理设置');root.resizable(False,False)
            frame=ttk.Frame(root,padding=16);frame.grid()
            modes={'系统代理':'system','直连（不使用代理）':'direct','自定义代理':'custom'}
            current=get_config_option('Downloads','proxy_mode','system')
            mode=tk.StringVar(value=next((label for label,key in modes.items() if key==current),'系统代理'))
            url=tk.StringVar(value=get_config_option('Downloads','proxy_url',''))
            ttk.Label(frame,text='代理模式：').grid(row=0,columnspan=2,sticky='w')
            ttk.Combobox(frame,textvariable=mode,values=list(modes),state='readonly').grid(row=1,columnspan=2,sticky='ew')
            ttk.Label(frame,text='代理地址（HTTP / SOCKS5）：').grid(row=2,column=0,sticky='w')
            ttk.Entry(frame,textvariable=url,width=42,show='*').grid(row=2,column=1)
            status=tk.StringVar(value='下载目录、缓存数量和等待时间请在客户端 aarose 设置中修改。')
            ttk.Label(frame,textvariable=status,wraplength=520).grid(row=5,columnspan=2,sticky='w',pady=10)
            def save():
                try:
                    if modes[mode.get()]=='custom':
                        from urllib.parse import urlsplit
                        value=urlsplit(url.get())
                        if value.scheme not in ('http','https','socks5','socks5h') or not value.hostname:raise ValueError()
                    for key,value in [('proxy_mode',modes[mode.get()]),('proxy_url',url.get().strip())]:
                        set_config_option('Downloads',key,value)
                    status.set('已保存；新的下载请求立即使用新设置。')
                    return True
                except ValueError:
                    messagebox.showerror('设置无效','请检查代理地址，示例：http://127.0.0.1:7890',parent=root)
                    return False
            def test():
                if not save():return
                button.configure(state='disabled');status.set('正在下载一个实际皮肤进行测试…')
                results=[]
                def work():
                    try:
                        cache.initialize(notify=False)
                        results.append('测试皮肤用时 %.2f 秒；中位大小皮肤预计 %.2f 秒。超过等待上限时建议启用代理（仅估算）。'%(cache.sample_seconds,cache.estimate_seconds) if cache.rate else '测速未通过。建议检查代理地址，或启用代理后重试。')
                    except Exception:
                        results.append('测速失败。请检查网络和代理设置。')
                threading.Thread(target=work,daemon=True).start()
                def poll():
                    if results:status.set(results[0]);button.configure(state='normal')
                    else:root.after(100,poll)
                root.after(100,poll)
            ttk.Button(frame,text='保存',command=save).grid(row=6,column=0)
            button=ttk.Button(frame,text='保存并测试 GitHub 下载',command=test);button.grid(row=6,column=1)
            root.mainloop()
        finally:_window_lock.release()
    threading.Thread(target=run,daemon=True,name='DownloadSettings').start()
