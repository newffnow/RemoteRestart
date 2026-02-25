#!/usr/bin/env python3
"""
远程重启电脑控制器 v2.2
独立 GUI 应用，不依赖 OpenClaw
监控指定邮笱，收到特定主题的邮件后执行重启/关机命令

修复 (v2.2):
1. 解决 tkinter 跨线程访问 UI 控件的线程安全问题（快照机制）
2. 修复 MIMEText 中文乱码（body 直接传入构造器）
3. IMAP 连接增加 try/finally 保护，防止异常时连接泄漏
4. 邮件去重改用稳定的 Message-ID（替代可变的 IMAP 序列号）
5. 邮件搜索改用 SINCE 过滤，避免全量扫描
6. 修复 check_email_now 直接在主线程阱塞 UI 的问题
7. 修复 save_config 覆盖隐藏配置字段的问题
8. 新增取消重启/关机按钮
9. 修复循环忙等待（time.sleep 替代 Event().wait）
"""

import tkinter as tk
from tkinter import ttk, messagebox, scrolledtext
import imaplib
import email
import json
import subprocess
import threading
import time
import select
import smtplib
from email.mime.text import MIMEText
import sys
import os
from datetime import datetime, timedelta
from pathlib import Path
from email.header import decode_header, make_header, Header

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
        "delete_after_process": True,  # 处理后删除邮件
        "use_idle": False  # 是否使用 IMAP IDLE 实时推送
    },
    "log_file": "./logs/controller.log"
}


class RemoteRestartApp:
    """远程重启控制器 GUI 应用"""
    
    def __init__(self, root):
        self.root = root
        self.root.title("远程重启电脑控制器 v2.2")
        
        # 窗口设置：可缩放，设定初始尺寸和最小尺寸
        self.root.resizable(True, True)
        self.root.minsize(860, 500)
        self.root.geometry("960x580")
        
        # 窗口居中
        self.center_window()
        
        # 配置
        self.config = self.load_config()
        self.state = self.load_state()
        self.monitoring = False
        self.monitor_thread = None
        self._monitoring_config = None  # UI 配置快照，由主线程设置，子线程只读
        self.use_idle_var = tk.BooleanVar(value=False)  # IMAP IDLE 开关
        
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
        """窗口居中（使用当前设定的 geometry 尺寸）"""
        self.root.update_idletasks()
        width = self.root.winfo_width() or 960
        height = self.root.winfo_height() or 580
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
        """创建主界面组件 - 左右两列布局"""
        # 根窗口 grid
        self.root.columnconfigure(0, weight=1)
        self.root.rowconfigure(0, weight=1)
        
        # 主框架
        main_frame = ttk.Frame(self.root, padding="10")
        main_frame.grid(row=0, column=0, sticky=(tk.W, tk.E, tk.N, tk.S))
        # 左列固定宽度，右列（日志）自动伸展
        main_frame.columnconfigure(0, weight=0, minsize=390)
        main_frame.columnconfigure(1, weight=1)
        main_frame.rowconfigure(0, weight=1)
        
        # ── 左侧配置区 ──────────────────────────────────
        left_frame = ttk.Frame(main_frame)
        left_frame.grid(row=0, column=0, sticky=(tk.W, tk.E, tk.N, tk.S), padx=(0, 8))
        left_frame.columnconfigure(0, weight=1)
        left_frame.rowconfigure(1, weight=1)  # 白名单行可纵向拉伸
        
        # 邮箱配置
        email_frame = ttk.LabelFrame(left_frame, text="📧 邮箱配置", padding="8")
        email_frame.grid(row=0, column=0, sticky=(tk.W, tk.E), pady=(0, 5))
        email_frame.columnconfigure(1, weight=1)
        
        ttk.Label(email_frame, text="监控邮箱:").grid(row=0, column=0, sticky=tk.W, pady=3)
        self.email_entry = ttk.Entry(email_frame)
        self.email_entry.grid(row=0, column=1, columnspan=3, sticky=(tk.W, tk.E), pady=3, padx=(5, 0))
        
        ttk.Label(email_frame, text="授权码:").grid(row=1, column=0, sticky=tk.W, pady=3)
        self.auth_entry = ttk.Entry(email_frame, show="*")
        self.auth_entry.grid(row=1, column=1, columnspan=3, sticky=(tk.W, tk.E), pady=3, padx=(5, 0))
        
        ttk.Label(email_frame, text="SMTP 服务器:").grid(row=2, column=0, sticky=tk.W, pady=3)
        self.smtp_entry = ttk.Entry(email_frame)
        self.smtp_entry.grid(row=2, column=1, sticky=(tk.W, tk.E), pady=3, padx=(5, 4))
        ttk.Label(email_frame, text="端口:").grid(row=2, column=2, sticky=tk.W)
        self.smtp_port_entry = ttk.Entry(email_frame, width=7)
        self.smtp_port_entry.grid(row=2, column=3, sticky=tk.W, pady=3)
        
        ttk.Label(email_frame, text="IMAP 服务器:").grid(row=3, column=0, sticky=tk.W, pady=3)
        self.imap_entry = ttk.Entry(email_frame)
        self.imap_entry.grid(row=3, column=1, sticky=(tk.W, tk.E), pady=3, padx=(5, 4))
        ttk.Label(email_frame, text="端口:").grid(row=3, column=2, sticky=tk.W)
        self.imap_port_entry = ttk.Entry(email_frame, width=7)
        self.imap_port_entry.grid(row=3, column=3, sticky=tk.W, pady=3)
        
        # 白名单
        whitelist_frame = ttk.LabelFrame(left_frame, text="🔐 白名单邮箱 (每行一个)", padding="8")
        whitelist_frame.grid(row=1, column=0, sticky=(tk.W, tk.E, tk.N, tk.S), pady=5)
        whitelist_frame.columnconfigure(0, weight=1)
        whitelist_frame.rowconfigure(0, weight=1)
        
        self.whitelist_text = scrolledtext.ScrolledText(whitelist_frame, height=4)
        self.whitelist_text.grid(row=0, column=0, sticky=(tk.W, tk.E, tk.N, tk.S))
        
        # 命令配置
        cmd_frame = ttk.LabelFrame(left_frame, text="⚙️ 命令配置", padding="8")
        cmd_frame.grid(row=2, column=0, sticky=(tk.W, tk.E), pady=5)
        cmd_frame.columnconfigure(1, weight=1)
        
        ttk.Label(cmd_frame, text="重启关键字:").grid(row=0, column=0, sticky=tk.W, pady=3)
        self.restart_keywords_entry = ttk.Entry(cmd_frame)
        self.restart_keywords_entry.grid(row=0, column=1, sticky=(tk.W, tk.E), pady=3, padx=(5, 0))
        
        ttk.Label(cmd_frame, text="关机关键字:").grid(row=1, column=0, sticky=tk.W, pady=3)
        self.shutdown_keywords_entry = ttk.Entry(cmd_frame)
        self.shutdown_keywords_entry.grid(row=1, column=1, sticky=(tk.W, tk.E), pady=3, padx=(5, 0))
        
        self.interval_label = ttk.Label(cmd_frame, text="轮询间隔 (秒):")
        self.interval_label.grid(row=2, column=0, sticky=tk.W, pady=3)
        self.interval_entry = ttk.Entry(cmd_frame, width=10)
        self.interval_entry.grid(row=2, column=1, sticky=tk.W, pady=3, padx=(5, 0))
        
        # IDLE 实时推送开关
        def _on_idle_toggle():
            if self.use_idle_var.get():
                self.interval_label.config(text="重连间隔 (秒):")
            else:
                self.interval_label.config(text="轮询间隔 (秒):")
        
        self.idle_check = ttk.Checkbutton(
            cmd_frame, text="IDLE 实时推送（收到邮件立即响应）",
            variable=self.use_idle_var, command=_on_idle_toggle
        )
        self.idle_check.grid(row=3, column=0, columnspan=2, sticky=tk.W, pady=(4, 0))
        
        # 操作按钮（2列网格，均匀分布）
        btn_frame = ttk.Frame(left_frame)
        btn_frame.grid(row=3, column=0, sticky=(tk.W, tk.E), pady=(8, 0))
        btn_frame.columnconfigure(0, weight=1)
        btn_frame.columnconfigure(1, weight=1)
        
        self.start_btn = ttk.Button(btn_frame, text="▶ 启动监控", command=self.start_monitoring)
        self.start_btn.grid(row=0, column=0, padx=(0, 3), pady=3, sticky=(tk.W, tk.E))
        
        self.stop_btn = ttk.Button(btn_frame, text="⏹ 停止监控", command=self.stop_monitoring, state=tk.DISABLED)
        self.stop_btn.grid(row=0, column=1, padx=(3, 0), pady=3, sticky=(tk.W, tk.E))
        
        self.test_btn = ttk.Button(btn_frame, text="🧪 测试连接", command=self.test_connection)
        self.test_btn.grid(row=1, column=0, padx=(0, 3), pady=3, sticky=(tk.W, tk.E))
        
        self.save_btn = ttk.Button(btn_frame, text="💾 保存配置", command=self.save_config)
        self.save_btn.grid(row=1, column=1, padx=(3, 0), pady=3, sticky=(tk.W, tk.E))
        
        self.cancel_btn = ttk.Button(btn_frame, text="❌ 取消重启/关机", command=self.cancel_restart)
        self.cancel_btn.grid(row=2, column=0, columnspan=2, pady=3, sticky=(tk.W, tk.E))
        
        # ── 右侧日志区（占满剩余空间）───────────────────
        log_frame = ttk.LabelFrame(main_frame, text="📋 运行日志", padding="8")
        log_frame.grid(row=0, column=1, sticky=(tk.W, tk.E, tk.N, tk.S))
        log_frame.columnconfigure(0, weight=1)
        log_frame.rowconfigure(0, weight=1)
        
        self.log_text = scrolledtext.ScrolledText(log_frame)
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
        """保存配置（保留 UI 中未暴露的隐藏字段）"""
        try:
            # 保留已有配置中 UI 未暴露的字段，避免每次保存都覆盖为硬编码默认值
            prev_remote = self.config.get('remote_commands', {})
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
                    "require_confirm": prev_remote.get('require_confirm', False),
                    "auto_start": prev_remote.get('auto_start', True),
                    "log_retention_days": prev_remote.get('log_retention_days', 7),
                    "ignore_old_days": prev_remote.get('ignore_old_days', 3),
                    "delete_after_process": prev_remote.get('delete_after_process', True),
                    "use_idle": self.use_idle_var.get(),
                },
                "log_file": "./logs/controller.log"
            }
            
            # 确保目录存在
            CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
            
            # 保存
            with open(CONFIG_FILE, 'w', encoding='utf-8') as f:
                json.dump(config, f, ensure_ascii=False, indent=2)
            
            self.config = config
            # 如果正在监控，实时更新快照使新配置立即生效
            if self.monitoring:
                self._monitoring_config = self._snapshot_config_from_ui()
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
            
            # IDLE 开关
            use_idle = remote_cfg.get('use_idle', False)
            self.use_idle_var.set(use_idle)
            if use_idle:
                self.interval_label.config(text="重连间隔 (秒):")
            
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
    
    def _snapshot_config_from_ui(self):
        """将 UI 控件中的当前配置读取为普通字典，只能在主线程调用"""
        remote_cfg = self.config.get('remote_commands', {})
        return {
            'email_addr': self.email_entry.get().strip(),
            'auth_code': self.auth_entry.get().strip(),
            'smtp_server': self.smtp_entry.get().strip(),
            'smtp_port': int(self.smtp_port_entry.get().strip() or 465),
            'imap_server': self.imap_entry.get().strip(),
            'imap_port': int(self.imap_port_entry.get().strip() or 993),
            'allowed_senders': [x.strip() for x in self.whitelist_text.get("1.0", tk.END).split('\n') if x.strip()],
            'restart_keywords': [x.strip().lower() for x in self.restart_keywords_entry.get().split(',') if x.strip()],
            'shutdown_keywords': [x.strip().lower() for x in self.shutdown_keywords_entry.get().split(',') if x.strip()],
            'interval': int(self.interval_entry.get().strip() or 60),
            'ignore_old_days': remote_cfg.get('ignore_old_days', 3),
            'delete_after_process': remote_cfg.get('delete_after_process', True),
            'use_idle': self.use_idle_var.get(),
        }
    
    def cancel_restart(self):
        """取消待执行的重启/关机命令"""
        try:
            result = subprocess.run(
                ['shutdown', '/a'],
                capture_output=True, text=True
            )
            if result.returncode == 0:
                self.log("✅ 已成功取消重启/关机命令")
                messagebox.showinfo("成功", "已取消重启/关机命令！")
            else:
                self.log(f"取消命令失败（可能并无待执行的命令）：{result.stderr.strip()}")
                messagebox.showinfo("提示", "当前没有待取消的重启/关机命令。")
        except Exception as e:
            self.log(f"取消命令出错：{e}")
            messagebox.showerror("错误", f"取消命令失败：{e}")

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
        self._monitoring_config = self._snapshot_config_from_ui()  # 主线程快照，供子线程使用
        self.start_btn.config(state=tk.DISABLED)
        self.stop_btn.config(state=tk.NORMAL)
        self.status_var.set("🟢 监控中...")
        self.log("启动邮件监控")
        
        # 启动监控线程
        self.monitor_thread = threading.Thread(target=self.monitor_loop, daemon=True)
        self.monitor_thread.start()
        
        if not silent:
            mode = 'IDLE 实时推送' if self._monitoring_config.get('use_idle') else f'轮询（每 {self._monitoring_config.get("interval", 60)} 秒）'
            messagebox.showinfo("提示", f"监控已启动！\n\n模式：{mode}")
    
    def stop_monitoring(self):
        """停止监控"""
        self.monitoring = False
        self.start_btn.config(state=tk.NORMAL)
        self.stop_btn.config(state=tk.DISABLED)
        self.status_var.set("🔴 已停止监控")
        self.log("停止邮件监控")
    
    def monitor_loop(self):
        """监控入口：根据配置选择 IDLE 推送或轮询模式"""
        snap = self._monitoring_config or {}
        if snap.get('use_idle', False):
            self.idle_loop(snap)
        else:
            self.polling_loop(snap)
    
    def polling_loop(self, snap):
        """轮询模式ﾈ子线程）"""
        interval = snap.get('interval', 60)
        while self.monitoring:
            try:
                self.check_emails(snap)
            except Exception as e:
                self.log(f"监控出错：{e}")
            for _ in range(interval):
                if not self.monitoring:
                    break
                time.sleep(1)
            snap = self._monitoring_config or snap
            interval = snap.get('interval', 60)
    
    def _run_imap_idle(self, imap):
        """
        在已选中收件筱的 IMAP 连接上执行 IDLE。
        返回： 'new_mail' | 'timeout' | 'stopped' | 'error'
        - new_mail : 服务器推送了 EXISTS/RECENT，说明有新邮件
        - timeout  : 25分钟内无事，调用方重新发起 IDLE
        - stopped  : self.monitoring 变为 False
        - error    : 服务器拒绝 / 网络异常
        """
        tag = None
        try:
            tag = imap._new_tag()           # bytes, e.g. b'REMS1'
            imap.send(tag + b' IDLE\r\n')
            resp = imap.readline()
            if not resp.startswith(b'+'):
                return 'error'
            
            sock = imap.socket()            # ssl.SSLSocket
            deadline = time.time() + 25 * 60  # RFC 建议不超过 29 分钟
            
            while self.monitoring:
                remaining = deadline - time.time()
                if remaining <= 0:
                    return 'timeout'
                ready, _, _ = select.select([sock], [], [], min(1.0, remaining))
                if ready:
                    line = imap.readline()
                    if b'EXISTS' in line or b'RECENT' in line:
                        return 'new_mail'
                    # EXPUNGE / FLAGS 等其他通知，继续等待
            return 'stopped'
        except Exception:
            return 'error'
        finally:
            if tag is not None:
                try:
                    imap.send(b'DONE\r\n')
                    # 消耗直到收到带 tag 的响应行
                    for _ in range(20):
                        line = imap.readline()
                        if tag in line:
                            break
                except Exception:
                    pass
    
    def idle_loop(self, snap):
        """实时 IMAP IDLE 推送模式ﾈ子线程）"""
        self.root.after(0, lambda: self.status_var.set('🟢 IDLE 实时推送中...'))
        reconnect_delay = 5
        while self.monitoring:
            imap = None
            try:
                imap = imaplib.IMAP4_SSL(snap['imap_server'], snap['imap_port'])
                imap.login(snap['email_addr'], snap['auth_code'])
                imap.select('INBOX')
                
                # 检查是否支持 IDLE
                if 'IDLE' not in imap.capabilities:
                    self.log('⚠️ 服务器不支持 IDLE，自动切换为轮询模式')
                    self.root.after(0, lambda: self.status_var.set('🟢 监控中（轮询）...'))
                    if imap:
                        try: imap.close(); imap.logout()
                        except Exception: pass
                        imap = None
                    self.polling_loop(snap)
                    return
                
                self.log('IDLE 实时推送已激活，等待新邮件通知...')
                reconnect_delay = 5  # 连接成功，重置延迟
                
                # 先检查一次（处理断线期间错过的邮件）
                self.check_emails(snap)
                
                while self.monitoring:
                    result = self._run_imap_idle(imap)
                    snap = self._monitoring_config or snap  # 及时获取最新配置
                    if result == 'new_mail':
                        self.log('📨 收到新邮件推送，立即检查...')
                        self.check_emails(snap)
                    elif result == 'timeout':
                        # 25 分钟到期，重新发起 IDLEﾈ不断开连接）
                        pass
                    elif result in ('stopped', 'error'):
                        break
                    
            except Exception as e:
                if self.monitoring:
                    self.log(f'IDLE 连接断开：{e}，{reconnect_delay} 秒后重连...')
                    for _ in range(reconnect_delay):
                        if not self.monitoring:
                            break
                        time.sleep(1)
                    reconnect_delay = min(reconnect_delay * 2, 60)
                    snap = self._monitoring_config or snap
            finally:
                if imap:
                    try:
                        imap.close()
                        imap.logout()
                    except Exception:
                        pass
    
    def check_email_now(self):
        """立即检查邮件（始终在子线程中执行，避免阱塞 UI）"""
        snap = self._snapshot_config_from_ui()
        if not self.monitoring:
            self.log("手动检查邮件...")
        else:
            self.log("已在监控中，立即检查一次")
        threading.Thread(target=self.check_emails, args=(snap,), daemon=True).start()
    
    def clear_processed(self):
        """清空已处理记录"""
        if messagebox.askyesno("确认", "确定要清空已处理的邮件记录吗？\n\n清空后，之前的邮件如果再次出现会被重新处理。"):
            self.state = {"processed_emails": [], "last_check": None}
            self.save_state()
            self.log("已清空已处理邮件记录")
            messagebox.showinfo("成功", "已清空记录！")
    
    def check_emails(self, snap=None):
        """检查邮件并执行命令（子线程调用，通过 snap 参数接收配置，不访问 tkinter 控件）"""
        if not snap:
            self.log("配置快照不可用，跳过本次检查")
            return

        email_addr = snap.get('email_addr', '')
        auth_code = snap.get('auth_code', '')
        imap_server = snap.get('imap_server', '')
        imap_port = snap.get('imap_port', 993)
        allowed_senders = snap.get('allowed_senders', [])
        restart_keywords = snap.get('restart_keywords', [])
        shutdown_keywords = snap.get('shutdown_keywords', [])
        ignore_old_days = snap.get('ignore_old_days', 3)
        delete_after_process = snap.get('delete_after_process', True)

        if not email_addr or not auth_code:
            self.log("邮箱或授权码未配置，跳过检查")
            return

        # 截止日期：忽略更早的邮件
        cutoff_date = (datetime.now() - timedelta(days=ignore_old_days)).replace(tzinfo=None)
        # IMAP SINCE 按天过滤，减少拉取数量（精度为天，代码层再做精细过滤）
        since_str = cutoff_date.strftime('%d-%b-%Y')

        imap = None
        try:
            imap = imaplib.IMAP4_SSL(imap_server, imap_port)
            imap.login(email_addr, auth_code)
            imap.select('INBOX')

            # 只拉取近期邮件，避免全量扫描
            _, data = imap.search(None, f'SINCE {since_str}')
            uids = data[0].split() if data[0] else []
            uid_count = len(uids)
            self.log(f"近 {ignore_old_days} 天收件箱共 {uid_count} 封邮件")

            if uid_count == 0:
                return

            processed_count = 0

            for uid in uids:
                try:
                    _, msg_data = imap.fetch(uid, '(RFC822.HEADER)')
                    if not msg_data or len(msg_data) < 1:
                        continue

                    msg = email.message_from_bytes(msg_data[0][1])

                    # 解析邮件日期并精细过滤（SINCE 精度为天）
                    date_str = msg.get('Date', '')
                    try:
                        email_date = email.utils.parsedate_to_datetime(date_str)
                        if email_date.tzinfo is not None:
                            email_date = email_date.replace(tzinfo=None)
                    except Exception:
                        email_date = datetime.now()

                    if email_date < cutoff_date:
                        continue

                    # 发件人检查
                    from_addr_raw = msg.get('From', '')
                    from_addr = email.utils.parseaddr(str(from_addr_raw))[1]

                    if from_addr not in allowed_senders:
                        continue

                    # 使用 Message-ID 去重（比 IMAP 序列号稳定，序列号在删除邮件后会重新编号）
                    message_id = msg.get('Message-ID', '').strip()
                    if not message_id:
                        # 兜底：发件人 + 日期 + UID 组合
                        message_id = f"{from_addr}:{date_str}:{uid.decode()}"

                    if message_id in self.state.get('processed_emails', []):
                        continue

                    # 解码主题
                    subject = self._decode_subject(msg.get('Subject'))
                    subject_lower = subject.lower()
                    self.log(f"检查邮件 - 发件人：{from_addr}, 主题：{subject}")

                    command_executed = False

                    # 检查重启命令
                    for keyword in restart_keywords:
                        if keyword in subject_lower:
                            self.log(f">>> 发现重启命令！发件人：{from_addr}")
                            self.execute_command('restart', from_addr)
                            command_executed = True
                            break

                    # 检查关机命令（未匹配重启才继续检查，防止双触发）
                    if not command_executed:
                        for keyword in shutdown_keywords:
                            if keyword in subject_lower:
                                self.log(f">>> 发现关机命令！发件人：{from_addr}")
                                self.execute_command('shutdown', from_addr)
                                command_executed = True
                                break

                    if command_executed:
                        # 标记为已处理并持久化
                        self.state.setdefault('processed_emails', []).append(message_id)
                        self.save_state()
                        processed_count += 1
                        if delete_after_process:
                            self.delete_email(imap, uid)

                except Exception as e:
                    self.log(f"处理邮件失败：{e}")
                    continue

            # 真正删除被标记的邮件
            try:
                imap.expunge()
            except Exception as e:
                self.log(f"清理删除邮件失败：{e}")

            if processed_count > 0:
                self.log(f"检查完成：执行了 {processed_count} 条指令")

        except Exception as e:
            self.log(f"检查邮件失败：{e}")
        finally:
            if imap:
                try:
                    imap.close()
                    imap.logout()
                except Exception:
                    pass
    
    def delete_email(self, imap, uid):
        """将邮件标记为删除（调用方决定是否调用，需配合 expunge 生效）"""
        try:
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
            
            # 发送给命令发起人
            to_addr = from_addr if from_addr else from_addr_cfg
            
            # 构建邮件内容（先确定 body，再传入 MIMEText，保证 utf-8 编码正确）
            now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
            computer_name = os.environ.get('COMPUTERNAME', 'Unknown')
            
            if cmd_type == 'restart':
                subject = '🔄 [远程重启] 命令已执行'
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
                subject = '⏻ [远程关机] 命令已执行'
                body = f"""【远程关机通知】

电脑名称：{computer_name}
命令类型：关机
执行时间：{now}
状态：已执行

电脑将在 30 秒后关机。

----------------
此邮件由远程重启控制器自动发送
"""
            
            msg = MIMEText(body, 'plain', 'utf-8')
            msg['From'] = from_addr_cfg
            msg['To'] = to_addr
            msg['Subject'] = Header(subject, 'utf-8')
            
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
