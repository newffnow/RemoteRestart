# 远程重启控制器 - Remote Restart Controller

[![Python](https://img.shields.io/badge/Python-3.8+-blue.svg)](https://www.python.org/)
[![Platform](https://img.shields.io/badge/Platform-Windows-green.svg)](https://www.microsoft.com/windows)
[![License](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

📧 **通过邮件远程控制电脑重启/关机的独立 GUI 应用**

---

## ✨ 功能特点

- ✅ **完全独立** - 不依赖 OpenClaw 或其他服务，纯 Python 实现
- ✅ **图形界面** - 简洁易用的配置界面，自动居中显示
- ✅ **安全可靠** - 白名单机制，只响应信任邮箱
- ✅ **自动监控** - 后台自动检查新邮件（可配置间隔）
- ✅ **邮件去重** - 已处理的邮件不会重复执行
- ✅ **自动删除** - 执行后自动删除命令邮件，保持邮箱清洁
- ✅ **旧邮件忽略** - 自动忽略 3 天前的历史邮件
- ✅ **日志清理** - 7 天前的日志自动清理
- ✅ **执行通知** - 执行后自动发送邮件通知结果
- ✅ **开机自启** - 支持设置开机自动启动

---

## 🚀 快速开始

### 1. 环境要求

- Python 3.8+
- Windows 系统
- QQ 邮箱账号（需开启 IMAP/SMTP 服务）

### 2. 安装依赖

```bash
# 本项目仅使用 Python 标准库，无需额外安装依赖
# tkinter, imaplib, smtplib 等都已包含在标准库中
```

### 3. 配置 QQ 邮箱

1. 登录 QQ 邮箱网页版：https://mail.qq.com
2. 点击「设置」→「账户」
3. 开启「IMAP/SMTP 服务」
4. 生成授权码（16 位字符串，不是 QQ 密码）

### 4. 运行程序

```bash
# 方式 1：直接运行
python remote_restart_gui.py

# 方式 2：使用启动脚本（Windows）
双击 启动.vbs
```

### 5. 配置程序

1. **邮箱配置**：
   - 监控邮箱：你的 QQ 邮箱
   - 授权码：刚才生成的 16 位授权码
   - 服务器：默认即可（smtp.qq.com / imap.qq.com）

2. **白名单设置**：
   - 添加可以发送命令的邮箱（每行一个）
   - 建议只添加自己的其他邮箱

3. **保存并启动**：
   - 点击「💾 保存配置」
   - 点击「▶️ 启动监控」

---

## 📧 使用方法

### 远程重启电脑

1. 用手机或其他设备登录**白名单邮箱**
2. 发送邮件到**监控邮箱**
3. **邮件主题**包含以下关键字之一：
   - `重启电脑`
   - `restart`
   - `reboot`
   - `重启`
4. 程序检测到后自动执行重启（30 秒延迟）
5. 你会收到一封通知邮件确认执行

### 远程关机电脑

- 邮件主题包含：`关机`、`shutdown`、`关闭电脑`

---

## ⚙️ 配置说明

### config.json 配置项

```json
{
  "email": {
    "smtp_server": "smtp.qq.com",
    "smtp_port": 465,
    "imap_server": "imap.qq.com",
    "imap_port": 993,
    "from_addr": "your_qq_email@qq.com",
    "auth_code": "your_auth_code"
  },
  "remote_commands": {
    "enabled": true,
    "allowed_senders": ["your_other_email@qq.com"],
    "restart_keywords": ["重启电脑", "restart", "reboot", "重启"],
    "shutdown_keywords": ["关机", "shutdown", "关闭电脑"],
    "check_interval": 60,
    "require_confirm": false,
    "auto_start": true,
    "log_retention_days": 7,
    "ignore_old_days": 3,
    "delete_after_process": true
  }
}
```

### 关键配置说明

| 配置项 | 说明 | 默认值 |
|--------|------|--------|
| `check_interval` | 检查邮件间隔（秒） | 60 |
| `auto_start` | 启动时自动监控 | true |
| `log_retention_days` | 日志保留天数 | 7 |
| `ignore_old_days` | 忽略几天前的邮件 | 3 |
| `delete_after_process` | 执行后删除邮件 | true |

---

## 🔒 安全机制

1. **白名单验证** - 只响应白名单中的邮箱
2. **邮件去重** - 使用 state.json 记录已处理的邮件 ID
3. **旧邮件忽略** - 自动忽略 3 天前的历史邮件
4. **执行延迟** - 30 秒延迟执行，可取消
5. **日志记录** - 所有操作都有完整日志
6. **自动删除** - 执行后删除命令邮件，防止重复

---

## 📁 项目结构

```
RemoteRestart/
├── remote_restart_gui.py    # 主程序（GUI）
├── config.json              # 配置文件
├── state.json               # 状态文件（已处理邮件记录）
├── 启动.vbs                 # 启动脚本（无黑框）
├── autostart.vbs           # 开机自启动脚本
├── requirements.txt        # 依赖说明
├── README.md               # 项目说明
└── logs/
    └── controller.log      # 运行日志
```

---

## 🛠️ 高级功能

### 开机自启动

**方法 1：程序内设置（推荐）**
1. 打开程序
2. 菜单 →「文件」→「开机自启动设置」
3. 确认启用

**方法 2：手动设置**
```bash
# 将 autostart.vbs 添加到启动文件夹
Win+R → shell:startup → 添加 autostart.vbs 快捷方式
```

### 清空已处理记录

如果想重新处理之前的邮件：
- 菜单 →「工具」→「清空已处理记录」

### 手动检查邮件

- 菜单 →「工具」→「立即检查邮件」

---

## 🐛 故障排除

### 问题 1：连接失败
- 检查邮箱和授权码是否正确
- 确认 IMAP/SMTP 服务已开启
- 检查网络连接

### 问题 2：收到邮件但不执行
- 检查发件人是否在白名单中
- 检查邮件主题是否包含关键字
- 查看日志文件了解详情

### 问题 3：重复执行同一命令
- 检查 state.json 是否存在且可写
- 确认 `delete_after_process` 为 true
- 查看日志确认邮件是否被删除

### 问题 4：日志文件过大
- 程序会自动清理 7 天前的日志
- 可手动删除 logs/ 目录下的旧日志
- 或调整配置：`log_retention_days: 3`

---

## 📝 更新日志

### v2.1 (2026-02-23)
- ✅ 新增执行结果邮件通知功能
- ✅ 执行后自动删除命令邮件
- ✅ 修复时间比较错误
- ✅ 优化界面布局，增加日志显示区域

### v2.0 (2026-02-23)
- ✅ 自动清理 7 天前日志
- ✅ 邮件去重机制（state.json）
- ✅ 忽略 3 天前旧邮件
- ✅ 界面优化（自动居中、固定大小）
- ✅ 纯 Python 实现

### v1.0 (2026-02-23)
- ✅ 基础邮件监控功能
- ✅ 白名单机制
- ✅ 关键字检测
- ✅ 重启/关机命令执行

---

## 📄 许可证

MIT License - 详见 [LICENSE](LICENSE) 文件

---

## 👨‍💻 作者

**高志阳**  
Email: 1574746932@qq.com

---

## 🙏 致谢

感谢使用本项目！如有问题或建议，欢迎反馈。

---

**最后更新**: 2026 年 2 月 23 日
