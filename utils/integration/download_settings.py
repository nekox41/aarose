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
            modes={'默认 GitHub 加速（不使用系统代理）':'accelerated','自定义代理（不使用加速节点）':'custom','直接连接 GitHub（不加速）':'direct'}
            current=get_config_option('Downloads','proxy_mode','accelerated')
            mode=tk.StringVar(value=next((label for label,key in modes.items() if key==current),'默认 GitHub 加速（不使用系统代理）'))
            url=tk.StringVar(value=get_config_option('Downloads','proxy_url',''))
            ttk.Label(frame,text='代理模式：').grid(row=0,columnspan=2,sticky='w')
            ttk.Combobox(frame,textvariable=mode,values=list(modes),state='readonly').grid(row=1,columnspan=2,sticky='ew')
            ttk.Label(frame,text='代理地址（HTTP / SOCKS5）：').grid(row=2,column=0,sticky='w')
            ttk.Entry(frame,textvariable=url,width=42,show='*').grid(row=2,column=1)
            status=tk.StringVar(value='默认通过 github.akams.cn 项目节点加速 GitHub，不读取系统代理；指定代理后直接通过代理下载。下载目录与缓存数量在客户端设置中修改。')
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
                from utils.download.network_setup import proxy_profile,mark_connection_tested
                tested_profile=proxy_profile()
                from utils.download.network_route import _pool
                _pool.reset_failures()
                results=[]
                def work():
                    try:
                        cache.initialize(notify=False)
                        if cache.rate:mark_connection_tested(tested_profile)
                        results.append('当前下载线路测速：皮肤用时 %.2f 秒；中位大小皮肤预计 %.2f 秒。超过等待上限时建议指定代理（仅估算）。'%(cache.sample_seconds,cache.estimate_seconds) if cache.rate else '测速未通过。建议检查代理地址，或启用代理后重试。')
                    except Exception:
                        results.append('测速失败。请检查网络和代理设置。')
                threading.Thread(target=work,daemon=True).start()
                def poll():
                    if results:status.set(results[0]);button.configure(state='normal')
                    else:root.after(100,poll)
                root.after(100,poll)
            ttk.Button(frame,text='保存',command=save).grid(row=6,column=0)
            button=ttk.Button(frame,text='保存并测试 GitHub 下载',command=test);button.grid(row=6,column=1)
            def update_data():
                from utils.download.network_setup import network_ready,update_base_data
                if not network_ready():
                    status.set('请先保存代理设置并成功测速，再更新基础数据。');return
                update_button.configure(state='disabled');status.set('正在后台更新基础哈希数据，可继续使用随包数据…')
                updates=[];complete=[]
                def download():
                    try:
                        changed=update_base_data(lambda message:updates.append(message))
                        complete.append('基础哈希已更新。' if changed else '检查完成；继续使用现有哈希。未更新时可查看日志。')
                    except Exception:complete.append('基础数据更新失败，保留现有数据，请检查网络或日志。')
                threading.Thread(target=download,daemon=True,name='BaseDataUpdate').start()
                def poll_update():
                    if complete:status.set(complete[0]);update_button.configure(state='normal')
                    else:
                        if updates:status.set('基础数据更新：'+updates[-1])
                        root.after(100,poll_update)
                root.after(100,poll_update)
            update_button=ttk.Button(frame,text='测速后更新基础数据（可选）',command=update_data)
            update_button.grid(row=7,columnspan=2,sticky='ew',pady=8)
            root.mainloop()
        finally:_window_lock.release()
    threading.Thread(target=run,daemon=True,name='DownloadSettings').start()
