#!/usr/bin/env python3
"""
远程重启电脑控制器 v2.0
独立 GUI 应用，不依赖 OpenClaw
监控指定邮箱，收到特定主题的邮件后执行重启/关机命令

优化：
1. 自动清理 7 天前的日志
2. 只检测新邮件，避免重复执行
3. 界面优化：自动居中、固定大小、合理布局
4. 纯 Python 实现
"""

import tkinter as tk
from tkinter import ttk, messagebox, scrolledtext
import imaplib
import email
import json
import subprocess
import threading
import sys
import os
from datetime import datetime, timedelta
from pathlib import Path
from email.header import decode_header, make_header

# 配置路径
CONFIG_FILE = Path(__file__).parent / 'config.json'
LOG_FILE = Path(__file__).parent / 'logs' / 'controller.log'
STATE_FILE = Path(__file__).parent / 'state.json'  # 记录已处理的邮件

# 默认配置
DEFAULT_CONFIG = {
    "email": {
        "smtp_server": "smtp.qq.com",
        "smtp_port": 465,
        "imap_server": "imap.qq.com",
        "imap_port": 993,
        "from_addr": "",
        "from_name": "RemoteRestart",
        "auth_code": ""
    },
    "remote_commands": {
        "enabled": True,
        "allowed_senders": [],
        "restart_keywords": ["重启电脑", "restart", "reboot", "重启"],
        "shutdown_keywords": ["关机", "shutdown", "关闭电脑"],
        "check_interval": 60,  # 秒
        "require_confirm": False,
        "auto_start": True,  # 启动时自动开始监控
        "log_retention_days": 7,  # 日志保留天数
        "ignore_old_days": 3,  # 忽略 3 天前的邮件
        "delete_after_process": True  # 处理后删除邮件
    },
    "log_file": "./logs/controller.log"
}


class RemoteRestartApp:
    """远程重启控制器 GUI 应用"""
    
    def __init__(self, root):
        self.root = root
        self.root.title("远程重启电脑控制器 v2.1")
        
        # 界面优化：固定窗口大小，不可最大化
        self.root.resizable(False, False)
        self.root.geometry("950x850")
        
        # 窗口居中
        self.center_window()
        
        # 配置
        self.config = self.load_config()
        self.state = self.load_state()
        self.monitoring = False
        self.monitor_thread = None
        
        # 创建界面
        self.create_menu()
        self.create_widgets()
        
        # 加载配置到界面
        self.load_config_to_ui()
        
        # 日志
        self.log("应用程序启动 v2.1")
        
        # 延迟启动自动监控（等 UI 完全加载后）
        if self.config.get('remote_commands', {}).get('auto_start', True):
            self.root.after(1000, self.auto_start_monitoring)
        
        # 延迟清理旧日志（等 UI 完全加载后）
        self.root.after(3000, self.cleanup_old_logs)
    
    def center_window(self):
        """窗口居中"""
        self.root.update_idletasks()
        width = 950
        height = 850
        x = (self.root.winfo_screenwidth() // 2) - (width // 2)
        y = (self.root.winfo_screenheight() // 2) - (height // 2)
        self.root.geometry(f'{width}x{height}+{x}+{y}')
    
    def load_state(self):
        """加载状态（已处理的邮件）"""
        if STATE_FILE.exists():
            try:
                with open(STATE_FILE, 'r', encoding='utf-8') as f:
                    return json.load(f)
            except Exception as e:
                self.log(f"加载状态失败：{e}")
                return {"processed_emails": [], "last_check": None}
        return {"processed_emails": [], "last_check": None}
    
    def save_state(self):
        """保存状态"""
        try:
            STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
            # 只保留最近 100 条记录
            if len(self.state.get('processed_emails', [])) > 100:
                self.state['processed_emails'] = self.state['processed_emails'][-100:]
            with open(STATE_FILE, 'w', encoding='utf-8') as f:
                json.dump(self.state, f, ensure_ascii=False, indent=2)
        except Exception as e:
            self.log(f"保存状态失败：{e}")
    
    def create_menu(self):
        """创建菜单栏"""
        menubar = tk.Menu(self.root)
        self.root.config(menu=menubar)
        
        # 文件菜单
        file_menu = tk.Menu(menubar, tearoff=0)
        menubar.add_cascade(label="文件", menu=file_menu)
        file_menu.add_command(label="保存配置", command=self.save_config)
        file_menu.add_command(label="开机自启动设置", command=self.setup_autostart)
        file_menu.add_separator()
        file_menu.add_command(label="退出", command=self.on_closing)
        
        # 工具菜单
        tools_menu = tk.Menu(menubar, tearoff=0)
        menubar.add_cascade(label="工具", menu=tools_menu)
        tools_menu.add_command(label="测试连接", command=self.test_connection)
        tools_menu.add_command(label="立即检查邮件", command=self.check_email_now)
        tools_menu.add_command(label="清空已处理记录", command=self.clear_processed)
        
        # 帮助菜单
        help_menu = tk.Menu(menubar, tearoff=0)
        menubar.add_cascade(label="帮助", menu=help_menu)
        help_menu.add_command(label="使用说明", command=self.show_help)
        help_menu.add_command(label="关于", command=self.show_about)
    
    def create_widgets(self):
        """创建主界面组件"""
        # 主框架
        main_frame = ttk.Frame(self.root, padding="10")
        main_frame.grid(row=0, column=0, sticky=(tk.W, tk.E, tk.N, tk.S))
        self.root.columnconfigure(0, weight=1)
        self.root.rowconfigure(0, weight=1)
        
        # 邮箱配置区域
        email_frame = ttk.LabelFrame(main_frame, text="📧 邮箱配置", padding="8")
        email_frame.grid(row=0, column=0, sticky=(tk.W, tk.E), pady=5)
        email_frame.columnconfigure(1, weight=1)
        
        # 邮箱地址
        ttk.Label(email_frame, text="监控邮箱:").grid(row=0, column=0, sticky=tk.W, pady=3)
        self.email_entry = ttk.Entry(email_frame, width=50)
        self.email_entry.grid(row=0, column=1, sticky=(tk.W, tk.E), pady=3, padx=5)
        
        # 授权码
        ttk.Label(email_frame, text="授权码:").grid(row=1, column=0, sticky=tk.W, pady=3)
        self.auth_entry = ttk.Entry(email_frame, width=50, show="*")
        self.auth_entry.grid(row=1, column=1, sticky=(tk.W, tk.E), pady=3, padx=5)
        
        # SMTP 服务器
        ttk.Label(email_frame, text="SMTP 服务器:").grid(row=2, column=0, sticky=tk.W, pady=3)
        self.smtp_entry = ttk.Entry(email_frame, width=30)
        self.smtp_entry.grid(row=2, column=1, sticky=tk.W, pady=3, padx=5)
        ttk.Label(email_frame, text="端口:").grid(row=2, column=2, sticky=tk.W, pady=3, padx=5)
        self.smtp_port_entry = ttk.Entry(email_frame, width=8)
        self.smtp_port_entry.grid(row=2, column=3, sticky=tk.W, pady=3)
        
        # IMAP 服务器
        ttk.Label(email_frame, text="IMAP 服务器:").grid(row=3, column=0, sticky=tk.W, pady=3)
        self.imap_entry = ttk.Entry(email_frame, width=30)
        self.imap_entry.grid(row=3, column=1, sticky=tk.W, pady=3, padx=5)
        ttk.Label(email_frame, text="端口:").grid(row=3, column=2, sticky=tk.W, pady=3, padx=5)
        self.imap_port_entry = ttk.Entry(email_frame, width=8)
        self.imap_port_entry.grid(row=3, column=3, sticky=tk.W, pady=3)
        
        # 白名单区域
        whitelist_frame = ttk.LabelFrame(main_frame, text="🔐 白名单邮箱 (每行一个)", padding="8")
        whitelist_frame.grid(row=1, column=0, sticky=(tk.W, tk.E, tk.N, tk.S), pady=5)
        whitelist_frame.columnconfigure(0, weight=1)
        whitelist_frame.rowconfigure(0, weight=1)
        
        self.whitelist_text = scrolledtext.ScrolledText(whitelist_frame, height=4, width=80)
        self.whitelist_text.grid(row=0, column=0, sticky=(tk.W, tk.E, tk.N, tk.S))
        
        # 命令配置区域
        cmd_frame = ttk.LabelFrame(main_frame, text="⚙️ 命令配置", padding="8")
        cmd_frame.grid(row=2, column=0, sticky=(tk.W, tk.E), pady=5)
        cmd_frame.columnconfigure(1, weight=1)
        
        # 重启关键字
        ttk.Label(cmd_frame, text="重启关键字 (逗号分隔):").grid(row=0, column=0, sticky=tk.W, pady=3)
        self.restart_keywords_entry = ttk.Entry(cmd_frame, width=50)
        self.restart_keywords_entry.grid(row=0, column=1, sticky=(tk.W, tk.E), pady=3, padx=5)
        
        # 关机关键字
        ttk.Label(cmd_frame, text="关机关键字 (逗号分隔):").grid(row=1, column=0, sticky=tk.W, pady=3)
        self.shutdown_keywords_entry = ttk.Entry(cmd_frame, width=50)
        self.shutdown_keywords_entry.grid(row=1, column=1, sticky=(tk.W, tk.E), pady=3, padx=5)
        
        # 检查间隔
        ttk.Label(cmd_frame, text="检查间隔 (秒):").grid(row=2, column=0, sticky=tk.W, pady=3)
        self.interval_entry = ttk.Entry(cmd_frame, width=10)
        self.interval_entry.grid(row=2, column=1, sticky=tk.W, pady=3, padx=5)
        
        # 控制按钮区域
        btn_frame = ttk.Frame(main_frame)
        btn_frame.grid(row=3, column=0, sticky=(tk.W, tk.E), pady=10)
        
        self.start_btn = ttk.Button(btn_frame, text="▶️ 启动监控", command=self.start_monitoring)
        self.start_btn.grid(row=0, column=0, padx=5)
        
        self.stop_btn = ttk.Button(btn_frame, text="⏹️ 停止监控", command=self.stop_monitoring, state=tk.DISABLED)
        self.stop_btn.grid(row=0, column=1, padx=5)
        
        self.test_btn = ttk.Button(btn_frame, text="🧪 测试连接", command=self.test_connection)
        self.test_btn.grid(row=0, column=2, padx=5)
        
        self.save_btn = ttk.Button(btn_frame, text="💾 保存配置", command=self.save_config)
        self.save_btn.grid(row=0, column=3, padx=5)
        
        # 日志区域
        log_frame = ttk.LabelFrame(main_frame, text="📋 运行日志", padding="8")
        log_frame.grid(row=4, column=0, sticky=(tk.W, tk.E, tk.N, tk.S), pady=5)
        log_frame.columnconfigure(0, weight=1)
        log_frame.rowconfigure(0, weight=1)
        
        self.log_text = scrolledtext.ScrolledText(log_frame, height=18, width=80)
        self.log_text.grid(row=0, column=0, sticky=(tk.W, tk.E, tk.N, tk.S))
        
        # 状态栏
        self.status_var = tk.StringVar()
        self.status_var.set("就绪 - 未启动监控")
        status_bar = ttk.Label(self.root, textvariable=self.status_var, relief=tk.SUNKEN, anchor=tk.W)
        status_bar.grid(row=1, column=0, sticky=(tk.W, tk.E))
    
    def load_config(self):
        """加载配置"""
        if CONFIG_FILE.exists():
            try:
                with open(CONFIG_FILE, 'r', encoding='utf-8') as f:
                    return json.load(f)
            except Exception as e:
                self.log(f"加载配置失败：{e}，使用默认配置")
                return DEFAULT_CONFIG.copy()
        return DEFAULT_CONFIG.copy()
    
    def save_config(self):
        """保存配置"""
        try:
            # 从 UI 收集配置
            config = {
                "email": {
                    "smtp_server": self.smtp_entry.get().strip(),
                    "smtp_port": int(self.smtp_port_entry.get().strip() or 465),
                    "imap_server": self.imap_entry.get().strip(),
                    "imap_port": int(self.imap_port_entry.get().strip() or 993),
                    "from_addr": self.email_entry.get().strip(),
                    "from_name": "RemoteRestart",
                    "auth_code": self.auth_entry.get().strip()
                },
                "remote_commands": {
                    "enabled": True,
                    "allowed_senders": [x.strip() for x in self.whitelist_text.get("1.0", tk.END).split('\n') if x.strip()],
                    "restart_keywords": [x.strip() for x in self.restart_keywords_entry.get().split(',') if x.strip()],
                    "shutdown_keywords": [x.strip() for x in self.shutdown_keywords_entry.get().split(',') if x.strip()],
                    "check_interval": int(self.interval_entry.get().strip() or 60),
                    "require_confirm": False,
                    "auto_start": True,
                    "log_retention_days": 7,
                    "ignore_old_days": 3
                },
                "log_file": "./logs/controller.log"
            }
            
            # 确保目录存在
            CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
            
            # 保存
            with open(CONFIG_FILE, 'w', encoding='utf-8') as f:
                json.dump(config, f, ensure_ascii=False, indent=2)
            
            self.config = config
            self.log("配置已保存")
            messagebox.showinfo("成功", "配置已保存！")
            
        except Exception as e:
            self.log(f"保存配置失败：{e}")
            messagebox.showerror("错误", f"保存配置失败：{e}")
    
    def load_config_to_ui(self):
        """加载配置到 UI"""
        try:
            email_cfg = self.config.get('email', {})
            remote_cfg = self.config.get('remote_commands', {})
            
            # 邮箱配置
            self.email_entry.insert(0, email_cfg.get('from_addr', ''))
            self.auth_entry.insert(0, email_cfg.get('auth_code', ''))
            self.smtp_entry.insert(0, email_cfg.get('smtp_server', 'smtp.qq.com'))
            self.smtp_port_entry.insert(0, str(email_cfg.get('smtp_port', 465)))
            self.imap_entry.insert(0, email_cfg.get('imap_server', 'imap.qq.com'))
            self.imap_port_entry.insert(0, str(email_cfg.get('imap_port', 993)))
            
            # 白名单
            whitelist = remote_cfg.get('allowed_senders', [])
            self.whitelist_text.delete("1.0", tk.END)
            self.whitelist_text.insert("1.0", '\n'.join(whitelist))
            
            # 关键字
            self.restart_keywords_entry.insert(0, ', '.join(remote_cfg.get('restart_keywords', [])))
            self.shutdown_keywords_entry.insert(0, ', '.join(remote_cfg.get('shutdown_keywords', [])))
            self.interval_entry.insert(0, str(remote_cfg.get('check_interval', 60)))
            
            self.log("配置已加载")
        except Exception as e:
            self.log(f"加载配置到 UI 失败：{e}")
    
    def log(self, message):
        """记录日志"""
        timestamp = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        log_msg = f"[{timestamp}] {message}"
        
        # 显示在 UI
        self.log_text.insert(tk.END, log_msg + '\n')
        self.log_text.see(tk.END)
        
        # 写入文件
        try:
            LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
            with open(LOG_FILE, 'a', encoding='utf-8') as f:
                f.write(log_msg + '\n')
        except Exception as e:
            print(f"写入日志失败：{e}")
    
    def cleanup_old_logs(self):
        """清理旧日志文件"""
        try:
            retention_days = self.config.get('remote_commands', {}).get('log_retention_days', 7)
            cutoff_time = datetime.now().timestamp() - (retention_days * 24 * 60 * 60)
            
            log_dir = LOG_FILE.parent
            if not log_dir.exists():
                return
            
            deleted_count = 0
            for log_file in log_dir.glob('*.log*'):
                if log_file.stat().st_mtime < cutoff_time:
                    try:
                        log_file.unlink()
                        deleted_count += 1
                        self.log(f"清理旧日志：{log_file.name}")
                    except Exception as e:
                        print(f"删除日志失败 {log_file.name}: {e}")
            
            # 同时清理当前日志文件中的旧条目（保留最近 1000 行）
            if LOG_FILE.exists():
                try:
                    with open(LOG_FILE, 'r', encoding='utf-8') as f:
                        lines = f.readlines()
                    
                    if len(lines) > 1000:
                        # 保留最后 1000 行
                        with open(LOG_FILE, 'w', encoding='utf-8') as f:
                            f.writelines(lines[-1000:])
                        self.log(f"日志文件已裁剪，保留最近 1000 行")
                except Exception as e:
                    print(f"裁剪日志文件失败：{e}")
            
            if deleted_count > 0:
                self.log(f"日志清理完成，删除了 {deleted_count} 个旧日志文件")
            else:
                self.log("日志清理完成，无需清理")
                
        except Exception as e:
            self.log(f"日志清理失败：{e}")
    
    def test_connection(self):
        """测试邮箱连接"""
        self.log("测试邮箱连接...")
        
        def test():
            try:
                email_addr = self.email_entry.get().strip()
                auth_code = self.auth_entry.get().strip()
                imap_server = self.imap_entry.get().strip()
                imap_port = int(self.imap_port_entry.get().strip() or 993)
                
                if not email_addr or not auth_code:
                    self.root.after(0, lambda: messagebox.showwarning("警告", "请填写邮箱和授权码"))
                    return
                
                # 连接 IMAP
                imap = imaplib.IMAP4_SSL(imap_server, imap_port)
                imap.login(email_addr, auth_code)
                imap.select('INBOX')
                
                # 获取未读邮件数
                _, data = imap.search(None, 'UNSEEN')
                unread_count = len(data[0].split()) if data[0] else 0
                
                imap.close()
                imap.logout()
                
                self.root.after(0, lambda: messagebox.showinfo(
                    "成功",
                    f"邮箱连接成功！\n\n邮箱：{email_addr}\n未读邮件：{unread_count}封"
                ))
                self.log(f"邮箱连接测试成功，未读邮件：{unread_count}封")
                
            except Exception as e:
                self.root.after(0, lambda: messagebox.showerror("失败", f"连接失败：{e}"))
                self.log(f"邮箱连接测试失败：{e}")
        
        # 在线程中执行
        threading.Thread(target=test, daemon=True).start()
    
    def auto_start_monitoring(self):
        """自动启动监控（启动时调用）"""
        # 验证配置
        email_addr = self.email_entry.get().strip()
        auth_code = self.auth_entry.get().strip()
        
        if not email_addr or not auth_code:
            self.log("自动启动跳过：邮箱或授权码未配置")
            return
        
        # 检查白名单
        whitelist_text = self.whitelist_text.get("1.0", tk.END)
        allowed_senders = [x.strip() for x in whitelist_text.split('\n') if x.strip()]
        
        if not allowed_senders:
            self.log("自动启动跳过：白名单为空")
            messagebox.showwarning("警告", "白名单为空，无法自动启动监控！\n\n请先添加白名单邮箱。")
            return
        
        self.log("自动启动监控...")
        self.start_monitoring(silent=True)
    
    def start_monitoring(self, silent=False):
        """启动监控"""
        if self.monitoring:
            return
        
        # 验证配置
        if not self.email_entry.get().strip() or not self.auth_entry.get().strip():
            if not silent:
                messagebox.showwarning("警告", "请先配置邮箱和授权码")
            return
        
        self.monitoring = True
        self.start_btn.config(state=tk.DISABLED)
        self.stop_btn.config(state=tk.NORMAL)
        self.status_var.set("🟢 监控中...")
        self.log("启动邮件监控")
        
        # 启动监控线程
        self.monitor_thread = threading.Thread(target=self.monitor_loop, daemon=True)
        self.monitor_thread.start()
        
        if not silent:
            messagebox.showinfo("提示", "监控已启动！\n\n程序将每分钟检查一次新邮件。")
    
    def stop_monitoring(self):
        """停止监控"""
        self.monitoring = False
        self.start_btn.config(state=tk.NORMAL)
        self.stop_btn.config(state=tk.DISABLED)
        self.status_var.set("🔴 已停止监控")
        self.log("停止邮件监控")
    
    def monitor_loop(self):
        """监控循环"""
        interval = int(self.interval_entry.get().strip() or 60)
        
        while self.monitoring:
            try:
                self.check_emails()
            except Exception as e:
                self.log(f"监控出错：{e}")
            
            # 等待下次检查
            for _ in range(interval):
                if not self.monitoring:
                    break
                threading.Event().wait(1)
    
    def check_email_now(self):
        """立即检查邮件"""
        if not self.monitoring:
            self.log("手动检查邮件...")
            threading.Thread(target=self.check_emails, daemon=True).start()
        else:
            self.log("已在监控中，将立即检查")
            self.check_emails()
    
    def clear_processed(self):
        """清空已处理记录"""
        if messagebox.askyesno("确认", "确定要清空已处理的邮件记录吗？\n\n清空后，之前的邮件如果再次出现会被重新处理。"):
            self.state = {"processed_emails": [], "last_check": None}
            self.save_state()
            self.log("已清空已处理邮件记录")
            messagebox.showinfo("成功", "已清空记录！")
    
    def check_emails(self):
        """检查邮件并执行命令"""
        try:
            email_addr = self.email_entry.get().strip()
            auth_code = self.auth_entry.get().strip()
            imap_server = self.imap_entry.get().strip()
            imap_port = int(self.imap_port_entry.get().strip() or 993)
            
            # 白名单
            whitelist_text = self.whitelist_text.get("1.0", tk.END)
            allowed_senders = [x.strip() for x in whitelist_text.split('\n') if x.strip()]
            
            # 关键字
            restart_keywords = [x.strip().lower() for x in self.restart_keywords_entry.get().split(',') if x.strip()]
            shutdown_keywords = [x.strip().lower() for x in self.shutdown_keywords_entry.get().split(',') if x.strip()]
            
            # 忽略旧邮件的天数
            ignore_old_days = self.config.get('remote_commands', {}).get('ignore_old_days', 3)
            cutoff_date = datetime.now() - timedelta(days=ignore_old_days)
            # 移除时区信息，避免比较错误
            cutoff_date = cutoff_date.replace(tzinfo=None)
            
            # 连接 IMAP
            imap = imaplib.IMAP4_SSL(imap_server, imap_port)
            imap.login(email_addr, auth_code)
            imap.select('INBOX')
            
            # 搜索所有邮件（不仅仅是未读）
            _, data = imap.search(None, 'ALL')
            uids = data[0].split() if data[0] else []
            
            # 安全获取数量
            uid_count = len(uids) if uids else 0
            self.log(f"邮箱共有 {uid_count} 封邮件")
            
            if uid_count == 0:
                imap.close()
                imap.logout()
                return
            
            processed_count = 0
            ignored_old_count = 0
            
            for uid in uids:
                try:
                    _, msg_data = imap.fetch(uid, '(RFC822.HEADER)')
                    if not msg_data or len(msg_data) < 1:
                        continue
                    
                    msg = email.message_from_bytes(msg_data[0][1])
                    
                    # 获取邮件日期
                    date_str = msg.get('Date', '')
                    try:
                        email_date = email.utils.parsedate_to_datetime(date_str)
                        # 移除时区信息，转换为本地时间进行比较
                        if email_date.tzinfo is not None:
                            email_date = email_date.replace(tzinfo=None)
                    except Exception:
                        email_date = datetime.now()
                    
                    # 忽略太老的邮件
                    if email_date < cutoff_date:
                        ignored_old_count += 1
                        continue
                    
                    # 获取发件人
                    from_addr_raw = msg.get('From')
                    if from_addr_raw:
                        from_addr = email.utils.parseaddr(str(from_addr_raw))[1]
                    else:
                        from_addr = ""
                    
                    # 检查白名单
                    if from_addr not in allowed_senders:
                        continue
                    
                    # 检查是否已处理
                    email_id = f"{from_addr}:{uid.decode()}"
                    if email_id in self.state.get('processed_emails', []):
                        continue
                    
                    # 获取主题
                    subject_raw = msg.get('Subject')
                    subject = self._decode_subject(subject_raw)
                    
                    subject_lower = subject.lower()
                    self.log(f"检查邮件 - 发件人：{from_addr}, 主题：{subject}")
                    
                    # 检查重启命令
                    for keyword in restart_keywords:
                        if keyword in subject_lower:
                            self.log(f">>> 发现重启命令！发件人：{from_addr}")
                            self.execute_command('restart', from_addr)
                            # 标记为已处理
                            self.state.setdefault('processed_emails', []).append(email_id)
                            self.save_state()
                            processed_count += 1
                            # 删除邮件
                            self.delete_email(imap, uid)
                            break
                    
                    # 检查关机命令
                    for keyword in shutdown_keywords:
                        if keyword in subject_lower:
                            self.log(f">>> 发现关机命令！发件人：{from_addr}")
                            self.execute_command('shutdown', from_addr)
                            # 标记为已处理
                            self.state.setdefault('processed_emails', []).append(email_id)
                            self.save_state()
                            processed_count += 1
                            # 删除邮件
                            self.delete_email(imap, uid)
                            break
                            
                except Exception as e:
                    self.log(f"处理邮件失败：{e}")
                    continue
            
            # 永久删除标记为删除的邮件
            try:
                imap.expunge()
                self.log("已清理已删除的邮件")
            except Exception as e:
                self.log(f"清理删除邮件失败：{e}")
            
            imap.close()
            imap.logout()
            
            if processed_count > 0 or ignored_old_count > 0:
                self.log(f"检查完成：处理 {processed_count} 封新邮件，忽略 {ignored_old_count} 封旧邮件")
            
        except Exception as e:
            self.log(f"检查邮件失败：{e}")
    
    def delete_email(self, imap, uid):
        """删除指定邮件"""
        try:
            delete_enabled = self.config.get('remote_commands', {}).get('delete_after_process', True)
            if not delete_enabled:
                return
            
            # 标记为删除
            imap.store(uid, '+FLAGS', '\\Deleted')
            self.log(f"邮件已标记删除：{uid.decode()}")
        except Exception as e:
            self.log(f"删除邮件失败：{e}")
    
    def _decode_subject(self, subject_raw):
        """解码邮件主题，处理各种类型"""
        if subject_raw is None:
            return ""
        
        try:
            # 使用 email.header.make_header 处理复杂的 Header
            decoded = make_header(decode_header(subject_raw))
            return str(decoded)
        except Exception:
            # 降级处理
            try:
                if isinstance(subject_raw, bytes):
                    return subject_raw.decode('utf-8', errors='ignore')
                else:
                    return str(subject_raw)
            except Exception:
                return ""
    
    def execute_command(self, cmd_type, from_addr=''):
        """执行命令并发送通知邮件"""
        try:
            if cmd_type == 'restart':
                self.log("执行重启命令，30 秒后重启...")
                
                # 发送通知邮件
                self.send_notification_email('restart', from_addr)
                
                # 执行重启
                subprocess.run(['shutdown', '/r', '/t', '30'], check=True)
                self.root.after(0, lambda: messagebox.showinfo("重启", "已收到重启命令，电脑将在 30 秒后重启！\n\n通知邮件已发送。"))
                
            elif cmd_type == 'shutdown':
                self.log("执行关机命令，30 秒后关机...")
                
                # 发送通知邮件
                self.send_notification_email('shutdown', from_addr)
                
                # 执行关机
                subprocess.run(['shutdown', '/s', '/t', '30'], check=True)
                self.root.after(0, lambda: messagebox.showinfo("关机", "已收到关机命令，电脑将在 30 秒后关机！\n\n通知邮件已发送。"))
                
        except Exception as e:
            self.log(f"执行命令失败：{e}")
            self.root.after(0, lambda: messagebox.showerror("错误", f"执行命令失败：{e}"))
    
    def send_notification_email(self, cmd_type, from_addr=''):
        """发送执行结果通知邮件"""
        try:
            email_cfg = self.config.get('email', {})
            smtp_server = email_cfg.get('smtp_server', 'smtp.qq.com')
            smtp_port = email_cfg.get('smtp_port', 465)
            from_addr_cfg = email_cfg.get('from_addr', '')
            auth_code = email_cfg.get('auth_code', '')
            
            if not from_addr_cfg or not auth_code:
                self.log("通知邮件发送失败：邮箱配置不完整")
                return
            
            # 发送给命令发起人（如果在白名单中）
            to_addr = from_addr if from_addr else from_addr_cfg
            
            import smtplib
            from email.mime.text import MIMEText
            from email.header import Header
            
            # 创建邮件
            msg = MIMEText('', 'plain', 'utf-8')
            msg['From'] = from_addr_cfg
            msg['To'] = to_addr
            
            # 设置主题和内容
            now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
            computer_name = os.environ.get('COMPUTERNAME', 'Unknown')
            
            if cmd_type == 'restart':
                msg['Subject'] = Header('🔄 [远程重启] 命令已执行', 'utf-8')
                body = f"""【远程重启通知】

电脑名称：{computer_name}
命令类型：重启
执行时间：{now}
状态：已执行

电脑将在 30 秒后重启。

----------------
此邮件由远程重启控制器自动发送
"""
            else:  # shutdown
                msg['Subject'] = Header('⏻ [远程关机] 命令已执行', 'utf-8')
                body = f"""【远程关机通知】

电脑名称：{computer_name}
命令类型：关机
执行时间：{now}
状态：已执行

电脑将在 30 秒后关机。

----------------
此邮件由远程重启控制器自动发送
"""
            
            msg.set_payload(body)
            
            # 发送邮件
            server = smtplib.SMTP_SSL(smtp_server, smtp_port, timeout=10)
            server.login(from_addr_cfg, auth_code)
            server.sendmail(from_addr_cfg, [to_addr], msg.as_string())
            server.quit()
            
            self.log(f"通知邮件已发送至：{to_addr}")
            
        except Exception as e:
            self.log(f"发送通知邮件失败：{e}")
    
    def show_help(self):
        """显示帮助"""
        help_text = """
📖 使用说明 v2.0

1. 配置邮箱：
   - 填写要监控的 QQ 邮箱地址
   - 填写授权码（不是 QQ 密码）
   - 服务器配置默认即可（QQ 邮箱）

2. 设置白名单：
   - 只有白名单中的邮箱发来的邮件才会被处理
   - 每行一个邮箱地址
   - 建议只添加自己的其他邮箱

3. 设置关键字：
   - 重启关键字：邮件主题包含这些词会触发重启
   - 关机关键字：邮件主题包含这些词会触发关机
   - 多个关键字用逗号分隔

4. 启动监控：
   - 点击"启动监控"按钮
   - 程序会每分钟检查一次新邮件
   - 发现匹配的命令后自动执行

5. 使用方法：
   - 用手机或其他设备发邮件到监控邮箱
   - 主题包含关键字（如"重启电脑"）
   - 发件人必须在白名单中

⚠️ 注意事项：
- 授权码需要在 QQ 邮箱网页版生成
- 程序必须保持运行才能监控邮件
- 建议设置开机自启动
- 已处理的邮件不会重复执行
- 3 天前的旧邮件会被自动忽略
"""
        messagebox.showinfo("使用说明", help_text)
    
    def show_about(self):
        """显示关于"""
        about_text = """
远程重启电脑控制器 v2.0

一个独立的 GUI 应用，用于远程重启/关机电脑。

特点：
✅ 不依赖 OpenClaw
✅ 完整的图形界面
✅ 支持自定义关键字
✅ 白名单安全机制
✅ 自动日志记录
✅ 自动清理旧日志（7 天）
✅ 避免重复执行
✅ 忽略旧邮件（3 天）

优化：
✅ 窗口自动居中
✅ 固定窗口大小
✅ 纯 Python 实现

作者：AI Assistant
日期：2026 年 2 月
"""
        messagebox.showinfo("关于", about_text)
    
    def setup_autostart(self):
        """设置开机自启动"""
        import winreg
        
        # 获取程序路径
        script_path = str(Path(__file__).resolve())
        bat_path = str(Path(__file__).parent / 'autostart.vbs')
        
        # 创建 VBS 启动脚本（无黑框）
        vbs_content = f'''Set objShell = CreateObject("WScript.Shell")
objShell.Run "python ""{script_path}""", 0, False
'''
        try:
            with open(bat_path, 'w', encoding='utf-8') as f:
                f.write(vbs_content)
        except Exception as e:
            messagebox.showerror("错误", f"创建启动脚本失败：{e}")
            return
        
        # 注册表路径
        reg_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
        
        # 检查是否已设置
        try:
            key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, reg_path, 0, winreg.KEY_READ)
            try:
                winreg.QueryValueEx(key, "RemoteRestart")
                is_set = True
            except FileNotFoundError:
                is_set = False
            winreg.CloseKey(key)
        except Exception as e:
            is_set = False
        
        if is_set:
            # 已设置，询问是否删除
            if messagebox.askyesno("开机自启动", "开机自启动已启用。\n\n是否要禁用？"):
                try:
                    key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, reg_path, 0, winreg.KEY_WRITE)
                    winreg.DeleteValue(key, "RemoteRestart")
                    winreg.CloseKey(key)
                    self.log("已禁用开机自启动")
                    messagebox.showinfo("成功", "已禁用开机自启动！")
                except Exception as e:
                    messagebox.showerror("错误", f"禁用失败：{e}")
        else:
            # 未设置，询问是否启用
            if messagebox.askyesno("开机自启动", "是否启用开机自启动？\n\n启用后，程序将在每次开机时自动启动并监控邮件。"):
                try:
                    key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, reg_path, 0, winreg.KEY_WRITE)
                    winreg.SetValueEx(key, "RemoteRestart", 0, winreg.REG_SZ, f'wscript.exe "{bat_path}"')
                    winreg.CloseKey(key)
                    self.log("已启用开机自启动")
                    messagebox.showinfo("成功", "已启用开机自启动！\n\n程序将在下次开机时自动运行。")
                except Exception as e:
                    messagebox.showerror("错误", f"启用失败：{e}")
    
    def on_closing(self):
        """关闭窗口"""
        if self.monitoring:
            if messagebox.askokcancel("确认", "监控正在运行，确定要退出吗？"):
                self.monitoring = False
                self.root.destroy()
        else:
            self.root.destroy()


def main():
    """主函数"""
    root = tk.Tk()
    app = RemoteRestartApp(root)
    root.protocol("WM_DELETE_WINDOW", app.on_closing)
    root.mainloop()


if __name__ == '__main__':
    main()
